// Live totals and row handling for the invoice form.
// The server recalculates everything on save; this only mirrors app/calc.py.
(function () {
  const form = document.getElementById("invoice-form");
  if (!form) return;
  const currency = form.dataset.currency || "£";
  const dateFormat = form.dataset.dateFormat || "%d/%m/%y";
  const tbody = document.querySelector("#items tbody");
  const template = document.getElementById("row-template");

  function parseMoney(v) {
    const s = String(v || "").replace(/[£$€,\s]/g, "");
    if (!s) return null;
    const n = Number(s);
    return isFinite(n) ? Math.round(n * 100) / 100 : null;
  }

  function parseQty(v) {
    const s = String(v || "").trim();
    if (!s) return null;
    let m = s.match(/^(\d+):(\d{1,2})$/);
    if (m) return Number(m[1]) + Number(m[2]) / 60;
    m = s.match(/^\s*(?:(\d+(?:\.\d+)?)\s*h(?:ours?|rs?)?)?\s*(?:(\d+(?:\.\d+)?)\s*m(?:ins?|inutes?)?)?\s*$/i);
    if (m && (m[1] || m[2])) return Number(m[1] || 0) + Number(m[2] || 0) / 60;
    const n = Number(s.replace(/,/g, ""));
    return isFinite(n) ? n : NaN;
  }

  function fmt(n) {
    if (n === null) return "";
    const sign = n < 0 ? "-" : "";
    return sign + currency + Math.abs(n).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function recalc() {
    let subtotal = 0;
    tbody.querySelectorAll("tr").forEach((tr) => {
      const qEl = tr.querySelector("input.qty");
      const pEl = tr.querySelector("input.price");
      const out = tr.querySelector(".line-total");
      const q = qEl ? parseQty(qEl.value) : null;
      const p = pEl ? parseMoney(pEl.value) : null;
      if (qEl) qEl.classList.toggle("invalid", Number.isNaN(q));
      if (pEl) pEl.classList.toggle("invalid", pEl.value.trim() !== "" && p === null);
      let total = null;
      if (p !== null && !Number.isNaN(q)) {
        total = Math.round((q === null ? 1 : q) * p * 100) / 100;
        subtotal += total;
      }
      if (out) out.textContent = fmt(total);
    });
    const extra = parseMoney(document.getElementById("extra").value);
    document.getElementById("subtotal").textContent = fmt(subtotal);
    document.getElementById("total").textContent = fmt(subtotal + (extra || 0));
  }

  function addRow() {
    tbody.appendChild(template.content.firstElementChild.cloneNode(true));
  }

  document.getElementById("add-row").addEventListener("click", () => {
    addRow();
    tbody.lastElementChild.querySelector("input").focus();
  });

  tbody.addEventListener("click", (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    const tr = btn.closest("tr");
    if (btn.hasAttribute("data-remove")) {
      tr.remove();
      if (!tbody.children.length) addRow();
    } else if (btn.dataset.move === "-1" && tr.previousElementSibling) {
      tbody.insertBefore(tr, tr.previousElementSibling);
    } else if (btn.dataset.move === "1" && tr.nextElementSibling) {
      tbody.insertBefore(tr.nextElementSibling, tr);
    }
    recalc();
  });

  // Typing in the last row adds a fresh empty row underneath.
  tbody.addEventListener("input", (e) => {
    const tr = e.target.closest("tr");
    if (tr === tbody.lastElementChild && e.target.value) addRow();
  });

  form.addEventListener("input", recalc);

  // Enter in an item field should not submit the whole form.
  form.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.tagName === "INPUT") e.preventDefault();
  });

  function fmtDate(iso) {
    const [Y, M, D] = iso.split("-");
    return dateFormat.replace("%d", D).replace("%m", M).replace("%y", Y.slice(2)).replace("%Y", Y)
      .replace("%-d", String(+D)).replace("%-m", String(+M));
  }

  document.querySelectorAll("[data-fill-dates]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const start = form.elements.hire_start.value;
      const end = form.elements.hire_end.value;
      if (!start) { alert("Set the hire start date first."); return; }
      const text = end && end !== start ? `${fmtDate(start)} – ${fmtDate(end)}` : fmtDate(start);
      const inputs = [...tbody.querySelectorAll("input.dates")];
      const targets = btn.dataset.fillDates === "first" ? inputs.slice(0, 1) : inputs.filter((i) => {
        const row = i.closest("tr");
        return [...row.querySelectorAll("input")].some((x) => x !== i && x.value.trim());
      });
      targets.forEach((i) => (i.value = text));
    })
  );

  document.querySelectorAll("[data-copy-address]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const [from, to] = btn.dataset.copyAddress.split(":");
      form.elements[to].value = form.elements[from].value;
    })
  );

  recalc();
})();
