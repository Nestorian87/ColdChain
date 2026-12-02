import { api } from "./api.js";
import { el, feedback } from "./ui/components.js";
import { percentage } from "./ui/format.js";

const walletSteps = {
  model: ["Зареєструвати модель прогнозування", "Адміністратор", "admin"],
  batch: ["Зареєструвати партію", "Постачальник", "supplier"],
  authorize: ["Підтвердити дозвіл на перевезення", "Постачальник", "supplier"],
  create: ["Створити рейс і внести депозит", "Покупець", "buyer"],
  offerCarrier: ["Передати партію перевізнику", "Постачальник", "supplier"],
  acceptCarrier: ["Прийняти партію", "Перевізник", "carrier"],
  start: ["Почати рейс", "Перевізник", "carrier"],
  deliver: ["Підтвердити доставку", "Перевізник", "carrier"],
  offerBuyer: ["Передати партію покупцеві", "Перевізник", "carrier"],
  acceptBuyer: ["Прийняти доставлену партію", "Покупець", "buyer"],
  propose: ["Запропонувати розрахунок", "Покупець", "buyer"],
  finalize: ["Завершити розрахунок", "Покупець", "buyer"],
  resolve: ["Підтвердити рішення за спором", "Арбітр", "arbiter"],
  withdrawBuyer: ["Вивести нарахування покупця", "Покупець", "buyer"],
  withdrawCarrier: ["Вивести нарахування перевізника", "Перевізник", "carrier"],
};
const sequence = ["model", "batch", "authorize", "create", "offerCarrier", "acceptCarrier", "start",
  "forecast", "proof", "deliver", "offerBuyer", "acceptBuyer", "propose",
  "settlement", "withdrawBuyer", "withdrawCarrier"];
const oracle = { forecast: ["Підготувати прогноз", 12], proof: ["Підготувати звіт", 24] };
const post = (path, body) => api(path, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});
const localTime = (seconds) => new Date(seconds * 1000).toLocaleString("uk-UA");
const pause = (delay) => new Promise((resolve) => setTimeout(resolve, delay));

export async function bindWorkflow(health, onOpen) {
  const config = await api("/workflow");
  const key = `coldchain-workflow:${health.chainId}:${config.admin}`;
  const form = el("workflow-form");
  const next = el("workflow-next");
  const link = el("workflow-tx");
  const share = el("workflow-carrier-share");
  const dispute = el("workflow-dispute");
  let draft = JSON.parse(localStorage.getItem(key) || "null");
  let busy = false;
  if (config.local) {
    form.elements.buyer.value = config.buyer;
    form.elements.carrier.value = config.carrier;
  }
  function save() {
    if (draft) localStorage.setItem(key, JSON.stringify(draft));
    else localStorage.removeItem(key);
  }
  const action = () => sequence[draft.index];
  const plan = (step) => walletSteps[step === "settlement" ? draft.settlement : step];
  const address = (role) => draft[role] || config[role];
  const role = el("workflow-role");
  const signer = el("workflow-signer");
  const status = el("workflow-status");

  const carrierShare = () => draft.carrierBps ?? config.arbitrationCarrierBps;

  function renderAllocation() {
    if (!share.validity.valid && !draft.pending) {
      el("workflow-allocation").hidden = true;
      next.textContent = "Підтвердити розподіл";
      next.disabled = true;
      return;
    }
    el("workflow-allocation").hidden = false;
    const bps = carrierShare();
    const otherBps = 10000 - bps;
    const deposit = BigInt(draft.fee ?? "0");
    const carrier = deposit * BigInt(bps) / 10000n;
    const payout = (value, amount) => draft.fee ? `${percentage(value)} · ${amount} wei` : percentage(value);
    el("workflow-carrier-payout").textContent = payout(bps, carrier);
    el("workflow-buyer-payout").textContent = payout(otherBps, deposit - carrier);
    next.textContent = draft.pending ? "Перевірити статус" : `Підтвердити ${percentage(bps)} перевізнику / ${percentage(otherBps)} покупцеві`;
    next.disabled = busy || (!draft.pending && !share.validity.valid);
  }

  function render() {
    form.hidden = Boolean(draft);
    el("workflow-step").hidden = !draft;
    el("workflow-title").textContent = draft?.shipment ? `Рейс №${draft.shipment}` : "Новий рейс";
    status.hidden = !draft;
    dispute.hidden = true;
    if (!draft) return;

    const step = action();
    const info = plan(step);
    const engine = oracle[step];
    const stepLabel = info?.[0] || engine?.[0] || (step === "settlement" ? "Розрахунок" : "");
    next.hidden = !stepLabel && !draft.pending;
    next.disabled = busy;
    next.textContent = draft.pending ? "Перевірити статус" : stepLabel;
    el("workflow-reset").disabled = busy;
    el("workflow-open").hidden = !draft.shipment;

    status.update(draft.pending ? "Очікує підтвердження" : !step ? "Завершено" :
      info?.[2] === "arbiter" ? "На розгляді" : draft.shipment ? "У роботі" : "Підготовка", !step ? "good" : "");
    role.hidden = !info && !engine;
    el("workflow-role-label").textContent = engine ? "Хто може підписати" : "Відповідальна сторона";
    el("workflow-role-name").textContent = info?.[1] ?? "Покупець або перевізник";
    const signerAddress = info ? address(info[2]) : "";
    signer.hidden = !signerAddress;
    signer.textContent = signerAddress ? `${signerAddress.slice(0, 6)}…${signerAddress.slice(-4)}` : "";
    signer.title = signerAddress;
    if (step === "settlement" && draft.settlement === "resolve") {
      dispute.hidden = false;
      share.disabled = busy || Boolean(draft.pending);
      share.value = String(carrierShare() / 100);
      renderAllocation();
    }
    link.hidden = config.local || !draft.lastTx;
    if (!link.hidden) link.href = `https://sepolia.etherscan.io/tx/${draft.lastTx}`;
  }
  async function account() {
    const provider = window.ethereum;
    if (!provider) throw new Error("Гаманець у браузері недоступний.");
    const [sender] = await provider.request({ method: "eth_requestAccounts" });
    const chainId = await provider.request({ method: "eth_chainId" });
    if (Number(chainId) !== health.chainId) {
      throw new Error(config.local ? "Мережа гаманця не збігається з мережею рейсу (Hardhat)." : "Мережа гаманця не збігається з мережею рейсу (Sepolia).");
    }
    if (!sender) throw new Error("Гаманець не підключено.");
    return [provider, sender];
  }
  function advance() {
    draft.index++;
    save();
  }
  function updateSettlement(progress) {
    draft.settlement = progress.state === 4 ? "resolve" : "finalize";
    draft.fee = progress.fee;
    save();
  }
  async function syncSettlement() {
    if (draft && action() === "settlement" && !draft.pending) {
      updateSettlement(await api(`/workflow/${draft.shipment}/progress`));
    }
  }
  async function prepareStep() {
    const step = action();
    if (step === "settlement" || step?.startsWith("withdraw") || step === "deliver") {
      const progress = await api(`/workflow/${draft.shipment}/progress`);
      const available = step === "deliver" ? progress.startedAt + 86400 : progress.challengeUntil;
      if ((step === "deliver" || (step === "settlement" && progress.state === 3)) && available > progress.now) {
        if (!config.local || step === "deliver") throw new Error(`Доступно з ${localTime(available)}.`);
        await post(`/workflow/${draft.shipment}/settlement-clock`, {});
      }
      if (step === "settlement") {
        if (progress.state === 5) { advance(); return false; }
        const previewed = draft.settlement === "resolve";
        updateSettlement(progress);
        if (draft.settlement === "resolve" && (!previewed || !share.validity.valid)) return false;
      }
      if ((step === "withdrawBuyer" && progress.buyerCredit === "0") ||
          (step === "withdrawCarrier" && progress.carrierCredit === "0")) { advance(); return false; }
    }
    return true;
  }
  async function confirmPending() {
    for (let attempt = 0; attempt < 20; attempt++) {
      const receipt = await api(`/workflow/receipts/${draft.pending}`);
      if (receipt.status === "pending") { await pause(1500); continue; }
      draft.pending = null;
      save();
      if (receipt.status !== "confirmed") throw new Error("Контракт відхилив транзакцію.");
      if (receipt.batchId) draft.batch = receipt.batchId;
      if (receipt.shipmentId) draft.shipment = receipt.shipmentId;
      advance();
      await syncSettlement().catch(() => {});
      feedback("workflow-feedback", "Транзакцію підтверджено.");
      return;
    }
    throw new Error("Транзакція ще очікує підтвердження.");
  }
  async function runOracle(step, provider, sender) {
    const [, hour] = oracle[step];
    const progress = await api(`/workflow/${draft.shipment}/progress`);
    const available = progress.startedAt + hour * 3600;
    if (!config.local && progress.now < available) throw new Error(`Доступно з ${localTime(available)}.`);
    if (![draft.buyer, draft.carrier].some((item) => item.toLowerCase() === sender.toLowerCase())) {
      throw new Error("Для цього запиту потрібен підпис покупця або перевізника рейсу.");
    }
    const path = `/workflow/${draft.shipment}`;
    const { message } = await api(`${path}/message/${hour}`);
    const bytes = new TextEncoder().encode(message);
    const data = "0x" + Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    const signature = await provider.request({ method: "personal_sign", params: [data, sender] });
    feedback("workflow-feedback", "Обробка вимірювань…");
    for (let attempt = 0; attempt < 60; attempt++) {
      const outcome = await post(`${path}/oracle`, { hour, signature });
      if (outcome.status === "confirmed" || (step === "forecast" && outcome.status === "skipped_insufficient_data")) {
        advance();
        feedback("workflow-feedback", outcome.status === "confirmed" ? "Запис підтверджено." : "Даних для прогнозу недостатньо.");
        return;
      }
      if (["waiting_for_packets", "retry_pending", "submitted"].includes(outcome.status)) { await pause(4000); continue; }
      if (outcome.availableAt) throw new Error(`Доступно з ${localTime(outcome.availableAt)}.`);
      throw new Error("Підготовку результату не підтверджено.");
    }
    throw new Error("Обробка триває. Підтвердження ще не надійшло.");
  }
  async function operate(task) {
    if (busy) return;
    busy = true;
    next.disabled = true;
    share.disabled = true;
    feedback("workflow-feedback");
    try { await task(); }
    catch (error) { feedback("workflow-feedback", error.code === 4001 ? "Запит на підпис скасовано." : error.message, true); }
    finally { busy = false; render(); }
  }
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    operate(async () => {
      const input = new FormData(form);
      const buyer = input.get("buyer"), carrier = input.get("carrier");
      const response = await post("/workflow/drafts", { buyer, carrier, scenario: input.get("scenario") });
      draft = { ...response, buyer, carrier, batch: 0, shipment: 0, index: response.registered ? 1 : 0 };
      save();
    });
  });
  next.addEventListener("click", () => operate(async () => {
    if (draft.pending) { await confirmPending(); return; }
    if (!await prepareStep()) return;
    const step = action();
    const [provider, sender] = await account();
    if (oracle[step]) { await runOracle(step, provider, sender); return; }
    const [,, role] = plan(step);
    if (sender.toLowerCase() !== address(role).toLowerCase()) throw new Error("Підключений гаманець не відповідає учаснику цього етапу.");
    const method = step === "settlement" ? draft.settlement : step;
    const tx = await post("/workflow/transactions", {
      draft: draft.draft, account: sender, action: method,
      batch: draft.batch, shipment: draft.shipment,
      ...(method === "resolve" && { carrier_bps: carrierShare() }),
    });
    draft.pending = await provider.request({ method: "eth_sendTransaction", params: [tx] });
    draft.lastTx = draft.pending;
    save();
    await confirmPending();
  }));
  share.addEventListener("input", () => {
    if (share.validity.valid) {
      draft.carrierBps = Math.round(share.valueAsNumber * 100);
      save();
    }
    renderAllocation();
  });
  el("workflow-open").addEventListener("click", () => operate(() => onOpen(draft.shipment)));
  el("workflow-reset").addEventListener("click", () => {
    if (action() && !window.confirm("Відкрити нову чернетку? Підтверджені дії поточного рейсу буде збережено.")) return;
    draft = null;
    save();
    feedback("workflow-feedback");
    render();
  });
  await syncSettlement().catch(() => {});
  render();
}
