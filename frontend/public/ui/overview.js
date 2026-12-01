import { el, hidden, text } from "./components.js";
import { datetime, operationNames, percentage, shipmentStage } from "./format.js";

const featureNames = {
  temp_mean: "Середня температура", temp_max: "Найвища температура",
  temp_std: "Коливання температури", humidity_mean: "Середня вологість",
  minutes_above8: "Час вище норми", degree_hours_above8: "Ступінь перегріву",
  initial_age_h: "Початковий вік партії", missing_fraction: "Частка пропусків",
};
function renderForecast(forecast) {
  const hasScore = forecast?.scoreBps != null;
  const highRisk = hasScore && forecast.scoreBps >= forecast.thresholdBps;
  const status = forecast?.status ?? "waiting_for_window";
  text("score", hasScore ? percentage(forecast.scoreBps) : "—");
  text("score-label", hasScore ? (highRisk ? "Підвищений ризик" : "Низький ризик") : "Прогноз ще готується.");
  el("forecast-status").update(operationNames[status] ?? status, hasScore ? (highRisk ? "bad" : "good") : "");
  text("forecast-meta", forecast?.modelVersion
    ? `Версія ${forecast.modelVersion}`
    : "");
  if (status === "skipped_insufficient_data") {
    text("score-label", "Замало вимірювань для прогнозу.");
  }

  const factors = (forecast?.factors ?? []).map((f) => {
    const row = document.createElement("li");
    const name = document.createElement("span");
    name.textContent = featureNames[f.feature] ?? f.feature;
    const impact = document.createElement("strong");
    impact.textContent = f.effectBps > 0 ? "Підвищує" : f.effectBps < 0 ? "Знижує" : "Майже не впливає";
    row.append(name, impact);
    return row;
  });
  el("factors").replaceChildren(...factors);
  hidden("factor-panel", !factors.length);
  hidden("forecast-event", !forecast?.transactionHash);
}

export function renderShipment(shipment, role, busy, replayEnabled) {
  const hasProof = Boolean(shipment.proofHash);
  el("shipment-state").update({
    value: shipmentStage(shipment.state, hasProof),
    hint: shipment.startedAt ? `Старт ${datetime(shipment.startedAt)} UTC` : "",
  });
  el("packets").update({ value: shipment.packetCount, progress: [shipment.packetCount, 24] });
  el("coverage").update({
    value: shipment.validBps == null ? "—" : percentage(shipment.validBps),
    hint: shipment.maxGapSeconds == null ? "" : `Найдовша перерва ${shipment.maxGapSeconds / 60} хв`,
  });
  const forecastResolved = ["confirmed", "skipped_insufficient_data", "failed"].includes(shipment.forecast?.status);
  hidden("run-12", forecastResolved || hasProof);
  hidden("run-24", !forecastResolved || hasProof);
  hidden("carrier-panel", !replayEnabled || role !== "carrier" || hasProof);
  el("run-12").disabled = busy;
  el("run-24").disabled = busy;
  text("carrier-action", forecastResolved ? "Звіт про рейс" : "Вимірювання рейсу");
  renderForecast(shipment.forecast);
  el("proof-status").update(hasProof ? "Готовий" : "Очікування", hasProof ? "good" : "");
  text("proof-summary", hasProof
    ? (shipment.breachSeconds > 0 ? `Температура поза нормою ${shipment.breachSeconds / 60} хв.` : "Порушень температури не зафіксовано.")
    : "Буде після 24-ї години.");
  hidden("proof-actions", !hasProof);
  el("download").href = `/api/shipments/${shipment.shipmentId}/proof`;
}
