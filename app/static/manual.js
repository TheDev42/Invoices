/* Add / edit an existing invoice: live total, and fill the form from a dropped-in PDF. */
(function () {
  var form = document.getElementById('manual-form');
  if (!form) return;
  var table = document.getElementById('manual-totals');
  var cur = table.dataset.currency;
  var status = document.getElementById('extract-status');
  var fileInput = document.getElementById('m-pdf');
  var drop = document.getElementById('drop');

  var boxes = {
    number: 'm-number', ref: 'm-ref', inv_date: 'm-date', due_date: 'm-due',
    client: 'm-client', description: 'm-desc', subtotal: 'm-sub', extra: 'm-extra'
  };
  var names = { number: 'invoice number', inv_date: 'invoice date', client: 'client', subtotal: 'subtotal' };

  function num(v) { v = String(v || '').replace(/[£$€,\s]/g, ''); var n = parseFloat(v); return isNaN(n) ? 0 : n; }
  function fmt(n) { return (n < 0 ? '-' : '') + cur + Math.abs(n).toLocaleString('en-GB', {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
  function updateTotal() {
    var total = Math.round((num(document.getElementById('m-sub').value) + num(document.getElementById('m-extra').value)) * 100) / 100;
    document.getElementById('m-total').textContent = fmt(total);
  }
  table.addEventListener('input', updateTotal);
  updateTotal();

  function holder(id) {
    var el = document.getElementById(id);
    return el.closest('.field') || el.closest('tr');
  }
  // clear the highlight once a box has been filled in
  form.addEventListener('input', function (e) {
    var h = e.target.id && (e.target.closest('.field') || e.target.closest('tr'));
    if (h && e.target.value.trim()) h.classList.remove('needs');
  });

  function el(tag, cls, text) { var x = document.createElement(tag); if (cls) x.className = cls; if (text) x.textContent = text; return x; }

  function show(parts) {
    status.innerHTML = '';
    parts.forEach(function (p) { status.appendChild(p); });
    status.hidden = false;
  }

  function readPdf(file) {
    if (!file) return;
    show([el('div', 'notice', 'Reading ' + file.name + '…')]);
    var fd = new FormData();
    fd.append('csrf', form.querySelector('[name=csrf]').value);
    fd.append('pdf', file);
    var invId = form.querySelector('[name=inv_id]');
    if (invId) fd.append('inv_id', invId.value);
    fetch(form.dataset.extractUrl, { method: 'POST', body: fd, credentials: 'same-origin' })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
      .then(function (res) {
        if (!res.ok) { show([el('div', 'notice warn', res.body.error || 'Could not read that file.')]); return; }
        fill(res.body);
      })
      .catch(function () { show([el('div', 'notice warn', 'Could not read that PDF – fill the boxes in yourself.')]); });
  }

  function fill(r) {
    var filled = 0;
    Object.keys(boxes).forEach(function (key) {
      if (r.fields[key] === undefined || r.fields[key] === null || r.fields[key] === '') return;
      var input = document.getElementById(boxes[key]);
      input.value = r.fields[key];
      holder(boxes[key]).classList.remove('needs');
      holder(boxes[key]).classList.add('filled');
      filled++;
    });
    updateTotal();
    var pdfTotal = document.getElementById('pdf-total');
    if (r.fields.total_on_pdf) {
      pdfTotal.textContent = 'Total printed on the PDF: ' + fmt(num(r.fields.total_on_pdf));
      pdfTotal.hidden = false;
    }

    var parts = [];
    var missing = r.missing || [];
    missing.forEach(function (key) {
      var h = holder(boxes[key]);
      h.classList.remove('filled');
      h.classList.add('needs');
    });
    if (missing.length) {
      parts.push(el('div', 'notice warn', 'Filled in ' + filled + ' boxes from the PDF. Couldn’t find the ' +
        missing.map(function (k) { return names[k] || k; }).join(', ') + ' – please fill in the highlighted boxes.'));
      document.getElementById(boxes[missing[0]]).focus();
    } else {
      parts.push(el('div', 'notice ok', 'Filled in ' + filled + ' boxes from the PDF. Check them over, then save.'));
    }
    (r.warnings || []).forEach(function (w) { parts.push(el('div', 'notice warn', w)); });
    if (r.existing_url) {
      var d = el('div', 'notice warn', 'This invoice looks like it is already in the app. ');
      var a = el('a', '', 'Open it'); a.href = r.existing_url; d.appendChild(a);
      parts.push(d);
    }
    if (r.kind_guess_url) {
      var k = el('div', 'notice warn', 'This looks like a ' + r.kind_guess_label + ' invoice. ');
      var l = el('a', '', 'Add it there instead'); l.href = r.kind_guess_url; k.appendChild(l);
      parts.push(k);
    }
    show(parts);
  }

  fileInput.addEventListener('change', function () { readPdf(fileInput.files[0]); });

  // drag a PDF anywhere onto the PDF card
  ['dragenter', 'dragover'].forEach(function (ev) {
    drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add('over'); });
  });
  ['dragleave', 'drop'].forEach(function (ev) {
    drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove('over'); });
  });
  drop.addEventListener('drop', function (e) {
    var f = e.dataTransfer.files[0];
    if (!f) return;
    var dt = new DataTransfer();
    dt.items.add(f);
    fileInput.files = dt.files;
    readPdf(f);
  });
})();
