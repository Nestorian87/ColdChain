"""Connect the oracle and shipment read model to deployed ColdChain contracts."""

import json
from pathlib import Path
from threading import Lock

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
        self.unlocked_sender = None
        self.log_span = 2000 if self.chain_id == 31337 else 10
        self.start_blocks = {}
        self.shipment_blocks: dict[int, int] = {}
        self.log_cache = {}
        self.log_lock = Lock()
        self.block_times = {}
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

    def _cached_logs(self, key, from_block, **filters):
        with self.log_lock:
            latest = self._rpc(lambda: self.web3.eth.block_number)
            previous_tip, stable = self.log_cache.get(key, (from_block - 1, []))
            if previous_tip > latest:
                previous_tip, stable = from_block - 1, []
            logs = []
            for first in range(previous_tip + 1, latest + 1, self.log_span):
                logs.extend(self._rpc(
                    self.web3.eth.get_logs,
                    {**filters, "fromBlock": first, "toBlock": min(first + self.log_span - 1, latest)},
                ))
            # Read the latest public blocks again on each request in case of reorganization.
            stable_tip = max(previous_tip, latest if self.chain_id == 31337 else latest - 6)
            self.log_cache[key] = (stable_tip, stable + [log for log in logs if log.blockNumber <= stable_tip])
            return stable + logs

    def shipment_ids(self) -> list[int]:
        event = self.escrow.events.ShipmentCreated
        logs = self._cached_logs(
            "shipments", self.start_blocks["ShipmentEscrow"], address=self.escrow.address, topics=[event.topic],
        )
        ids = []
        for raw in logs:
            log = event.process_log(raw)
            self.shipment_blocks[log.args.shipmentId] = log.blockNumber
            ids.append(log.args.shipmentId)
        return ids

    def _shipment_logs(self, ref: ShipmentRef):
        events = {
            event.topic: (name, event)
            for contract, names in ((self.telemetry, OPERATIONS), (self.escrow, SHIPMENT_EVENTS))
            for name in names
            for event in [getattr(contract.events, name)]
        }
        start = self.shipment_blocks.get(ref.shipment_id, self.start_blocks["ShipmentEscrow"])
        address = [self.telemetry.address, self.escrow.address]
        shipment_topic = self.web3.to_hex(ref.shipment_id.to_bytes(32, "big"))
        for raw in self._cached_logs(ref, start, address=address, topics=[list(events), shipment_topic]):
            name, event = events[self.web3.to_hex(raw.topics[0])]
            yield name, event.process_log(raw)

    def events(self, ref: ShipmentRef) -> list[ShipmentEvent]:
        self._domain(ref)
        records = []
        for name, log in self._shipment_logs(ref):
            if log.blockHash not in self.block_times:
                self.block_times[log.blockHash] = self._rpc(self.web3.eth.get_block, log.blockHash).timestamp
            records.append(self._event(log, name, self.block_times[log.blockHash]))
        return records

    def confirmed_operation(self, ref: ShipmentRef, key: str) -> ConfirmedOperation | None:
        self._domain(ref)
        prefix, _, sequence = key.partition(":")
        for name, log in self._shipment_logs(ref):
            if name not in OPERATIONS or OPERATIONS[name][0] != prefix:
                continue
            if prefix == "packet-v1" and int(sequence) != log.args.seq:
                continue
            command = OPERATIONS[name][2]
            event = self._event(log, name, 0)
            return ConfirmedOperation(
                command(**event.payload), Receipt(event.transaction_hash, ReceiptState.CONFIRMED, event.block_number),
            )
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
        elif self.chain_id == 31337 and self.unlocked_sender:
            tx_hash = self.web3.to_hex(self._rpc(call.transact, {"from": self.unlocked_sender}))
        else:
            raise ChainRejected("OracleSignerRequired")
        try:
            return self.receipt(tx_hash) or Receipt(tx_hash, ReceiptState.PENDING)
        except ChainUnavailable as error:
            raise ChainUnavailable("Receipt unavailable", tx_hash) from error
