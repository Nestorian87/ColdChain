const messages = {
  CARRIER_REQUIRED: "Ця дія доступна лише перевізнику.",
  FORECAST_WINDOW_REQUIRED: "Спочатку відтворіть перші 12 годин.",
  INTEGRITY_MISMATCH: "Файл відрізняється від оригіналу. Завантажте звіт і перевірте його повторно.",
  PROOF_UNAVAILABLE: "Звіт ще не готовий.",
  DATA_UNAVAILABLE: "Частини даних немає.",
  STORAGE_UNAVAILABLE: "Сховище тимчасово недоступне. Спробуйте ще раз.",
  SESSION_REQUIRED: "Оберіть роль повторно.",
  TRANSACTION_UNAVAILABLE: "Запис не знайдено.",
  DOCUMENT_TOO_LARGE: "Виберіть файл розміром до 128 КіБ.",
  WrongWalletAccount: "Підключений гаманець не має права виконати цю дію.",
  DistinctParticipants: "Адреси покупця й перевізника мають бути різними.",
  OracleSignerRequired: "Оракул ще не налаштований для цієї мережі.",
  TooEarly: "Ця дія стане доступною після завершення часового вікна.",
  TooLate: "Часове вікно для цієї дії минуло.",
  UnknownShipment: "Рейс не знайдено.",
};

export async function api(path, options) {
  const response = await fetch(`/api${path}`, options);
  if (!response.ok) {
    const result = await response.json().catch(() => ({}));
    const error = new Error(messages[result.detail] || "Дію не вдалося виконати. Спробуйте ще раз.");
    error.status = response.status;
    throw error;
  }
  if (response.status !== 204) return response.json();
}

export function setSession(role) {
  return api("/session", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role }),
  });
}
