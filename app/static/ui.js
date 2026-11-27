// Shell behaviour shared with inventory-control2: theme toggle, phone menu, toasts.
(function () {
  const $ = (s) => document.querySelector(s);
  const store = {
    get(key, fallback) { try { const v = localStorage.getItem(key); return v === null ? fallback : JSON.parse(v); } catch { return fallback; } },
    set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage unavailable */ } },
  };

  // Dark is the default look; the button flips to light and remembers the choice.
  const apply = (t) => { document.documentElement.dataset.theme = t === 'light' ? 'light' : 'dark'; };
  apply(store.get('theme', 'dark'));
  $('#theme-btn')?.addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
    store.set('theme', next);
    apply(next);
  });

  // Phone layout: the sidebar collapses to a top bar and this button slides the menu in and out.
  const sidebar = $('#sidebar');
  const btn = $('#menu-btn');
  const backdrop = $('#nav-backdrop');
  if (sidebar && btn && backdrop) {
    const setOpen = (open) => {
      sidebar.classList.toggle('open', open);
      btn.setAttribute('aria-expanded', String(open));
      backdrop.hidden = !open;
    };
    btn.addEventListener('click', () => setOpen(!sidebar.classList.contains('open')));
    backdrop.addEventListener('click', () => setOpen(false));
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') setOpen(false); });
  }

  // Flash messages arrive as toasts; fade them out after a while (warnings stay longer).
  document.querySelectorAll('#toasts .toast').forEach((t) => {
    const ms = t.classList.contains('warn') ? 7000 : 3500;
    setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 300); }, ms);
    t.addEventListener('click', () => t.remove());
  });
})();
