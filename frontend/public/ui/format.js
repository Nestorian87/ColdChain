export const percentage = (bps) => new Intl.NumberFormat("uk-UA", {
  style: "percent", maximumFractionDigits: 2,
}).format(bps / 10000);

export const datetime = (seconds) => new Intl.DateTimeFormat("uk-UA", {
  dateStyle: "medium", timeStyle: "short", timeZone: "UTC",
}).format(new Date(seconds * 1000));

export const operationNames = {
  waiting_for_window: "Чекаємо на вимірювання", waiting_for_packets: "Чекаємо на дані",
  ready: "Готово", submitting: "Відправляється", submitted: "Очікує підтвердження",
  confirmed: "Підтверджено", retry_pending: "Спробуємо знову", failed: "Помилка",
  skipped_insufficient_data: "Замало вимірювань",
};

export function shipmentStage(state, hasProof = false) {
  const stages = {
    ready: "Ще не почався", funded: "Готовий до старту",
    in_transit: hasProof ? "Вимірювання завершено" : "У дорозі",
    delivered: "Доставлено", proposed: "Очікує рішення", disputed: "На розгляді",
    settled: "Завершено", cancelled: "Скасовано",
  };
  return stages[state] ?? "Стан невідомий";
}
