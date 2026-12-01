/* AM Jewels storefront – cart, drawer, quick view, UI polish. No dependencies. */
(function () {
  'use strict';
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const BOOT = (() => { try { return JSON.parse($('#boot').textContent); } catch (e) { return {}; } })();
  const MAX_QTY = BOOT.maxQty || 10;
  const KEY = 'amj_cart_v1';
  const money = n => 'Rs. ' + Number(n || 0).toLocaleString('en-PK');
  const csrf = () => ($('meta[name="csrf-token"]') || {}).content || '';
  const PLACEHOLDER = 'data:image/svg+xml;utf8,' + encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 400"><rect width="400" height="400" fill="#2C1E16"/><circle cx="200" cy="200" r="70" fill="none" stroke="#D4AF37" stroke-width="10"/><path d="M200 108l10 24 24 10-24 10-10 24-10-24-24-10 24-10z" fill="#F3E5AB"/></svg>');

  /* ---------- helpers ---------- */
  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const k in (attrs || {})) {
      if (k === 'class') n.className = attrs[k];
      else if (k === 'text') n.textContent = attrs[k];
      else if (k.startsWith('data-') || k === 'href' || k === 'src' || k === 'alt' || k === 'type' || k === 'aria-label' || k === 'loading' || k === 'width' || k === 'height') n.setAttribute(k, attrs[k]);
    }
    kids.forEach(c => c && n.append(c));
    return n;
  }
  function icon(name) {
    const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    s.setAttribute('class', 'ic'); s.setAttribute('aria-hidden', 'true');
    const u = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    u.setAttribute('href', '#i-' + name); s.appendChild(u); return s;
  }
  function toast(msg, isErr) {
    const box = $('#toasts'); if (!box) return;
    const t = el('div', { class: 'toast' + (isErr ? ' err' : ''), text: msg });
    box.appendChild(t);
    setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 350); }, 3200);
  }
  async function api(path, body) {
    const res = await fetch(path, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf() },
      body: JSON.stringify(body || {}),
    });
    let data = {}; try { data = await res.json(); } catch (e) { /* non-JSON */ }
    return { ok: res.ok, status: res.status, data };
  }

  /* ---------- cart state ---------- */
  let cart = [];
  try { cart = JSON.parse(localStorage.getItem(KEY)) || []; } catch (e) { cart = []; }
  cart = cart.filter(i => i && Number.isInteger(i.id) && Number.isInteger(i.qty) && i.qty > 0);
  let promo = '';
  try { promo = sessionStorage.getItem('amj_promo') || ''; } catch (e) { /* private mode */ }
  let lastQuote = null;
  const listeners = [];

  function save() { try { localStorage.setItem(KEY, JSON.stringify(cart)); } catch (e) { /* ignore */ } }
  function count() { return cart.reduce((s, i) => s + i.qty, 0); }
  function renderBadge(bump) {
    const b = $('#cart-badge'); if (!b) return;
    const n = count(); b.textContent = n; b.hidden = n === 0;
    if (bump) { b.classList.remove('bump'); void b.offsetWidth; b.classList.add('bump'); }
  }
  let qTimer = 0, qSeq = 0;
  function refreshQuote(delay) {
    clearTimeout(qTimer);
    qTimer = setTimeout(async () => {
      const seq = ++qSeq;
      if (!cart.length) { lastQuote = emptyQuote(); notify(); return; }
      const r = await api('/api/quote', { items: cart, promo });
      if (seq !== qSeq) return;               // a newer request superseded this one
      if (!r.ok) { return; }
      lastQuote = r.data;
      // reconcile local cart with what the server says is actually buyable
      const server = new Map(r.data.lines.map(l => [l.id, l.qty]));
      const synced = cart.filter(i => server.has(i.id)).map(i => ({ id: i.id, qty: server.get(i.id) }));
      if (JSON.stringify(synced) !== JSON.stringify(cart)) { cart = synced; save(); renderBadge(); }
      (r.data.issues || []).forEach(i => toast(i.message, true));
      notify();
    }, delay === undefined ? 120 : delay);
  }
  function emptyQuote() { return { lines: [], count: 0, subtotal: 0, discount: 0, shipping: 0, total: 0, promo: null, promo_error: null, issues: [], free_shipping_remaining: BOOT.freeShip || 0, free_shipping_threshold: BOOT.freeShip || 0 }; }
  function notify() { renderDrawer(); listeners.forEach(f => f(lastQuote)); }
  function change() { save(); renderBadge(true); refreshQuote(); }

  function add(id, qty) {
    qty = Math.max(1, Math.min(MAX_QTY, parseInt(qty, 10) || 1));
    const ex = cart.find(i => i.id === id);
    if (ex) ex.qty = Math.min(MAX_QTY, ex.qty + qty); else cart.push({ id, qty });
    change();
  }
  function setQty(id, qty) {
    const ex = cart.find(i => i.id === id); if (!ex) return;
    ex.qty = Math.max(0, Math.min(MAX_QTY, qty));
    if (ex.qty === 0) cart = cart.filter(i => i.id !== id);
    change();
  }
  function remove(id) { cart = cart.filter(i => i.id !== id); change(); }
  function clear() { cart = []; promo = ''; try { sessionStorage.removeItem('amj_promo'); } catch (e) { /* */ } save(); renderBadge(); lastQuote = emptyQuote(); notify(); }
  function setPromo(code) { promo = (code || '').trim().toUpperCase(); try { sessionStorage.setItem('amj_promo', promo); } catch (e) { /* */ } }

  /* ---------- drawer ---------- */
  const drawer = $('#drawer'), overlay = $('#overlay');
  let lastFocus = null;
  function openCart() {
    lastFocus = document.activeElement;
    overlay.hidden = false; requestAnimationFrame(() => overlay.classList.add('show'));
    drawer.classList.add('open'); drawer.setAttribute('aria-hidden', 'false');
    document.body.classList.add('no-scroll'); drawer.focus();
    refreshQuote(0);
  }
  function closeCart() {
    overlay.classList.remove('show'); drawer.classList.remove('open'); drawer.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('no-scroll');
    setTimeout(() => { if (!drawer.classList.contains('open')) overlay.hidden = true; }, 300);
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }
  function renderDrawer() {
    if (!drawer) return;
    const q = lastQuote || emptyQuote();
    const body = $('#drawer-items'); body.textContent = '';
    $('#drawer-count').textContent = q.count ? '(' + q.count + ')' : '';
    if (!q.lines.length) {
      body.append(el('div', { class: 'drawer-empty' }, el('p', { text: 'Your bag is empty.' }),
        el('a', { class: 'btn btn-dark', href: '/shop', text: 'Start shopping' })));
      $('#drawer-foot').hidden = true;
    } else {
      q.lines.forEach(l => {
        const img = el('img', { src: l.image, alt: '', width: '72', height: '72', loading: 'lazy' });
        const minus = el('button', { type: 'button', 'aria-label': 'Decrease quantity', 'data-dec': l.id }, icon('minus'));
        const plus = el('button', { type: 'button', 'aria-label': 'Increase quantity', 'data-inc': l.id }, icon('plus'));
        const rm = el('button', { type: 'button', class: 'rm', 'aria-label': 'Remove ' + l.name, 'data-rm': l.id }, icon('trash'));
        body.append(el('div', { class: 'line' }, img,
          el('div', { class: 'line-info' },
            el('a', { href: '/product/' + encodeURIComponent(l.slug), text: l.name }),
            el('small', { text: money(l.unit_price) }),
            el('div', { class: 'line-ctl' },
              el('div', { class: 'mini-qty' }, minus, el('span', { text: String(l.qty) }), plus),
              el('b', { text: money(l.line_total) }), rm))));
      });
      $('#drawer-foot').hidden = false;
      $('#drawer-subtotal').textContent = money(q.subtotal);
    }
    const th = q.free_shipping_threshold || BOOT.freeShip || 0;
    const have = Math.max(0, th - q.free_shipping_remaining);
    $('#ship-bar').style.width = (q.lines.length ? Math.min(100, have / th * 100) : 0) + '%';
    const msg = $('#ship-msg'); msg.textContent = '';
    if (!q.lines.length || q.free_shipping_remaining > 0) {
      msg.append('Add ', el('b', { text: money(q.lines.length ? q.free_shipping_remaining : th) }), ' more for FREE delivery in Pakistan');
    } else msg.append('You unlocked ', el('b', { text: 'FREE delivery' }), '!');
  }

  /* ---------- quick view ---------- */
  const qv = $('#quickview'), qvCard = $('#quickview-card');
  async function openQuick(id) {
    let p;
    try { const r = await fetch('/api/products/' + id); if (!r.ok) throw 0; p = await r.json(); } catch (e) { toast('Could not load this product.', true); return; }
    qvCard.textContent = '';
    const x = el('button', { type: 'button', class: 'icon-btn modal-x', 'aria-label': 'Close', 'data-close-qv': '1' }, icon('x'));
    const info = el('div', { class: 'modal-info' },
      el('span', { class: 'eyebrow', text: p.category }),
      el('h2', { text: p.name }),
      el('div', { class: 'price big' }, el('b', { text: money(p.price) }), p.old_price ? el('s', { text: money(p.old_price) }) : null),
      el('p', { class: 'muted', text: p.description || '' }),
      el('p', { class: 'material' }, icon('sparkle'), document.createTextNode(' ' + (p.material || ''))),
      el('button', { type: 'button', class: 'btn btn-gold block', 'data-add': String(p.id), 'data-close-qv': '1', text: p.stock > 0 ? 'Add to bag' : 'Sold out' }),
      el('p', { class: 'center mt' }, el('a', { class: 'link', href: '/product/' + encodeURIComponent(p.slug), text: 'View full details' })));
    if (p.stock <= 0) info.querySelector('[data-add]').disabled = true;
    qvCard.append(x, el('img', { src: p.image, alt: p.name }), info);
    qv.hidden = false; document.body.classList.add('no-scroll'); x.focus();
  }
  function closeQuick() { qv.hidden = true; document.body.classList.remove('no-scroll'); }

  /* ---------- delegated events ---------- */
  document.addEventListener('click', e => {
    const t = e.target;
    const addBtn = t.closest('[data-add]');
    if (addBtn && !addBtn.disabled) {
      const src = addBtn.dataset.qtyFrom ? $(addBtn.dataset.qtyFrom) : null;
      add(parseInt(addBtn.dataset.add, 10), src ? src.value : 1);
      if (addBtn.dataset.then === 'checkout') { location.href = '/checkout'; return; }
      if (!addBtn.closest('#quickview')) { toast('Added to your bag'); openCart(); }
      else toast('Added to your bag');
    }
    if (t.closest('[data-open-cart]')) openCart();
    if (t.closest('[data-close-cart]') || t === overlay) closeCart();
    const q = t.closest('[data-quick]'); if (q) openQuick(parseInt(q.dataset.quick, 10));
    if (t.closest('[data-close-qv]') || t === qv) closeQuick();
    const inc = t.closest('[data-inc]'), dec = t.closest('[data-dec]'), rm = t.closest('[data-rm]');
    if (inc) { const id = +inc.dataset.inc, i = cart.find(c => c.id === id); if (i) setQty(id, i.qty + 1); }
    if (dec) { const id = +dec.dataset.dec, i = cart.find(c => c.id === id); if (i) setQty(id, i.qty - 1); }
    if (rm) remove(+rm.dataset.rm);
    const cp = t.closest('[data-copy]');
    if (cp) { const txt = cp.dataset.copy; (navigator.clipboard ? navigator.clipboard.writeText(txt) : Promise.reject()).then(() => toast('Code ' + txt + ' copied'), () => toast('Use code ' + txt + ' at checkout')); }
    // qty stepper on product page
    const box = t.closest('[data-qty-box]');
    if (box) {
      const inp = $('input', box), max = parseInt(inp.max, 10) || MAX_QTY;
      if (t.closest('[data-qty-inc]')) inp.value = Math.min(max, (+inp.value || 1) + 1);
      if (t.closest('[data-qty-dec]')) inp.value = Math.max(1, (+inp.value || 1) - 1);
    }
    if (t.closest('#menu-btn')) {
      const nav = $('#main-nav'), open = nav.classList.toggle('open');
      $('#menu-btn').setAttribute('aria-expanded', open);
    }
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') { if (!qv.hidden) closeQuick(); else if (drawer.classList.contains('open')) closeCart(); }
  });
  document.addEventListener('change', e => { if (e.target.matches('[data-autosubmit]')) e.target.form.submit(); });
  // image fallback (inline onerror is blocked by our CSP)
  document.addEventListener('error', e => {
    const i = e.target;
    if (i && i.tagName === 'IMG' && i.src !== PLACEHOLDER) i.src = PLACEHOLDER;
  }, true);
  $$('img').forEach(i => { if (i.complete && i.naturalWidth === 0 && i.src) i.src = PLACEHOLDER; });

  /* ---------- polish: header, reveal, tilt ---------- */
  const header = $('#site-header');
  const onScroll = () => header && header.classList.toggle('scrolled', window.scrollY > 8);
  window.addEventListener('scroll', onScroll, { passive: true }); onScroll();

  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  if ('IntersectionObserver' in window && !reduce) {
    const io = new IntersectionObserver(es => es.forEach(en => {
      if (en.isIntersecting) { en.target.classList.add('in'); io.unobserve(en.target); }
    }), { rootMargin: '0px 0px -8% 0px', threshold: 0.05 });
    $$('.reveal').forEach(n => {
      if (n.getBoundingClientRect().top > innerHeight * 0.92) { n.classList.add('pre'); io.observe(n); }
    });
  }
  if (!reduce && matchMedia('(hover: hover) and (pointer: fine)').matches) {
    document.addEventListener('pointermove', e => {
      const n = e.target.closest && e.target.closest('[data-tilt]'); if (!n) return;
      const r = n.getBoundingClientRect(), px = (e.clientX - r.left) / r.width, py = (e.clientY - r.top) / r.height;
      const max = parseFloat(n.dataset.tiltMax) || 7;
      n.style.setProperty('--ry', ((px - .5) * 2 * max).toFixed(2) + 'deg');
      n.style.setProperty('--rx', ((.5 - py) * 2 * max).toFixed(2) + 'deg');
      n.style.setProperty('--gx', (px * 100).toFixed(1) + '%'); n.style.setProperty('--gy', (py * 100).toFixed(1) + '%');
    });
    document.addEventListener('pointerout', e => {
      const n = e.target.closest && e.target.closest('[data-tilt]');
      if (n && !n.contains(e.relatedTarget)) { n.style.setProperty('--rx', '0deg'); n.style.setProperty('--ry', '0deg'); }
    });
  }

  /* ---------- 2027 layer: progress bar, glow, magnetic, rail ---------- */
  const prog = $('#progress');
  const upd = () => { if (prog) { const h = document.documentElement.scrollHeight - innerHeight; prog.style.transform = 'scaleX(' + (h > 0 ? Math.min(1, scrollY / h) : 0) + ')'; } };
  window.addEventListener('scroll', upd, { passive: true }); upd();
  if (!reduce && matchMedia('(hover: hover) and (pointer: fine)').matches) {
    document.addEventListener('pointermove', e => {
      const z = e.target.closest && e.target.closest('.glow-zone');
      if (z) { const r = z.getBoundingClientRect(); z.style.setProperty('--mx', (e.clientX - r.left) + 'px'); z.style.setProperty('--my', (e.clientY - r.top) + 'px'); }
      $$('.magnetic').forEach(m => {
        const r = m.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2, dx = e.clientX - cx, dy = e.clientY - cy;
        const near = Math.hypot(dx, dy) < Math.max(r.width, 110);
        m.style.transform = near ? 'translate(' + (dx * 0.22).toFixed(1) + 'px,' + (dy * 0.3).toFixed(1) + 'px)' : '';
      });
    }, { passive: true });
  }
  document.addEventListener('click', e => {
    const rb = e.target.closest('[data-rail]'); if (!rb) return;
    const rail = $('#rail'); if (rail) rail.scrollBy({ left: (+rb.dataset.rail) * Math.min(rail.clientWidth * 0.8, 640), behavior: 'smooth' });
  });

  /* ---------- public API for checkout.js ---------- */
  window.AMJ = {
    getCart: () => cart.slice(), getPromo: () => promo, setPromo, clear, money, toast, api, refresh: refreshQuote,
    onQuote: f => { listeners.push(f); if (lastQuote) f(lastQuote); }, setQty, remove,
  };
  if ($('[data-clear-cart]')) clear();
  renderBadge(); refreshQuote(0);
})();
