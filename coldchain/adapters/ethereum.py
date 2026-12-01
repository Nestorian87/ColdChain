"""Connect the oracle and shipment read model to deployed ColdChain contracts."""

import json
from pathlib import Path

from requests import RequestException
from web3 import Web3
from web3.exceptions import ContractLogicError, ProviderConnectionError, TimeExhausted, TransactionNotFound

from coldchain.oracle.chain import ChainRejected, ChainUnavailable, ConfirmedOperation, Receipt, ReceiptState
from coldchain.oracle.commands import ForecastSubmission, OracleCommand, PacketCommitment, TelemetryClosure
from coldchain.shipments.domain import OracleShipment, ShipmentRef, ShipmentState
from coldchain.shipments.queries import ShipmentEvent


OPERATIONS = {
    "PacketCommitted": ("packet-v1", {
        "seq": "seq", "packet_hash": "packetHash", "start": "from", "end": "to", "valid_bps": "validBps",
    }, PacketCommitment),
    "ForecastSubmitted": ("forecast-v1", {
        "score_bps": "scoreBps", "model_hash": "modelHash", "features_hash": "featuresHash",
        "observed_until": "observedUntil",
    }, ForecastSubmission),
    "TelemetryClosed": ("close-v1", {
        "proof_hash": "proofHash", "packets_root": "packetsRoot", "breach_seconds": "breachSeconds",
        "valid_bps": "validBps", "max_gap_seconds": "maxGapSeconds", "start": "from", "end": "to",
    }, TelemetryClosure),
}
SHIPMENT_EVENTS = ("ShipmentCreated", "ShipmentStarted", "Delivered", "SettlementProposed", "Disputed", "Settled", "Cancelled")


class EthereumChain:
    def __init__(
        self, rpc_url: str, manifest_path: Path, abi_dir: Path, *,
        private_key: str | None = None,
    ):
        manifest = json.loads(manifest_path.read_text())
        self.web3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 15}))
        self.chain_id = manifest["chainId"]
        if self.web3.eth.chain_id != self.chain_id:
            raise ValueError("RPC chain ID differs from the deployment manifest")
        self.signer = self.web3.eth.account.from_key(private_key) if private_key else None
        self.start_blocks = {}
        self.errors = {}
        contracts = {}
        for name in ("BatchRegistry", "ShipmentEscrow", "TelemetryRegistry"):
            deployment = manifest["contracts"][name]
            address = self.web3.to_checksum_address(deployment["address"])
            if not self.web3.eth.get_code(address):
                raise ValueError(f"No contract code for {name} at {address}")
            abi = json.loads((abi_dir / f"{name}.json").read_text())
            contracts[name] = self.web3.eth.contract(address=address, abi=abi)
            self.start_blocks[name] = int(deployment["deploymentBlock"])
            for item in abi:
                if item["type"] == "error":
                    signature = item["name"] + "(" + ",".join(value["type"] for value in item["inputs"]) + ")"
                    self.errors[self.web3.to_hex(self.web3.keccak(text=signature)[:4])] = item["name"]
        self.batches, self.escrow, self.telemetry = (contracts[name] for name in contracts)
        self.registry = self.telemetry.address.lower()

    def ref(self, shipment_id: int) -> ShipmentRef:
        return ShipmentRef(self.chain_id, self.registry, shipment_id)

    def _domain(self, ref: ShipmentRef) -> None:
        if ref != self.ref(ref.shipment_id):
            raise ChainRejected("WrongDeployment")

    def _rpc(self, operation, *args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except ContractLogicError as error:
            signature = error.data[:10] if isinstance(error.data, str) else ""
            raise ChainRejected(self.errors.get(signature, "ContractRejected")) from error
        except (RequestException, ProviderConnectionError, TimeExhausted) as error:
            # Provider exceptions can contain the RPC address and its credentials.
            raise ChainUnavailable("RPC unavailable") from error

    def chain_time(self) -> int:
        return self._rpc(self.web3.eth.get_block, "latest").timestamp

    def shipment(self, ref: ShipmentRef) -> OracleShipment:
        self._domain(ref)
        shipment = self._rpc(self.escrow.functions.getShipment(ref.shipment_id).call)
        batch = self._rpc(self.batches.functions.getBatch(shipment[0]).call)
        terms = shipment[5]
        return OracleShipment(
            ref, shipment[6], ShipmentState(shipment[4]), self.web3.to_hex(terms[11]),
            self.web3.to_hex(batch[2]), terms[5], terms[6], terms[8], terms[1], terms[2],
        )

    def registered_manifest(self, ref: ShipmentRef, model_hash: str) -> str | None:
        self._domain(ref)
        digest, _, registered = self._rpc(self.telemetry.functions.getModel(model_hash).call)
        return self.web3.to_hex(digest) if registered else None

    def receipt(self, tx_hash: str) -> Receipt | None:
        try:
            raw = self._rpc(self.web3.eth.get_transaction_receipt, tx_hash)
        except TransactionNotFound:
            return None
        return Receipt(tx_hash, ReceiptState.CONFIRMED if raw.status == 1 else ReceiptState.REVERTED, raw.blockNumber)

    def _event(self, log, name: str, timestamp: int) -> ShipmentEvent:
        if name in OPERATIONS:
            prefix, fields, _ = OPERATIONS[name]
            payload = {key: log.args[field] for key, field in fields.items()}
            operation = f"{prefix}:{payload['seq']}" if name == "PacketCommitted" else prefix
        else:
            operation = name
            payload = dict(log.args)
            for key in ("shipmentId", "batchId", "fee", "buyerCredit", "carrierCredit", "buyerRefund"):
                if key in payload:
                    payload[key] = str(payload[key])
        payload = {key: self.web3.to_hex(value) if isinstance(value, bytes) else value for key, value in payload.items()}
        return ShipmentEvent(
            name, operation, payload, self.web3.to_hex(log.transactionHash), log.blockNumber, timestamp, False,
        )

    def _logs(self, ref: ShipmentRef, contract, deployment: str, name: str, **filters):
        event = getattr(contract.events, name)
        latest = self._rpc(lambda: self.web3.eth.block_number)
        for first in range(self.start_blocks[deployment], latest + 1, 2000):
            yield from self._rpc(
                event.get_logs, from_block=first, to_block=min(first + 1999, latest),
                argument_filters={"shipmentId": ref.shipment_id, **filters},
            )

    def events(self, ref: ShipmentRef) -> list[ShipmentEvent]:
        self._domain(ref)
        records = []
        timestamps = {}
        for contract, deployment, names in (
            (self.telemetry, "TelemetryRegistry", OPERATIONS), (self.escrow, "ShipmentEscrow", SHIPMENT_EVENTS),
        ):
            for name in names:
                for log in self._logs(ref, contract, deployment, name):
                    if log.blockNumber not in timestamps:
                        timestamps[log.blockNumber] = self._rpc(self.web3.eth.get_block, log.blockNumber).timestamp
                    records.append((log.blockNumber, log.logIndex, self._event(log, name, timestamps[log.blockNumber])))
        return [event for _, _, event in sorted(records)]

    def confirmed_operation(self, ref: ShipmentRef, key: str) -> ConfirmedOperation | None:
        self._domain(ref)
        prefix, _, sequence = key.partition(":")
        filters = {"seq": int(sequence)} if prefix == "packet-v1" else {}
        for name, (operation, _, command) in OPERATIONS.items():
            if operation != prefix:
                continue
            log = next(self._logs(ref, self.telemetry, "TelemetryRegistry", name, **filters), None)
            if log is not None:
                event = self._event(log, name, 0)
                return ConfirmedOperation(
                    command(**event.payload), Receipt(event.transaction_hash, ReceiptState.CONFIRMED, event.block_number),
                )
            break
        return None

    def submit(self, ref: ShipmentRef, command: OracleCommand) -> Receipt:
        self._domain(ref)
        shipment = ref.shipment_id
        f = self.telemetry.functions
        if isinstance(command, PacketCommitment):
            call = f.commitPacket(shipment, command.seq, command.packet_hash, command.start, command.end, command.valid_bps)
        elif isinstance(command, ForecastSubmission):
            call = f.submitForecast(shipment, command.score_bps, command.model_hash, command.features_hash, command.observed_until)
        else:
            call = f.closeTelemetry(
                shipment, command.proof_hash, command.packets_root, command.breach_seconds,
                command.valid_bps, command.max_gap_seconds, command.start, command.end,
            )
        if self.signer:
            nonce = self._rpc(self.web3.eth.get_transaction_count, self.signer.address, "pending")
            transaction = self._rpc(call.build_transaction, {"from": self.signer.address, "nonce": nonce})
            signed = self.signer.sign_transaction(transaction)
            tx_hash = self.web3.to_hex(signed.hash)
            try:
                self._rpc(self.web3.eth.send_raw_transaction, signed.raw_transaction)
            except ChainUnavailable as error:
                raise ChainUnavailable("Broadcast result unknown", tx_hash) from error
        else:
            raise ChainRejected("OracleSignerRequired")
        try:
            return self.receipt(tx_hash) or Receipt(tx_hash, ReceiptState.PENDING)
        except ChainUnavailable as error:
            raise ChainUnavailable("Receipt unavailable", tx_hash) from error
