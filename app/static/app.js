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

  // "Add a new term" is only a menu action - never send it as the value.
  form.addEventListener("submit", () => {
    form.querySelectorAll("select[data-terms]").forEach((s) => { if (s.value === "__new__") s.value = ""; });
  });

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

  // ---- payment terms: pick one from settings, or add a new one ----
  document.querySelectorAll("select[data-terms]").forEach((sel) => {
    let last = sel.value;
    sel.addEventListener("change", () => {
      if (sel.value !== "__new__") { last = sel.value; return; }
      const term = (prompt("New payment term (it's saved for future invoices too):") || "").trim();
      if (!term) { sel.value = last; return; }
      let opt = [...sel.options].find((o) => o.value.toLowerCase() === term.toLowerCase());
      if (!opt) {
        opt = new Option(term, term);
        sel.insertBefore(opt, sel.querySelector('option[value=""]'));
      }
      sel.value = last = opt.value;
    });
  });

  // ---- payment ref follows the customer's surname until it's typed over ----
  const refInput = form.querySelector("[data-payment-ref]");
  if (refInput) {
    const NOT_SURNAMES = new Set(["ltd", "limited", "plc", "llp", "llc", "inc", "co", "company",
      "and", "&", "mr", "mrs", "ms", "miss", "dr", "jr", "sr"]);
    const nameSource = () => {
      const el = form.elements;
      if (el.person && el.person.value.trim()) return el.person.value;
      if (el.company) return el.company.value;
      return el.to ? el.to.value.trim().split(/\r?\n/)[0] : "";
    };
    const surname = () => {
      const words = String(nameSource() || "").split(/[\s,.]+/).filter(Boolean);
      while (words.length && NOT_SURNAMES.has(words[words.length - 1].toLowerCase())) words.pop();
      return words.length ? words[words.length - 1] : "";
    };
    let auto = !refInput.value.trim() || refInput.value.trim() === surname();
    refInput.addEventListener("input", () => { auto = !refInput.value.trim(); });
    const update = () => { if (auto) refInput.value = surname(); };
    ["to", "person", "company"].forEach((n) => {
      const el = form.elements[n];
      if (el) el.addEventListener("input", update);
    });
    update();
  }

  // ---- suggestions from items used on earlier invoices ----
  const sugEl = document.getElementById("item-suggestions");
  const sug = sugEl ? JSON.parse(sugEl.textContent) : { main: "item", items: [] };
  const box = document.createElement("div");
  box.className = "suggest";
  box.setAttribute("role", "listbox");
  box.hidden = true;
  document.body.appendChild(box);
  let target = null, matches = [], active = -1;

  function closeBox() { box.hidden = true; target = null; matches = []; active = -1; }

  function openBox(input) {
    const q = input.value.trim().toLowerCase();
    if (!q || !sug.items.length) return closeBox();
    const starts = [], contains = [];
    sug.items.forEach((it) => {
      const name = String(it[sug.main] || "");
      const n = name.toLowerCase();
      if (n === q) return;                     // already typed in full
      if (n.startsWith(q)) starts.push(it);
      else if (n.includes(q)) contains.push(it);
    });
    matches = starts.concat(contains).slice(0, 50);
    if (!matches.length) return closeBox();
    target = input; active = -1;
    box.innerHTML = "";
    matches.forEach((it, i) => {
      const opt = document.createElement("div");
      opt.className = "suggest-opt";
      opt.setAttribute("role", "option");
      const name = document.createElement("span");
      name.textContent = it[sug.main];
      opt.appendChild(name);
      const extra = [];
      if (it.type && sug.main !== "type") extra.push(it.type);
      const p = parseMoney(it.price);
      if (p !== null) extra.push(fmt(p));
      if (extra.length) {
        const s = document.createElement("span");
        s.className = "suggest-price";
        s.textContent = extra.join(" · ");
        opt.appendChild(s);
      }
      // mousedown so it fires before the input loses focus
      opt.addEventListener("mousedown", (e) => { e.preventDefault(); pick(i); });
      box.appendChild(opt);
    });
    const r = input.getBoundingClientRect();
    box.style.left = r.left + "px";
    box.style.top = r.bottom + 2 + "px";
    box.style.width = Math.max(r.width, 280) + "px";
    box.hidden = false;
    box.scrollTop = 0;
  }

  function highlight(i) {
    active = i;
    [...box.children].forEach((c, j) => c.classList.toggle("active", j === i));
    if (box.children[i]) box.children[i].scrollIntoView({ block: "nearest" });
  }

  function pick(i) {
    const it = matches[i];
    if (!it || !target) return;
    const tr = target.closest("tr");
    Object.keys(it).forEach((k) => {
      const inp = tr.querySelector(`[name="col_${k}"]`);
      if (inp && (k === sug.main || it[k] !== "")) inp.value = it[k];
    });
    const qty = tr.querySelector("input.qty");
    closeBox();
    if (tr === tbody.lastElementChild) addRow();
    recalc();
    if (qty && !qty.value) qty.focus();
  }

  const isMain = (el) => el.matches && el.matches(`input[name="col_${sug.main}"]`);
  tbody.addEventListener("input", (e) => { if (isMain(e.target)) openBox(e.target); });
  tbody.addEventListener("focusin", (e) => { if (isMain(e.target) && e.target.value) openBox(e.target); });
  tbody.addEventListener("focusout", (e) => { if (e.target === target) closeBox(); });
  tbody.addEventListener("keydown", (e) => {
    if (box.hidden || e.target !== target) return;
    if (e.key === "ArrowDown") { e.preventDefault(); highlight(Math.min(active + 1, matches.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); highlight(Math.max(active - 1, 0)); }
    else if (e.key === "Enter" && active >= 0) { e.preventDefault(); pick(active); }
    else if (e.key === "Escape") closeBox();
  });
  window.addEventListener("scroll", () => { if (target) openBox(target); }, true);
  window.addEventListener("resize", closeBox);

  recalc();
})();
