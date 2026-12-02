"""Prepare wallet transactions and run the oracle for shipments created in the UI."""

import json
import os
from pathlib import Path
from threading import Lock
from time import time
from typing import Literal

from eth_account.messages import encode_defunct
from pydantic import BaseModel, Field
from web3.exceptions import TransactionNotFound

from coldchain.adapters.replay_fixture import csv_replay
from coldchain.documents.canonical import SCHEMA_VERSION, canonical_json
from coldchain.oracle.chain import ChainRejected
from coldchain.oracle.worker import OracleWorker

ADDRESS = r"^0x[0-9a-fA-F]{40}$"
HASH = r"^0x[0-9a-fA-F]{64}$"
# The spoiled sample has a positive outcome, complete temperature coverage and sustained heating.
SCENARIO_SOURCES = {"normal": 0, "missing": 0, "spoiled": 518}
DEFAULT_CARRIER_BPS = 6500
TERM_TYPES = "(uint256,int16,int16,uint32,uint16,uint16,uint16,uint32,uint32,uint64,uint64,bytes32)"


class DraftRequest(BaseModel):
    buyer: str = Field(pattern=ADDRESS)
    carrier: str = Field(pattern=ADDRESS)
    missing: bool = False
    scenario: Literal["normal", "missing", "spoiled"] | None = None


class WalletStep(BaseModel):
    draft: str = Field(pattern=HASH)
    action: str
    account: str = Field(pattern=ADDRESS)
    batch: int = Field(default=0, ge=0)
    shipment: int = Field(default=0, ge=0)
    carrier_bps: int | None = Field(default=None, strict=True, ge=0, le=10000)


class OracleStep(BaseModel):
    hour: int
    signature: str = Field(pattern=r"^0x[0-9a-fA-F]{130}$")


class ShipmentWorkflow:
    def __init__(self, chain, store, model_dir: Path, manifest: Path):
        self.chain, self.store = chain, store
        self.deployment = json.loads(manifest.read_text())["contracts"]
        self.model_dir = model_dir
        self.local = chain.chain_id == 31337
        self.rpc_lock = Lock()
        self.csv = Path("data/raw/telemetry.csv")
        if self.local:
            chain.unlocked_sender = self.deployment["TelemetryRegistry"]["constructorArguments"][1]
        elif key := os.environ.get("ORACLE_PRIVATE_KEY"):
            chain.signer = chain.web3.eth.account.from_key(key)

    def settings(self):
        admin, supplier = self.deployment["BatchRegistry"]["constructorArguments"]
        _, arbiter, _ = self.deployment["ShipmentEscrow"]["constructorArguments"]
        result = {"local": self.local, "admin": admin, "supplier": supplier, "arbiter": arbiter,
                  "arbitrationCarrierBps": DEFAULT_CARRIER_BPS}
        if self.local:
            _, _, _, _, result["buyer"], result["carrier"], *_ = self.chain.web3.eth.accounts
        return result

    def new_draft(self, request: DraftRequest):
        w3 = self.chain.web3
        buyer, carrier = map(w3.to_checksum_address, (request.buyer, request.carrier))
        if buyer == carrier:
            raise ChainRejected("DistinctParticipants")
        report = json.loads((self.model_dir / "release.json").read_bytes())
        manifest = self.store.put_document((self.model_dir / "model-manifest.json").read_bytes())
        if manifest != report["manifestHash"]:
            raise ChainRejected("ModelManifestMismatch")
        scenario = request.scenario or ("missing" if request.missing else "normal")
        _, age = csv_replay(self.csv, SCENARIO_SOURCES[scenario])
        # A local node can mine its next block well ahead of the last block after an idle period.
        head = "pending" if self.local else "latest"
        now = self.chain._rpc(w3.eth.get_block, head).timestamp
        draft = {
            "schemaVersion": SCHEMA_VERSION, "kind": "coldchain-demo-shipment",
            "initialAgeMicroHours": age, "scenario": scenario,
            "buyer": buyer, "carrier": carrier, "startBy": now + 3600,
            "modelHash": report["modelHash"], "manifestHash": manifest, "thresholdBps": report["thresholdBps"],
        }
        digest = self.store.put_document(canonical_json(draft))
        return {"draft": digest, "registered": self.chain.telemetry.functions.getModel(draft["modelHash"]).call()[2]}

    def transaction(self, request: WalletStep):
        w3 = self.chain.web3
        settings = self.settings()
        draft = json.loads(self.store.get_document(request.draft))
        if draft.get("kind") != "coldchain-demo-shipment":
            raise ChainRejected("UnknownDemoShipment")
        buyer, carrier = draft["buyer"], draft["carrier"]
        admin, supplier, arbiter = (settings[role] for role in ("admin", "supplier", "arbiter"))
        terms = (1001, 20, 80, 7200, 3000, draft["thresholdBps"], 9000, 600, 1200,
                 draft["startBy"], draft["startBy"] + 86400, w3.to_bytes(hexstr=draft["modelHash"]))
        terms_hash = w3.keccak(w3.codec.encode([TERM_TYPES], [terms]))
        b, t, s = self.chain.batches, self.chain.telemetry, self.chain.escrow
        batch, ship = request.batch, request.shipment
        carrier_bps = DEFAULT_CARRIER_BPS if request.carrier_bps is None else request.carrier_bps
        actions = {
            "model": (admin, t, "registerModel", (draft["modelHash"], draft["manifestHash"]), 0),
            "batch": (supplier, b, "registerBatch", (request.draft,), 0),
            "authorize": (supplier, b, "authorizeShipment", (batch, buyer, carrier, terms_hash), 0),
            "create": (buyer, s, "createShipment", (batch, carrier, terms), terms[0]),
            "offerCarrier": (supplier, b, "proposeCustody", (batch, carrier), 0),
            "acceptCarrier": (carrier, b, "acceptCustody", (batch,), 0),
            "start": (carrier, s, "startShipment", (ship,), 0),
            "deliver": (carrier, s, "markDelivered", (ship,), 0),
            "offerBuyer": (carrier, b, "proposeCustody", (batch, buyer), 0),
            "acceptBuyer": (buyer, b, "acceptCustody", (batch,), 0),
            "propose": (buyer, s, "proposeSettlement", (ship,), 0),
            "finalize": (buyer, s, "finalize", (ship,), 0),
            "resolve": (arbiter, s, "resolveDispute", (ship, carrier_bps), 0),
            "withdrawBuyer": (buyer, s, "withdraw", (), 0),
            "withdrawCarrier": (carrier, s, "withdraw", (), 0),
        }
        if request.action not in actions:
            raise ChainRejected("UnknownWalletStep")
        sender, contract, method, args, value = actions[request.action]
        if request.account.lower() != sender.lower():
            raise ChainRejected("WrongWalletAccount")
        call = getattr(contract.functions, method)(*args)
        self.chain._rpc(call.call, {"from": sender, "value": value})
        return {"from": sender, "to": contract.address, "data": contract.encode_abi(method, args=args),
                "value": hex(value)}

    def receipt(self, tx_hash: str):
        try:
            receipt = self.chain._rpc(self.chain.web3.eth.get_transaction_receipt, tx_hash)
        except TransactionNotFound:
            return {"status": "pending"}
        if receipt.status != 1:
            return {"status": "reverted"}
        result = {"status": "confirmed"}
        for contract, name, field in (
            (self.chain.batches, "BatchRegistered", "batchId"),
            (self.chain.escrow, "ShipmentCreated", "shipmentId"),
        ):
            for log in receipt.logs:
                event = getattr(contract.events, name)
                if log.address == contract.address and log.topics and self.chain.web3.to_hex(log.topics[0]) == event.topic:
                    result[field] = str(event.process_log(log).args[field])
                    if field == "shipmentId":
                        self.chain.shipment_blocks[int(result[field])] = receipt.blockNumber
        return result

    def progress(self, shipment: int):
        record = self.chain._rpc(self.chain.escrow.functions.getShipment(shipment).call)
        return {"state": int(record[4]), "startedAt": int(record[6]), "challengeUntil": int(record[8]),
                "now": self.chain.chain_time(), "fee": str(record[3]),
                "buyerCredit": str(record[10]), "carrierCredit": str(record[11])}

    def message(self, shipment: int, hour: int):
        return f"ColdChain oracle | chain {self.chain.chain_id} | {self.chain.registry} | shipment {shipment} | hour {hour}"

    def run_oracle(self, shipment: int, request: OracleStep):
        if request.hour not in (12, 24):
            raise ChainRejected("InvalidWindow")
        w3 = self.chain.web3
        ref = self.chain.ref(shipment)
        sender = w3.eth.account.recover_message(
            encode_defunct(text=self.message(shipment, request.hour)), signature=request.signature,
        )
        onchain = self.chain._rpc(self.chain.escrow.functions.getShipment(shipment).call)
        if sender not in (onchain[1], onchain[2]):
            raise ChainRejected("WrongWalletAccount")
        if not (self.local or self.chain.signer):
            raise ChainRejected("OracleSignerRequired")
        document = json.loads(self.store.get_document(self.chain.shipment(ref).metadata_hash))
        if document.get("kind") != "coldchain-demo-shipment":
            raise ChainRejected("UnknownDemoShipment")
        available_at = onchain[6] + request.hour * 3600
        with self.rpc_lock:
            now = self.chain.chain_time()
            if now < available_at:
                if not self.local:
                    return {"status": "waiting_for_window", "availableAt": available_at}
                self.chain._rpc(w3.manager.request_blocking, "evm_mine", [available_at])
            scenario = document.get("scenario") or ("missing" if document.get("missing") else "normal")
            readings, _ = csv_replay(self.csv, SCENARIO_SOURCES[scenario])
            if scenario == "missing":
                readings = tuple(reading for reading in readings if not 10 <= reading.sample_seq < 19)
            status = OracleWorker(self.chain, self.store, self.model_dir, lambda: int(time())).run_shipment(ref, readings)
        return {"status": status}

    def advance_settlement(self, shipment: int):
        if not self.local:
            raise ChainRejected("LocalClockOnly")
        record = self.chain._rpc(self.chain.escrow.functions.getShipment(shipment).call)
        if record[4] != 3:
            raise ChainRejected("InvalidState")
        with self.rpc_lock:
            if self.chain.chain_time() < record[8]:
                self.chain._rpc(self.chain.web3.manager.request_blocking, "evm_mine", [record[8]])
