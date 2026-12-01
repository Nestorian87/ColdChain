import { api } from "../api.js";
import { el, text } from "./components.js";

const step = 10;
const duration = 24 * 60;
const format = new Intl.NumberFormat("uk-UA", { maximumFractionDigits: 1 });
const degrees = (value) => `${format.format(value)} °C`;

export function bindTemperature() {
  const panel = el("temperature");
  const container = el("temperature-chart");
  let shipment;
  let series;
  let request = 0;

  async function load() {
    const id = ++request;
    container.replaceChildren();
    series = null;
    text("temperature-summary", "Завантаження…");
    try {
      const data = await api(`/shipments/${shipment.shipmentId}/temperature`);
      if (id !== request || !panel.open) return;
      const measured = data?.readings.filter((value) => value !== null) ?? [];
      if (!measured.length) {
        text("temperature-summary", "Поки немає вимірювань температури.");
        return;
      }
      const low = Math.min(...measured);
      const high = Math.max(...measured);
      const gaps = data.readings.length - measured.length;
      text("temperature-summary", [
        `Мінімум ${degrees(low)}, максимум ${degrees(high)}.`,
        `Норма ${format.format(data.minimumC)}–${degrees(data.maximumC)}.`,
        gaps ? `Пропущені вимірювання: ${gaps}.` : "",
        data.forecastMinute === null ? "" : `Прогноз на ${format.format(data.forecastMinute / 60)}-й годині.`,
      ].filter(Boolean).join(" "));
      series = { data, low, high, canvas: document.createElement("canvas") };
      series.canvas.setAttribute("aria-hidden", "true");
      container.append(series.canvas);
      redraw();
    } catch {
      if (id === request) text("temperature-summary", "Не вдалося завантажити вимірювання. Відкрийте графік ще раз.");
    }
  }

  function redraw() {
    if (!series || !panel.open || !container.clientWidth) return;
    drawTemperature(series, container.clientWidth);
  }
  window.addEventListener("resize", redraw);
  panel.addEventListener("toggle", () => {
    if (panel.open && shipment?.packetCount) load();
    else request++;
  });
  return (next) => {
    const changed = shipment?.shipmentId !== next.shipmentId;
    const updated = changed || shipment?.packetCount !== next.packetCount ||
      shipment?.forecast?.transactionHash !== next.forecast?.transactionHash;
    shipment = next;
    panel.hidden = !shipment.packetCount;
    if (changed || panel.hidden) panel.open = false;
    else if (updated && panel.open) load();
  };
}

function drawTemperature({ data, low, high, canvas }, width) {
  const height = 178;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const context = canvas.getContext("2d");
  context.scale(ratio, ratio);
  const left = 28;
  const right = width - 24;
  const top = 14;
  const bottom = height - 25;
  const minimum = Math.floor(Math.min(low, data.minimumC)) - 1;
  const maximum = Math.ceil(Math.max(high, data.maximumC)) + 1;
  const x = (minute) => left + minute / duration * (right - left);
  const y = (value) => bottom - (value - minimum) / (maximum - minimum) * (bottom - top);

  context.fillStyle = "#e8f1eb";
  context.fillRect(left, y(data.maximumC), right - left, y(data.minimumC) - y(data.maximumC));
  context.font = "12px system-ui";
  context.fillStyle = "#425249";
  context.textAlign = "right";
  context.textBaseline = "middle";
  for (const value of [data.minimumC, data.maximumC]) context.fillText(format.format(value), left - 5, y(value));
  context.textAlign = "center";
  for (const hour of [0, 6, 12, 18, 24]) context.fillText(`${hour} год`, x(hour * 60), bottom + 14);

  if (data.forecastMinute !== null) {
    context.strokeStyle = "#67766e";
    context.setLineDash([3, 4]);
    context.beginPath();
    context.moveTo(x(data.forecastMinute), top);
    context.lineTo(x(data.forecastMinute), bottom);
    context.stroke();
    context.setLineDash([]);
  }

  context.strokeStyle = "#245d47";
  context.fillStyle = "#245d47";
  context.lineWidth = 2;
  context.lineJoin = "round";
  context.beginPath();
  let previous = null;
  data.readings.forEach((value, index) => {
    if (value !== null) {
      const px = x(index * step);
      const py = y(value);
      if (previous === null) context.moveTo(px, py);
      else context.lineTo(px, py);
      context.fillRect(px - 1, py - 1, 2, 2);
    }
    previous = value;
  });
  context.stroke();
}
