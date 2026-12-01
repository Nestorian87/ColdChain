"""Exercise the trained oracle on an isolated Hardhat deployment."""

import json
import os
from pathlib import Path
from time import perf_counter, time

from web3.logs import DISCARD

from coldchain.adapters.ethereum import EthereumChain
from coldchain.adapters.postgres import PostgresOracleStorage
from coldchain.adapters.replay_fixture import csv_replay
from coldchain.documents.canonical import SCHEMA_VERSION, canonical_json
from coldchain.oracle.commands import TelemetryClosure
from coldchain.oracle.integrity import verify_proof
from coldchain.oracle.storage import IntegrityError, OperationStatus
from coldchain.oracle.worker import OracleWorker
from coldchain.shipments.domain import ShipmentState

MODEL_DIR = Path("artifacts/lr3")
TERM_TYPES = "(uint256,int16,int16,uint32,uint16,uint16,uint16,uint32,uint32,uint64,uint64,bytes32)"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def accept(
    chain: EthereumChain, store: PostgresOracleStorage, missing: bool, *,
    model_dir: Path = MODEL_DIR, observe=None,
) -> dict:
    web3 = chain.web3
    admin, supplier, arbiter, _, buyer, carrier = web3.eth.accounts[:6]
    batches, escrow, registry = chain.batches, chain.escrow, chain.telemetry
    release = json.loads((model_dir / "release.json").read_bytes())
    manifest_hash = store.put_document((model_dir / "model-manifest.json").read_bytes())
    require(manifest_hash == release["manifestHash"], "Manifest digest mismatch")
    readings, age = csv_replay(Path("data/raw/telemetry.csv"), 0)
    metadata_hash = store.put_document(canonical_json({
        "schemaVersion": SCHEMA_VERSION, "kind": "batch-metadata", "initialAgeMicroHours": age, "replayId": 0,
    }))
    receipts = {}

    def measure(label, action, *args):
        begin = perf_counter()
        result = action(*args)
        if observe:
            observe(label, (perf_counter() - begin) * 1000)
        return result

    def send(label, call, sender, value=0):
        receipt = measure(label, lambda: web3.eth.wait_for_transaction_receipt(
            call.transact({"from": sender, "value": value})
        ))
        require(receipt.status == 1, f"{label} reverted")
        receipts[label] = web3.to_hex(receipt.transactionHash)
        return receipt

    def move_to(timestamp):
        result = web3.provider.make_request("evm_mine", [max(timestamp, chain.chain_time() + 1)])
        require("error" not in result, "Could not advance the local chain clock")

    model = registry.functions.getModel(release["modelHash"]).call()
    if model[2]:
        require(web3.to_hex(model[0]) == manifest_hash, "Registered manifest differs")
    else:
        send("modelRegistered", registry.functions.registerModel(release["modelHash"], manifest_hash), admin)

    registered = send("batchRegistered", batches.functions.registerBatch(metadata_hash), supplier)
    batch = batches.events.BatchRegistered().process_receipt(registered)[0].args.batchId
    fee = 1001
    start_by = chain.chain_time() + 3600
    terms = (
        fee, 20, 80, 7200, 3000, release["thresholdBps"], 9000, 600, 1200, start_by, start_by + 86400,
        web3.to_bytes(hexstr=release["modelHash"]),
    )
    terms_hash = web3.keccak(web3.codec.encode([TERM_TYPES], [terms]))
    send("shipmentAuthorized", batches.functions.authorizeShipment(batch, buyer, carrier, terms_hash), supplier)
    created = send("shipmentCreated", escrow.functions.createShipment(batch, carrier, terms), buyer, fee)
    ship_id = escrow.events.ShipmentCreated().process_receipt(created, errors=DISCARD)[0].args.shipmentId
    ref = chain.ref(ship_id)
    send("custodyOfferedToCarrier", batches.functions.proposeCustody(batch, carrier), supplier)
    send("custodyAcceptedByCarrier", batches.functions.acceptCustody(batch), carrier)
    send("shipmentStarted", escrow.functions.startShipment(ship_id), carrier)
    start = chain.shipment(ref).started_at

    worker = OracleWorker(chain, store, model_dir, lambda: int(time()))
    if missing:
        readings = tuple(item for item in readings if not 10 <= item.sample_seq < 19)
    move_to(start + 43200)
    expected = OperationStatus.SKIPPED_INSUFFICIENT_DATA if missing else OperationStatus.CONFIRMED
    require(measure("oracleForecastWindow", worker.run_shipment, ref, readings) == expected, "Unexpected forecast outcome")
    if not missing:
        forecast = chain.confirmed_operation(ref, "forecast-v1")
        require(forecast is not None, "Forecast event is missing")
        receipts["forecastSubmitted"] = forecast.receipt.tx_hash
    else:
        require(chain.confirmed_operation(ref, "forecast-v1") is None, "Unexpected forecast")

    move_to(start + 86400)
    require(measure("oracleCloseWindow", worker.run_shipment, ref, readings) == OperationStatus.CONFIRMED, "Proof submission failed")
    require(measure("oracleReconciliation", worker.run_shipment, ref, readings) == OperationStatus.CONFIRMED, "Proof did not reconcile")
    proof_operation = chain.confirmed_operation(ref, "close-v1")
    require(proof_operation is not None and isinstance(proof_operation.command, TelemetryClosure), "Proof event missing")
    receipts["telemetryClosed"] = proof_operation.receipt.tx_hash
    proof = measure("proofVerified", verify_proof, store, chain.shipment(ref), proof_operation.command)
    try:
        class AlteredProof:
            def get_document(self, digest):
                if digest == proof_operation.command.proof_hash:
                    return proof + b" "
                return store.get_document(digest)

        verify_proof(AlteredProof(), chain.shipment(ref), proof_operation.command)
    except IntegrityError:
        pass
    else:
        raise RuntimeError("Changed proof passed integrity verification")
    send("delivered", escrow.functions.markDelivered(ship_id), carrier)
    send("custodyOfferedToBuyer", batches.functions.proposeCustody(batch, buyer), carrier)
    send("custodyAcceptedByBuyer", batches.functions.acceptCustody(batch), buyer)
    send("settlementProposed", escrow.functions.proposeSettlement(ship_id), buyer)
    shipment = escrow.functions.getShipment(ship_id).call()
    if missing:
        require(shipment[4] == ShipmentState.DISPUTED, "Missing forecast or low coverage did not open a dispute")
        send("settledByArbiter", escrow.functions.resolveDispute(ship_id, 6500), arbiter)
    else:
        require(shipment[4] == ShipmentState.PROPOSED, "Normal shipment did not reach Proposed")
        move_to(shipment[8])
        send("settled", escrow.functions.finalize(ship_id), buyer)
    shipment = escrow.functions.getShipment(ship_id).call()
    require(shipment[4] == ShipmentState.SETTLED and shipment[10] + shipment[11] == fee, "Invalid final credits")
    for address, role in ((buyer, "buyer"), (carrier, "carrier")):
        if escrow.functions.credits(address).call():
            send(f"creditWithdrawn.{role}", escrow.functions.withdraw(), address)
        require(escrow.functions.credits(address).call() == 0, "Withdrawal did not clear credit")
    events = chain.events(ref)
    require(sum(event.event_name == "PacketCommitted" for event in events) == 24, "Incorrect packet count")
    require(all(not event.simulated for event in events), "Unexpected simulated event")
    return {
        "shipmentId": str(ship_id), "chainId": chain.chain_id, "mode": "missing" if missing else "normal",
        "receipts": receipts, "events": len(events), "proofHash": proof_operation.command.proof_hash,
        "modelHash": release["modelHash"], "manifestHash": manifest_hash,
        "validBps": proof_operation.command.valid_bps, "maxGapSeconds": proof_operation.command.max_gap_seconds,
        "breachSeconds": proof_operation.command.breach_seconds,
        "buyerCreditWei": shipment[10], "carrierCreditWei": shipment[11],
    }


def main() -> None:
    chain = EthereumChain(os.environ["RPC_URL"], Path(os.environ["COLDCHAIN_DEPLOYMENT_MANIFEST"]), Path("shared/abi"))
    if chain.chain_id != 31337:
        raise SystemExit("Acceptance fixtures only run on the local development chain")
    web3 = chain.web3
    admin = web3.eth.accounts[0]
    chain.signer = web3.eth.account.create()
    funding = web3.eth.send_transaction({"from": admin, "to": chain.signer.address, "value": web3.to_wei(1, "ether")})
    require(web3.eth.wait_for_transaction_receipt(funding).status == 1, "Could not fund the local oracle account")
    rotation = chain.telemetry.functions.replaceOracle(chain.signer.address).transact({"from": admin})
    require(web3.eth.wait_for_transaction_receipt(rotation).status == 1, "Could not configure the local signer")
    store = PostgresOracleStorage(os.environ["DATABASE_URL"])
    store.initialize()
    print(json.dumps([accept(chain, store, missing) for missing in (False, True)], indent=2))


if __name__ == "__main__":
    main()
