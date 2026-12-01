"""FastAPI entry point for the ColdChain local stack."""

import os
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from secrets import token_urlsafe
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from coldchain.adapters.postgres import PostgresOracleStorage
from coldchain.adapters.replay_fixture import DEMO_START, REGISTRY
from coldchain.adapters.scenario_runner import ReplayScenarios
from coldchain.adapters.simulated_chain import SimulatedChain
from coldchain.api.schemas import (
    EventView, IntegrityView, ProgressView, ScenarioView, SessionRequest, SessionView, ShipmentView, TemperatureView,
)
from coldchain.api.sessions import COOKIE, TTL_SECONDS, DemoSessions, Role, active_role
from coldchain.api.views import ShipmentViews
from coldchain.documents.canonical import sha256_hex
from coldchain.oracle.chain import ChainRejected, ChainUnavailable
from coldchain.oracle.integrity import verify_proof
from coldchain.oracle.storage import DocumentUnavailable, IntegrityError, OperationStatus
from coldchain.shipments.domain import ShipmentRef
from coldchain.telemetry.packets import SHIPMENT_PACKETS


def create_app(
    views: ShipmentViews,
    advance: Callable[[ShipmentRef, int], OperationStatus] | None,
    secret: str,
) -> FastAPI:
    app = FastAPI(title="ColdChain Monitor", version="1.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.sessions = DemoSessions(secret)

    @app.exception_handler(ChainRejected)
    async def chain_rejection(_: Request, error: ChainRejected):
        return JSONResponse({"detail": str(error)}, status_code=404 if str(error) == "UnknownShipment" else 409)

    @app.exception_handler(IntegrityError)
    async def integrity_error(_: Request, error: IntegrityError):
        return JSONResponse({"detail": str(error)}, status_code=422)

    @app.exception_handler(ChainUnavailable)
    async def chain_unavailable(_: Request, error: ChainUnavailable):
        return JSONResponse({"detail": str(error)}, status_code=503)

    @app.exception_handler(DocumentUnavailable)
    async def missing_document(_: Request, error: DocumentUnavailable):
        return JSONResponse({"detail": str(error)}, status_code=404)

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ready", "mode": "simulated" if advance else "ethereum", "chainId": views.chain_id}

    @app.post("/api/session")
    def open_session(payload: SessionRequest, response: Response) -> SessionView:
        response.set_cookie(COOKIE, app.state.sessions.issue(payload.role), max_age=TTL_SECONDS,
                            httponly=True, samesite="strict")
        return SessionView(role=payload.role)

    @app.get("/api/session")
    def session(role: Role = Depends(active_role)) -> SessionView:
        return SessionView(role=role)

    @app.delete("/api/session", status_code=204)
    def close_session(response: Response) -> Response:
        response.delete_cookie(COOKIE)
        response.status_code = 204
        return response

    @app.get("/api/shipments")
    def shipments(_: Role = Depends(active_role)) -> list[ScenarioView]:
        return views.scenarios()

    @app.get("/api/shipments/{shipment_id}")
    def shipment(shipment_id: int, _: Role = Depends(active_role)) -> ShipmentView:
        return views.detail(views.ref(shipment_id))

    @app.get("/api/shipments/{shipment_id}/temperature")
    def temperature(shipment_id: int, _: Role = Depends(active_role)) -> TemperatureView | None:
        return views.temperature(views.ref(shipment_id))

    @app.get("/api/shipments/{shipment_id}/audit")
    def audit(shipment_id: int, _: Role = Depends(active_role)) -> list[EventView]:
        return views.audit(views.ref(shipment_id))

    @app.get("/api/shipments/{shipment_id}/audit/{transaction_hash}")
    def transaction(shipment_id: int, transaction_hash: str, _: Role = Depends(active_role)) -> EventView:
        event = next((item for item in views.audit(views.ref(shipment_id))
                      if item.transactionHash == transaction_hash), None)
        if event is None:
            raise HTTPException(404, "TRANSACTION_UNAVAILABLE")
        return event

    @app.post("/api/shipments/{shipment_id}/replay/{hour}")
    def replay(shipment_id: int, hour: Literal["12", "24"], role: Role = Depends(active_role)) -> ProgressView:
        if role != Role.CARRIER:
            raise HTTPException(403, "CARRIER_REQUIRED")
        if advance is None:
            raise HTTPException(409, "REPLAY_UNAVAILABLE")
        ref = views.ref(shipment_id)
        if hour == "24" and views.detail(ref).packetCount < 12:
            raise HTTPException(409, "FORECAST_WINDOW_REQUIRED")
        return ProgressView(status=advance(ref, int(hour)))

    def proof_evidence(shipment_id: int):
        proof = views.proof(views.ref(shipment_id))
        if proof is None:
            raise HTTPException(404, "PROOF_UNAVAILABLE")
        return proof

    @app.get("/api/shipments/{shipment_id}/proof")
    def download(shipment_id: int, _: Role = Depends(active_role)) -> Response:
        shipment, evidence = proof_evidence(shipment_id)
        body = verify_proof(views.store, shipment, evidence)
        return Response(body, media_type="application/json",
                        headers={"Content-Disposition": f"attachment; filename=coldchain-proof-{shipment_id}.json"})

    @app.post("/api/shipments/{shipment_id}/proof/verify", openapi_extra={
        "requestBody": {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}
    })
    async def integrity(shipment_id: int, request: Request, _: Role = Depends(active_role)) -> IntegrityView:
        from starlette.concurrency import run_in_threadpool

        shipment, evidence = await run_in_threadpool(proof_evidence, shipment_id)
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 131072:
                raise HTTPException(413, "DOCUMENT_TOO_LARGE")
        supplied_file = request.headers.get("content-type", "").split(";", maxsplit=1)[0] == "application/octet-stream"
        if (raw or supplied_file) and sha256_hex(raw) != evidence.proof_hash:
            raise IntegrityError("INTEGRITY_MISMATCH")
        await run_in_threadpool(verify_proof, views.store, shipment, evidence)
        return IntegrityView(status="verified", proofHash=evidence.proof_hash, packets=SHIPMENT_PACKETS)

    return app


def build_app() -> FastAPI:
    dsn = os.environ["DATABASE_URL"]
    model_dir = Path(os.environ.get("MODEL_DIR", "artifacts/lr3"))
    store = PostgresOracleStorage(dsn)
    manifest = os.environ.get("COLDCHAIN_DEPLOYMENT_MANIFEST")
    if manifest:
        from coldchain.adapters.ethereum import EthereumChain

        chain = EthereumChain(os.environ["RPC_URL"], Path(manifest), Path("shared/abi"))
        views = ShipmentViews(chain.chain_id, chain.registry, chain, store, chain.registered_manifest, model_dir)
        advance = None
    else:
        chain = SimulatedChain(dsn, lambda: DEMO_START)
        runner = ReplayScenarios(dsn, store, model_dir, Path("data/raw/telemetry.csv"))
        views = ShipmentViews(31337, REGISTRY, chain, store, chain.registered_manifest, model_dir)
        advance = runner.advance
    app = create_app(views, advance, os.environ.get("SESSION_SECRET") or token_urlsafe(48))

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        store.initialize()
        if isinstance(chain, SimulatedChain):
            chain.initialize()
        yield

    app.router.lifespan_context = lifespan
    return app
