from typing import Literal

from pydantic import BaseModel, Field

from coldchain.api.sessions import Role
from coldchain.oracle.storage import OperationStatus


class SessionRequest(BaseModel):
    role: Role


class SessionView(BaseModel):
    role: Role


class ScenarioView(BaseModel):
    shipmentId: str
    name: str
    state: str


class EventView(BaseModel):
    event: str
    payload: dict[str, object]
    transactionHash: str
    blockNumber: int
    timestamp: int
    status: Literal["confirmed"] = "confirmed"
    simulated: bool


class ForecastFactor(BaseModel):
    feature: str
    effectBps: int
    value: str | int


class ForecastView(BaseModel):
    status: OperationStatus
    scoreBps: int | None = None
    thresholdBps: int
    modelHash: str
    modelVersion: str | None = None
    observedUntil: int | None = None
    featuresHash: str | None = None
    transactionHash: str | None = None
    factors: list[ForecastFactor] = Field(default_factory=list)
    detail: str | None = None


class ShipmentView(ScenarioView):
    startedAt: int | None
    packetCount: int
    forecast: ForecastView | None
    proofHash: str | None
    validBps: int | None
    maxGapSeconds: int | None
    breachSeconds: int | None


class IntegrityView(BaseModel):
    status: Literal["verified"]
    proofHash: str
    packets: int


class ProgressView(BaseModel):
    status: OperationStatus


class TemperatureView(BaseModel):
    minimumC: float
    maximumC: float
    forecastMinute: int | None
    readings: list[float | None]
