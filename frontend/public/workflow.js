import { api } from "./api.js";
import { el, feedback } from "./ui/components.js";

const walletSteps = {
  model: ["Зареєструвати модель", "адміністратор", "admin"],
  batch: ["Зареєструвати партію", "постачальник", "supplier"],
  authorize: ["Дозволити перевезення", "постачальник", "supplier"],
  create: ["Створити рейс і внести депозит", "покупець", "buyer"],
  offerCarrier: ["Запропонувати передачу партії", "постачальник", "supplier"],
  acceptCarrier: ["Прийняти партію", "перевізник", "carrier"],
  start: ["Почати рейс", "перевізник", "carrier"],
  deliver: ["Підтвердити доставку", "перевізник", "carrier"],
  offerBuyer: ["Передати партію покупцеві", "перевізник", "carrier"],
  acceptBuyer: ["Прийняти доставлену партію", "покупець", "buyer"],
  propose: ["Запропонувати розрахунок", "покупець", "buyer"],
  finalize: ["Завершити розрахунок", "покупець", "buyer"],
  resolve: ["Вирішити спір", "арбітр", "arbiter"],
  withdrawBuyer: ["Вивести нарахування покупця", "покупець", "buyer"],
  withdrawCarrier: ["Вивести нарахування перевізника", "перевізник", "carrier"],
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
  function render() {
    form.hidden = Boolean(draft);
    el("workflow-step").hidden = !draft;
    if (!draft) return;
    const step = action();
    const info = plan(step);
    const label = draft.pending ? "Перевірити підтвердження" : info?.[0] || oracle[step]?.[0];
    next.hidden = !label;
    next.disabled = busy;
    next.textContent = label || "";
    el("workflow-reset").disabled = busy;
    el("workflow-open").hidden = !draft.shipment;
    el("workflow-role").textContent = info
      ? `Акаунт у MetaMask — ${info[1]} (${address(info[2])}).`
      : oracle[step] ? `Прогноз і звіт готує оракул. Підтвердь запит акаунтом покупця або перевізника.`
        : `Рейс №${draft.shipment} завершено.`;
    link.hidden = config.local || !draft.lastTx;
    if (!link.hidden) link.href = `https://sepolia.etherscan.io/tx/${draft.lastTx}`;
  }
  async function account() {
    const provider = window.ethereum;
    if (!provider) throw new Error("Відкрий сайт у браузері з MetaMask.");
    const [sender] = await provider.request({ method: "eth_requestAccounts" });
    const chainId = await provider.request({ method: "eth_chainId" });
    if (Number(chainId) !== health.chainId) {
      throw new Error(config.local ? "Вибери локальну мережу Hardhat у MetaMask." : "Вибери Sepolia у MetaMask.");
    }
    if (!sender) throw new Error("Підключи акаунт MetaMask.");
    return [provider, sender];
  }
  function advance() {
    draft.index++;
    save();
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
        draft.settlement = progress.state === 4 ? "resolve" : "finalize";
        save();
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
      feedback("workflow-feedback", "Транзакцію підтверджено.");
      return;
    }
    throw new Error("Транзакція ще очікує підтвердження. Перевір її повторно.");
  }
  async function runOracle(step, provider, sender) {
    const [, hour] = oracle[step];
    const progress = await api(`/workflow/${draft.shipment}/progress`);
    const available = progress.startedAt + hour * 3600;
    if (!config.local && progress.now < available) throw new Error(`Доступно з ${localTime(available)}.`);
    if (![draft.buyer, draft.carrier].some((item) => item.toLowerCase() === sender.toLowerCase())) {
      throw new Error("Вибери акаунт покупця або перевізника.");
    }
    const path = `/workflow/${draft.shipment}`;
    const { message } = await api(`${path}/message/${hour}`);
    const bytes = new TextEncoder().encode(message);
    const data = "0x" + Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    const signature = await provider.request({ method: "personal_sign", params: [data, sender] });
    feedback("workflow-feedback", "Оракул обробляє вимірювання…");
    for (let attempt = 0; attempt < 60; attempt++) {
      const outcome = await post(`${path}/oracle`, { hour, signature });
      if (outcome.status === "confirmed" || (step === "forecast" && outcome.status === "skipped_insufficient_data")) {
        advance();
        feedback("workflow-feedback", outcome.status === "confirmed" ? "Запис підтверджено." : "Даних для прогнозу недостатньо.");
        return;
      }
      if (["waiting_for_packets", "retry_pending", "submitted"].includes(outcome.status)) { await pause(4000); continue; }
      if (outcome.availableAt) throw new Error(`Доступно з ${localTime(outcome.availableAt)}.`);
      throw new Error("Оракул ще не підтвердив результат. Перевір стан рейсу.");
    }
    throw new Error("Оракул очікує підтвердження. Натисни кнопку повторно, щоб продовжити.");
  }
  async function operate(task) {
    if (busy) return;
    busy = true;
    next.disabled = true;
    feedback("workflow-feedback");
    try { await task(); }
    catch (error) { feedback("workflow-feedback", error.code === 4001 ? "Дію скасовано в MetaMask." : error.message, true); }
    finally { busy = false; render(); }
  }
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    operate(async () => {
      const input = new FormData(form);
      const buyer = input.get("buyer"), carrier = input.get("carrier");
      const response = await post("/workflow/drafts", { buyer, carrier, missing: input.get("scenario") === "missing" });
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
    if (sender.toLowerCase() !== address(role).toLowerCase()) throw new Error(`Перемкни MetaMask на акаунт ${plan(step)[1]}.`);
    const tx = await post("/workflow/transactions", {
      draft: draft.draft, account: sender, action: step === "settlement" ? draft.settlement : step,
      batch: draft.batch, shipment: draft.shipment,
    });
    draft.pending = await provider.request({ method: "eth_sendTransaction", params: [tx] });
    draft.lastTx = draft.pending;
    save();
    await confirmPending();
  }));
  el("workflow-open").addEventListener("click", () => operate(() => onOpen(draft.shipment)));
  el("workflow-reset").addEventListener("click", () => {
    if (action() && !window.confirm("Почати новий сценарій? Поточні транзакції залишаться в мережі.")) return;
    draft = null;
    save();
    feedback("workflow-feedback");
    render();
  });
  render();
}
