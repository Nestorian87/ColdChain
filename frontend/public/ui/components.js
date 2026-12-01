export const el = (id) => document.getElementById(id);
export const text = (id, value) => { el(id).textContent = value ?? ""; };
export const hidden = (id, value) => { el(id).hidden = value; };

export function feedback(id, message = "", error = false) {
  el(id).classList.toggle("error", error);
  text(id, message);
  hidden(id, !message);
}

class MetricCard extends HTMLElement {
  connectedCallback() {
    if (this.valueNode) return;
    this.classList.add("metric");
    const label = document.createElement("h2");
    label.textContent = this.getAttribute("label");

    const value = document.createElement("strong");
    this.valueNode = document.createElement("span");
    this.valueNode.textContent = "—";
    value.append(this.valueNode);
    if (this.hasAttribute("suffix")) {
      const suffix = document.createElement("small");
      suffix.textContent = this.getAttribute("suffix");
      value.append(suffix);
    }
    this.hintNode = document.createElement("small");
    this.hintNode.hidden = true;
    this.append(label, value, this.hintNode);
    if (this.hasAttribute("progress-label")) {
      this.meter = document.createElement("div");
      this.meter.className = "meter";
      this.meter.setAttribute("role", "progressbar");
      this.meter.setAttribute("aria-label", this.getAttribute("progress-label"));
      this.meter.setAttribute("aria-valuemin", "0");
      this.fill = document.createElement("span");
      this.meter.append(this.fill);
      this.append(this.meter);
      this.update({ value: 0, progress: [0, Number(this.getAttribute("progress-max"))] });
    }
  }

  update({ value, hint, progress }) {
    this.valueNode.textContent = value;
    this.hintNode.textContent = hint ?? "";
    this.hintNode.hidden = !hint;
    if (progress) {
      const [completed, total] = progress;
      this.fill.style.width = `${completed / total * 100}%`;
      this.meter.setAttribute("aria-valuenow", String(completed));
      this.meter.setAttribute("aria-valuemax", String(total));
    }
  }
}

class StatusBadge extends HTMLElement {
  connectedCallback() {
    this.classList.add("pill");
  }

  update(label, tone = "") {
    this.textContent = label;
    this.classList.toggle("good", tone === "good");
    this.classList.toggle("bad", tone === "bad");
  }
}

export function tableRow(values, action) {
  const row = document.createElement("tr");
  for (const value of values) row.insertCell().textContent = value;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "text-button";
  button.textContent = action.label;
  button.setAttribute("aria-label", action.accessibleLabel);
  button.addEventListener("click", action.onClick);
  row.insertCell().append(button);
  return row;
}

customElements.define("cc-metric", MetricCard);
customElements.define("cc-status", StatusBadge);
