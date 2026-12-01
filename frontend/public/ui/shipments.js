import { el, hidden, tableRow } from "./components.js";
import { shipmentStage } from "./format.js";
import { matchesSearch, pageOf, renderPagination } from "./search.js";

export function bindShipments(entries, onSelect) {
  const picker = el("shipment-picker");
  const trigger = el("shipment-select");
  const panel = el("shipment-options");
  const quickSearch = el("shipment-quick-search");
  const listSearch = el("shipments-search");
  let page = 1;
  let selected;
  let busy = false;

  const filtered = (query) => entries.filter((entry) => matchesSearch(query, entry.shipmentId, entry.name));
  function close(restoreFocus = false) {
    panel.hidden = true;
    trigger.setAttribute("aria-expanded", "false");
    if (restoreFocus) trigger.focus();
  }
  function renderPicker() {
    const results = filtered(quickSearch.value);
    hidden("picker-empty", results.length > 0);
    el("shipment-matches").replaceChildren(...results.map((entry) => {
      const row = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = entry.name;
      if (entry.shipmentId === selected) button.setAttribute("aria-current", "true");
      button.addEventListener("click", () => {
        close(true);
        onSelect(entry.shipmentId);
      });
      row.append(button);
      return row;
    }));
  }
  function renderList() {
    const { rows, current, pages } = pageOf(filtered(listSearch.value), page);
    page = current;
    hidden("shipments-empty", rows.length > 0);
    el("shipment-rows").replaceChildren(...rows.map((entry) => tableRow(
      [entry.name, shipmentStage(entry.state, entry.hasProof)], {
        label: "Відкрити", accessibleLabel: `Відкрити рейс №${entry.shipmentId}`,
        onClick: () => { if (!busy) onSelect(entry.shipmentId); },
      },
    )));
    renderPagination(el("shipments-pages"), current, pages, (next) => {
      page = next;
      renderList();
    });
  }

  trigger.disabled = entries.length === 0;
  trigger.addEventListener("click", () => {
    if (!panel.hidden) { close(); return; }
    trigger.setAttribute("aria-expanded", "true");
    panel.hidden = false;
    quickSearch.value = "";
    renderPicker();
    quickSearch.focus();
  });
  quickSearch.addEventListener("input", renderPicker);
  quickSearch.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.isComposing) return;
    const first = el("shipment-matches").querySelector("button");
    if (first) first.click();
  });
  picker.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !panel.hidden) close(true);
  });
  picker.addEventListener("focusout", (event) => {
    if (event.relatedTarget && !picker.contains(event.relatedTarget)) close();
  });
  document.addEventListener("pointerdown", (event) => {
    if (!picker.contains(event.target)) close();
  });
  listSearch.addEventListener("input", () => {
    page = 1;
    renderList();
  });
  renderList();

  return {
    replace(next) {
      entries = next;
      renderList();
      trigger.disabled = busy || entries.length === 0;
    },
    update(shipment) {
      selected = shipment.shipmentId;
      const entry = entries.find((item) => item.shipmentId === selected);
      if (entry) {
        entry.state = shipment.state;
        entry.hasProof = Boolean(shipment.proofHash);
      }
      renderList();
    },
    setBusy(value) {
      busy = value;
      if (busy) close();
      trigger.disabled = busy || entries.length === 0;
    },
  };
}
