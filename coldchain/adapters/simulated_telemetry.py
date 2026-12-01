"""Telemetry v1 checks used by the development chain adapter."""

from dataclasses import dataclass

from coldchain.documents.canonical import hash_bytes
from coldchain.oracle.chain import ChainRejected
from coldchain.oracle.commands import ForecastSubmission, OracleCommand, PacketCommitment, TelemetryClosure
from coldchain.shipments.domain import OracleShipment, ShipmentState
from coldchain.telemetry.packets import FORECAST_PACKETS, PACKET_SECONDS, SHIPMENT_PACKETS
from coldchain.telemetry.wire import append_packet_root


@dataclass(slots=True)
class TelemetryState:
    packet_count: int
    packets_root: str
    has_forecast: bool
    closed: bool


def validate_hash(value: str) -> None:
    try:
        if not any(hash_bytes(value)):
            raise ValueError
    except ValueError as error:
        raise ChainRejected("InvalidHash") from error


def apply_command(
    state: TelemetryState, shipment: OracleShipment, command: OracleCommand, now: int, *, model_registered: bool,
) -> None:
    if isinstance(command, TelemetryClosure):
        _close(state, shipment, command, now)
        return
    if shipment.state != ShipmentState.IN_TRANSIT or state.closed:
        raise ChainRejected("InvalidState")
    if isinstance(command, PacketCommitment):
        _commit_packet(state, shipment, command, now)
    else:
        _submit_forecast(state, shipment, command, now, model_registered)

def _commit_packet(state: TelemetryState, shipment: OracleShipment, command: PacketCommitment, now: int) -> None:
    if command.seq != state.packet_count or command.seq >= SHIPMENT_PACKETS:
        raise ChainRejected("InvalidSequence")
    expected = shipment.started_at + command.seq * PACKET_SECONDS
    if command.start != expected or command.end != expected + PACKET_SECONDS or command.end > now:
        raise ChainRejected("InvalidWindow")
    if not 0 <= command.valid_bps <= 10000:
        raise ChainRejected("InvalidBps")
    validate_hash(command.packet_hash)
    state.packets_root = append_packet_root(
        state.packets_root, command.packet_hash, command.seq, command.start, command.end, command.valid_bps
    )
    state.packet_count += 1

def _submit_forecast(
    state: TelemetryState, shipment: OracleShipment, command: ForecastSubmission, now: int, model_registered: bool,
) -> None:
    if state.has_forecast:
        raise ChainRejected("AlreadyForecasted")
    if not 0 <= command.score_bps <= 10000:
        raise ChainRejected("InvalidScore")
    validate_hash(command.features_hash)
    if command.model_hash != shipment.model_hash:
        raise ChainRejected("ModelMismatch")
    if not model_registered:
        raise ChainRejected("ModelNotRegistered")
    if command.observed_until != shipment.started_at + FORECAST_PACKETS * PACKET_SECONDS:
        raise ChainRejected("InvalidWindow")
    if now < command.observed_until:
        raise ChainRejected("TooEarly")
    if now >= shipment.started_at + SHIPMENT_PACKETS * PACKET_SECONDS:
        raise ChainRejected("TooLate")
    if state.packet_count < FORECAST_PACKETS:
        raise ChainRejected("MissingPacket")
    state.has_forecast = True

def _close(state: TelemetryState, shipment: OracleShipment, command: TelemetryClosure, now: int) -> None:
    if shipment.state not in (ShipmentState.IN_TRANSIT, ShipmentState.DELIVERED):
        raise ChainRejected("InvalidState")
    if state.closed:
        raise ChainRejected("AlreadyClosed")
    if state.packet_count != SHIPMENT_PACKETS:
        raise ChainRejected("MissingPacket")
    validate_hash(command.proof_hash)
    if command.packets_root != state.packets_root:
        raise ChainRejected("PacketRootMismatch")
    end = shipment.started_at + SHIPMENT_PACKETS * PACKET_SECONDS
    if command.start != shipment.started_at or command.end != end or command.end > now:
        raise ChainRejected("InvalidWindow")
    if not 0 <= command.valid_bps <= 10000:
        raise ChainRejected("InvalidBps")
    if not (0 <= command.breach_seconds <= 86400 and 0 <= command.max_gap_seconds <= 86400):
        raise ChainRejected("InvalidWindow")
    state.closed = True
