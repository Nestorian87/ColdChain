const normalize = (value) => String(value).toLocaleLowerCase("uk").replaceAll("№", " ").trim();

export function matchesSearch(query, ...fields) {
  const text = normalize(fields.join(" "));
  return normalize(query).split(/\s+/).every((term) => text.includes(term));
}

export function pageOf(items, page, size = 15) {
  const pages = Math.max(1, Math.ceil(items.length / size));
  const current = Math.min(Math.max(page, 1), pages);
  return { rows: items.slice((current - 1) * size, current * size), current, pages };
}

export function renderPagination(container, current, pages, onPage) {
  if (!container.firstChild) {
    for (const [label, delta] of [["Попередня", -1], ["Наступна", 1]]) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button secondary";
      button.textContent = label;
      button.addEventListener("click", () => onPage(Number(container.dataset.page) + delta));
      container.append(button);
    }
    const status = document.createElement("span");
    status.setAttribute("aria-live", "polite");
    container.insertBefore(status, container.lastChild);
  }
  container.hidden = pages <= 1;
  container.dataset.page = current;
  const [previous, status, next] = container.children;
  previous.disabled = current === 1;
  next.disabled = current === pages;
  status.textContent = `${current} / ${pages}`;
}
