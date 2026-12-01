import { el, hidden, tableRow, text } from "./components.js";
import { datetime, percentage } from "./format.js";
import { matchesSearch, pageOf, renderPagination } from "./search.js";

const eventNames = {
  PacketCommitted: "Отримано вимірювання", ForecastSubmitted: "Прогноз готовий", TelemetryClosed: "Звіт готовий",
  ShipmentCreated: "Рейс створено", ShipmentStarted: "Рейс розпочато", Delivered: "Партію доставлено",
  SettlementProposed: "Запропоновано розрахунок", Disputed: "Передано на розгляд",
  Settled: "Розрахунок завершено", Cancelled: "Рейс скасовано",
};

function eventDetails(event) {
  const data = event.payload;
  if (event.event === "PacketCommitted") {
    return [["Година рейсу", data.seq + 1], ["Отримано вимірювань", percentage(data.valid_bps)]];
  }
  if (event.event === "ForecastSubmitted") {
    return [["Ризик псування", percentage(data.score_bps)]];
  }
  if (event.event === "TelemetryClosed") {
    return [["Отримано вимірювань", percentage(data.valid_bps)],
      ["Час поза нормою", `${data.breach_seconds / 60} хв`]];
  }
  return [];
}

export function bindAudit(onOpen) {
  let events = [];
  let page = 1;
  function render() {
    const filter = el("event-filter").value;
    const query = el("event-search").value;
    const visible = events.filter((event) => {
      const name = eventNames[event.event] ?? "Запис рейсу";
      return (!filter || event.event === filter) &&
        matchesSearch(query, name, event.transactionHash, datetime(event.timestamp),
          ...eventDetails(event).map(([, value]) => value));
    }).reverse();
    const { rows, current, pages } = pageOf(visible, page);
    page = current;
    text("empty-events", events.length ? "Збігів не знайдено." : "Для цього рейсу ще немає подій.");
    hidden("empty-events", rows.length > 0);
    el("events").replaceChildren(...rows.map((event) => {
      const name = eventNames[event.event] ?? "Запис рейсу";
      return tableRow([name, `${datetime(event.timestamp)} UTC`, "Підтверджено"], {
        label: "Відкрити",
        accessibleLabel: `Відкрити запис «${name}»`,
        onClick: () => onOpen(event.transactionHash),
      });
    }));
    renderPagination(el("audit-pages"), current, pages, (next) => { page = next; render(); });
  }
  for (const id of ["event-search", "event-filter"]) {
    el(id).addEventListener("input", () => { page = 1; render(); });
  }
  return (next, reset = false) => {
    events = next;
    if (reset) {
      el("event-search").value = "";
      el("event-filter").value = "";
      page = 1;
    }
    render();
  };
}

export function showEvent(event) {
  text("event-title", eventNames[event.event] ?? "Запис рейсу");
  text("event-meta", `${datetime(event.timestamp)} UTC${event.simulated ? " · Навчальний запис" : ""}`);
  text("event-hash", event.transactionHash);
  el("event-body").replaceChildren(...eventDetails(event).flatMap(([label, value]) => {
    const term = document.createElement("dt");
    term.textContent = label;
    const description = document.createElement("dd");
    description.textContent = value;
    return [term, description];
  }));
  el("event-dialog").querySelector("details").open = false;
  el("event-dialog").showModal();
}
