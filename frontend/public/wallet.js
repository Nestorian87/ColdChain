export function bindWallet(button, status, expectedChainId) {
  const provider = window.ethereum;
  let accounts = [];
  let chainId;
  function update() {
    if (!accounts.length) {
      button.textContent = "Підключити гаманець";
      status.textContent = "Гаманець від’єднано.";
      return;
    }
    const address = accounts[0];
    button.textContent = `${address.slice(0, 6)}…${address.slice(-4)}`;
    status.textContent = Number(chainId) === expectedChainId
      ? `Мережа ${expectedChainId} підключена.`
      : `Виберіть мережу ${expectedChainId} у гаманці. Поточна мережа ${Number(chainId)}.`;
  }
  if (provider?.on) {
    provider.on("accountsChanged", (next) => { accounts = next; update(); });
    provider.on("chainChanged", (next) => { chainId = next; update(); });
  }
  button.addEventListener("click", async () => {
    if (!provider) {
      status.textContent = "Гаманець у браузері не знайдено.";
      return;
    }
    button.disabled = true;
    try {
      accounts = await provider.request({ method: "eth_requestAccounts" });
      chainId = await provider.request({ method: "eth_chainId" });
      update();
    } catch {
      status.textContent = "Підключення гаманця скасовано або недоступне.";
    } finally {
      button.disabled = false;
    }
  });
}
