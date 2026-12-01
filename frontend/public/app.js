import { api, setSession } from "./api.js";
import { bindWallet } from "./wallet.js";
import { bindWorkflow } from "./workflow.js";

import { el, feedback, hidden, text } from "./ui/components.js";
import { operationNames } from "./ui/format.js";
import { renderShipment } from "./ui/overview.js";
import { bindAudit, showEvent } from "./ui/audit.js";
import { bindTemperature } from "./ui/temperature.js";
import { bindShipments } from "./ui/shipments.js";

const state = { role: "buyer", shipment: "1", tab: "overview", snapshot: null, busy: false, replay: false };
const endpoint = () => `/shipments/${state.shipment}`;
const updateAudit = bindAudit(openEvent);
const updateTemperature = bindTemperature();
let shipments;

function showTab(tab) {
  state.tab = tab;
  document.querySelectorAll("[data-tab]").forEach((button) => {
    if (button.dataset.tab === tab) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  for (const name of ["shipments", "overview", "audit", "workflow"]) hidden(name, name !== tab);
  hidden("shipment-picker", tab === "shipments" || tab === "workflow");
  hidden("shipment-title", tab === "workflow");
  text("shipment-title", tab === "shipments" ? "Рейси" : `Рейс №${state.shipment}`);
}

async function load(shipmentId = state.shipment) {
  const path = `/shipments/${shipmentId}`;
  const [shipment, events] = await Promise.all([api(path), api(`${path}/audit`)]);
  const changed = state.snapshot?.shipmentId !== shipmentId;
  state.shipment = shipmentId;
  state.snapshot = shipment;
  shipments.update(shipment);
  renderShipment(shipment, state.role, state.busy, state.replay);
  updateAudit(events, changed);
  updateTemperature(shipment);
  showTab(state.tab);
}

async function selectShipment(shipmentId) {
  if (state.busy) return;
  state.busy = true;
  shipments.setBusy(true);
  feedback("verify-result");
  feedback("notice");
  try {
    if (shipmentId !== state.snapshot?.shipmentId) await load(shipmentId);
    if (state.tab === "shipments") {
      showTab("overview");
      el("shipment-title").focus();
    }
  } catch (error) {
    feedback("notice", error.message, true);
  } finally {
    state.busy = false;
    shipments.setBusy(false);
    if (state.snapshot) renderShipment(state.snapshot, state.role, false, state.replay);
    showTab(state.tab);
  }
}

async function openEvent(hash) {
  const shipment = state.shipment;
  try {
    const event = await api(`${endpoint()}/audit/${hash}`);
    if (shipment === state.shipment) showEvent(event);
  } catch (error) {
    feedback("notice", error.message, true);
  }
}

async function replay(hour) {
  if (state.busy) return;
  state.busy = true;
  shipments.setBusy(true);
  el("role").disabled = true;
  renderShipment(state.snapshot, state.role, state.busy, state.replay);
  feedback("notice", "Обробляємо вимірювання…");
  try {
    const result = await api(`${endpoint()}/replay/${hour}`, { method: "POST" });
    await load();
    feedback("notice", result.status === "confirmed"
      ? (hour === 12 ? "Прогноз підтверджено." : "Звіт підготовлено.")
      : operationNames[result.status]);
  } catch (error) {
    feedback("notice", error.message, true);
  } finally {
    state.busy = false;
    shipments.setBusy(false);
    el("role").disabled = false;
    renderShipment(state.snapshot, state.role, state.busy, state.replay);
  }
}

async function verify(file) {
  const shipment = state.shipment;
  feedback("verify-result", "Перевіряємо…");
  try {
    const opts = { method: "POST" };
    if (file) {
      opts.headers = { "Content-Type": "application/octet-stream" };
      opts.body = file;
    }
    await api(`${endpoint()}/proof/verify`, opts);
    if (shipment === state.shipment) {
      feedback("verify-result", "Звіт збігається з оригіналом.");
    }
  } catch (error) {
    if (shipment === state.shipment) feedback("verify-result", error.message, true);
  }
}

async function init() {
  const health = await api("/health");
  state.replay = health.mode === "simulated";
  bindWallet(el("wallet"), el("wallet-status"), health.chainId);
  const session = await api("/session").catch((error) => {
    if (error.status !== 401) throw error;
    return setSession(state.role);
  });
  state.role = session.role;
  el("role").value = state.role;
  const entries = await api("/shipments");
  shipments = bindShipments(entries, selectShipment);
  if (health.workflow) {
    await bindWorkflow(health, async (id) => {
      shipments.replace(await api("/shipments"));
      showTab("overview");
      await selectShipment(id);
    });
    document.querySelector('[data-tab="workflow"]').hidden = false;
    el("workflow-create").hidden = false;
    el("workflow-create").addEventListener("click", () => showTab("workflow"));
  }
  if (entries.length) await load(entries[0].shipmentId);
  else showTab("shipments");
}

el("role").addEventListener("change", async (event) => {
  const select = event.target;
  select.disabled = true;
  try {
    const session = await setSession(select.value);
    state.role = session.role;
    if (state.snapshot) renderShipment(state.snapshot, state.role, state.busy, state.replay);
    feedback("notice");
  } catch (error) {
    select.value = state.role;
    feedback("notice", error.message, true);
  } finally {
    select.disabled = false;
  }
});
document.querySelectorAll("[data-tab]").forEach((button) => {
  button.addEventListener("click", () => showTab(button.dataset.tab));
});
el("run-12").addEventListener("click", () => replay(12));
el("run-24").addEventListener("click", () => replay(24));
el("verify").addEventListener("click", () => verify());
el("upload").addEventListener("change", (event) => {
  const file = event.target.files[0];
  if (file) verify(file);
  event.target.value = "";
});
el("forecast-event").addEventListener("click", () => openEvent(state.snapshot.forecast.transactionHash));
init().catch((error) => feedback("notice", error.message, true));
