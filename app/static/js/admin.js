document.addEventListener('change', e => {
  if (e.target.matches('[data-autosubmit]')) e.target.form.submit();
});

document.addEventListener('click', e => {
  const c = e.target.closest('[data-confirm]');
  if (c && !confirm(c.dataset.confirm)) e.preventDefault();
  if (e.target.closest('[data-print]')) window.print();

  const toggle = e.target.closest('#admin-nav-btn');
  if (toggle) {
    const nav = document.getElementById('admin-nav');
    if (nav) {
      const open = nav.classList.toggle('open');
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    }
  } else if (e.target.closest('#admin-nav a')) {
    const nav = document.getElementById('admin-nav');
    const btn = document.getElementById('admin-nav-btn');
    if (nav && nav.classList.contains('open')) {
      nav.classList.remove('open');
      if (btn) btn.setAttribute('aria-expanded', 'false');
    }
  }
});

document.addEventListener('keydown', e => {
  if (e.key === 'Escape') {
    const nav = document.getElementById('admin-nav');
    const btn = document.getElementById('admin-nav-btn');
    if (nav && nav.classList.contains('open')) {
      nav.classList.remove('open');
      if (btn) btn.setAttribute('aria-expanded', 'false');
    }
  }
});
