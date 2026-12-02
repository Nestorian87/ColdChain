"""Centralized PostgreSQL comparison for the ColdChain shipment workflow."""

from pathlib import Path
from time import time

import psycopg
from fastapi import FastAPI, HTTPException

from coldchain.adapters.postgres import shipment_key
from coldchain.adapters.replay_fixture import DEMO_START, REGISTRY, ReplayClock, csv_replay, seed_replay
from coldchain.adapters.simulated_chain import SimulatedChain
from coldchain.api.views import ShipmentViews
from coldchain.oracle.integrity import verify_proof
from coldchain.oracle.worker import OracleWorker
from coldchain.shipments.domain import ShipmentRef, ShipmentState

FEE_WEI = 1001
SETTLEMENT = """CREATE TABLE IF NOT EXISTS lr4_settlements (
    shipment_id numeric(78, 0) PRIMARY KEY,
    decision text NOT NULL,
    buyer_wei integer NOT NULL,
    carrier_wei integer NOT NULL
)"""


def install(app: FastAPI, dsn: str, store, model_dir: Path):
    readings, age = csv_replay(Path("data/raw/telemetry.csv"), 0)
    with psycopg.connect(dsn) as connection:
        connection.execute(SETTLEMENT)

    def components(shipment_id, hour):
        clock = ReplayClock(DEMO_START + hour * 3600)
        return ShipmentRef(31337, REGISTRY, shipment_id), SimulatedChain(dsn, clock.read), clock.read

    @app.post("/lab/shipments/{shipment_id}/start")
    def start(shipment_id: int):
        ref, chain, _ = components(shipment_id, 0)
        seed_replay(chain, store, ref, model_dir, age)
        return {"shipmentId": shipment_id, "state": "in_transit"}

    @app.post("/lab/shipments/{shipment_id}/oracle/{hour}")
    def oracle(shipment_id: int, hour: int, missing: bool = False):
        if hour not in (12, 24):
            raise HTTPException(422, "INVALID_WINDOW")
        ref, chain, _ = components(shipment_id, hour)
        source = tuple(row for row in readings if not missing or not 10 <= row.sample_seq < 19)
        status = OracleWorker(chain, store, model_dir, lambda: int(time())).run_shipment(ref, source)
        entry = store.operation(ref, "forecast-v1")
        return {"status": status, "forecastDetail": entry.detail if entry else None}

    @app.post("/lab/shipments/{shipment_id}/settle")
    def settle(shipment_id: int, arbitrate: bool = False):
        ref, chain, _ = components(shipment_id, 48)
        views = ShipmentViews(31337, REGISTRY, chain, store, chain.registered_manifest, model_dir)
        proof = views.proof(ref)
        if proof is None:
            raise HTTPException(409, "PROOF_REQUIRED")
        shipment, evidence = proof
        verify_proof(store, shipment, evidence)
        forecast = chain.confirmed_operation(ref, "forecast-v1")
        if evidence.valid_bps < 9000 or evidence.max_gap_seconds > 1200 or forecast is None:
            decision = "disputed"
        elif evidence.breach_seconds <= 7200:
            decision = "normal"
        elif forecast.command.score_bps < shipment.risk_threshold_bps:
            decision = "disputed"
        else:
            decision = "penalty"
        state = ShipmentState.DISPUTED if decision == "disputed" else ShipmentState.SETTLED
        with psycopg.connect(dsn) as connection:
            connection.execute("""SELECT 1 FROM coldchain_sim_shipments
                                  WHERE (chain_id, registry, shipment_id) = (%s, %s, %s) FOR UPDATE""",
                               shipment_key(ref)).fetchone()
            row = connection.execute(
                "SELECT decision, buyer_wei, carrier_wei FROM lr4_settlements WHERE shipment_id = %s",
                (shipment_id,),
            ).fetchone()
            if row:
                decision, buyer, carrier = row
            elif state == ShipmentState.DISPUTED and not arbitrate:
                connection.execute("""UPDATE coldchain_sim_shipments
                    SET shipment = jsonb_set(shipment, '{state}', to_jsonb(%s::integer))
                    WHERE (chain_id, registry, shipment_id) = (%s, %s, %s)""", (state, *shipment_key(ref)))
                return {"decision": decision, "state": "disputed"}
            else:
                carrier = FEE_WEI
                if decision == "disputed":
                    carrier = FEE_WEI * 6500 // 10000
                elif decision == "penalty":
                    carrier -= FEE_WEI * 3000 // 10000
                buyer = FEE_WEI - carrier
                connection.execute("INSERT INTO lr4_settlements VALUES (%s, %s, %s, %s)",
                                   (shipment_id, decision, buyer, carrier))
                connection.execute("""UPDATE coldchain_sim_shipments
                    SET shipment = jsonb_set(shipment, '{state}', to_jsonb(%s::integer))
                    WHERE (chain_id, registry, shipment_id) = (%s, %s, %s)""",
                                   (ShipmentState.SETTLED, *shipment_key(ref)))
        return {
            "decision": decision, "state": "settled", "buyerCreditWei": buyer, "carrierCreditWei": carrier,
            "proofHash": evidence.proof_hash, "validBps": evidence.valid_bps, "maxGapSeconds": evidence.max_gap_seconds,
            "breachSeconds": evidence.breach_seconds,
        }
