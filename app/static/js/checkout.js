/* Checkout page: renders server-calculated totals and submits the order. */
(function () {
  'use strict';
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const form = $('#checkout-form'), empty = $('#checkout-empty');
  if (!form || !window.AMJ) return;
  const A = window.AMJ;
  let q = null, submitting = false, promoTouched = false;

  const promoInput = $('#co-promo'), promoMsg = $('#co-promo-msg');
  promoInput.value = A.getPromo();

  function render(quote) {
    q = quote;
    const has = quote.lines.length > 0;
    form.hidden = !has; empty.hidden = has;
    const list = $('#co-items'); list.textContent = '';
    quote.lines.forEach(l => {
      const row = document.createElement('div'); row.className = 'co-line';
      const img = document.createElement('img'); img.src = l.image; img.alt = ''; img.width = 56; img.height = 56;
      const d = document.createElement('div');
      const n = document.createElement('b'); n.textContent = l.name;
      const s = document.createElement('small'); s.textContent = 'Qty ' + l.qty + ' × ' + A.money(l.unit_price);
      d.append(n, s);
      const p = document.createElement('b'); p.textContent = A.money(l.line_total);
      row.append(img, d, p); list.append(row);
    });
    $('#t-sub').textContent = A.money(quote.subtotal);
    $('#t-disc-row').hidden = !quote.discount;
    $('#t-disc').textContent = '− ' + A.money(quote.discount);
    $('#t-code').textContent = quote.promo ? '(' + quote.promo + ')' : '';
    $('#t-ship').textContent = quote.shipping === 0 ? 'Free' : A.money(quote.shipping);
    $('#t-total').textContent = A.money(quote.total);
    if (quote.promo) { promoMsg.textContent = quote.promo + ' applied.'; promoMsg.className = 'promo-msg ok'; }
    else if (quote.promo_error && (promoTouched || A.getPromo())) { promoMsg.textContent = quote.promo_error; promoMsg.className = 'promo-msg bad'; }
    else { promoMsg.textContent = ''; promoMsg.className = 'promo-msg'; }
  }
  A.onQuote(render);

  function applyPromo() {
    promoTouched = true;
    A.setPromo(promoInput.value);
    A.refresh(0);
  }
  $('#co-promo-btn').addEventListener('click', applyPromo);
  promoInput.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); applyPromo(); } });

  $$('input[name="payment"]').forEach(r => r.addEventListener('change', () => {
    $$('.pay').forEach(p => p.classList.toggle('on', p.contains(r) && r.checked));
  }));

  function clearErrors() {
    $$('.field', form).forEach(f => { f.classList.remove('bad'); const e = $('.err', f); if (e) e.textContent = ''; });
    const fe = $('#form-error'); fe.hidden = true; fe.textContent = '';
  }
  function showFieldErrors(fields) {
    let first = null;
    Object.keys(fields || {}).forEach(k => {
      const input = form.elements[k];
      if (input && input.closest) {
        const f = input.closest('.field');
        if (f) { f.classList.add('bad'); const e = $('.err', f); if (e) e.textContent = fields[k]; if (!first) first = input; }
      } else if (k === 'payment') { const e = $('[data-err-for="payment"]'); if (e) e.textContent = fields[k]; }
      else if (k === 'promo') { promoMsg.textContent = fields[k]; promoMsg.className = 'promo-msg bad'; }
    });
    if (first) first.focus();
  }

  form.addEventListener('submit', async e => {
    e.preventDefault();
    if (submitting) return;
    clearErrors();
    const data = {};
    ['name', 'phone', 'email', 'address', 'city', 'postal', 'notes'].forEach(k => data[k] = form.elements[k].value);
    data.payment = (form.querySelector('input[name="payment"]:checked') || {}).value;
    data.items = A.getCart(); data.promo = A.getPromo();

    submitting = true;
    const btn = $('#place-btn'), label = btn.innerHTML;
    btn.disabled = true; btn.textContent = 'Placing your order…';
    try {
      const r = await A.api('/api/orders', data);
      if (r.ok && r.data.redirect) { window.location.href = r.data.redirect; return; }
      const fe = $('#form-error');
      fe.textContent = r.data.error || 'Could not place your order. Please try again.'; fe.hidden = false;
      if (r.data.fields) showFieldErrors(r.data.fields);
      if (r.status === 409) A.refresh(0);
      if (!r.data.fields) fe.scrollIntoView({ behavior: 'smooth', block: 'center' });
    } catch (err) {
      const fe = $('#form-error');
      fe.textContent = 'Network problem. Please check your connection and try again.'; fe.hidden = false;
    } finally {
      submitting = false; btn.disabled = false; btn.innerHTML = label;
    }
  });
})();
