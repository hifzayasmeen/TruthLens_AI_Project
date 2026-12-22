/* TruthLens AI: mobile menu and live status, shared by every page */
(function () {
  var NAMES = { image: 'Images', video: 'Video', audio: 'Audio', text: 'Writing', code: 'Code' };

  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; });
  }
  function icon(name) {
    return '<svg class="i" aria-hidden="true"><use href="/assets/icons.svg#' + name + '"/></svg>';
  }

  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) { if (k === 'text') n.textContent = attrs[k]; else n.setAttribute(k, attrs[k]); });
    (kids || []).forEach(function (c) { n.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
    return n;
  }
  function svgIcon(name) {
    var s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    var u = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    s.setAttribute('class', 'i'); s.setAttribute('aria-hidden', 'true');
    u.setAttribute('href', '/assets/icons.svg#' + name); s.appendChild(u);
    return s;
  }
  function picture(user) {
    var p = el('span', { 'class': 'pic', 'aria-hidden': 'true' });
    var initials = (user.name || user.email || '?').split(/\s+/).map(function (w) { return w[0]; }).join('').slice(0, 2).toUpperCase();
    if (user.avatar) {
      var img = el('img', { src: user.avatar, alt: '', referrerpolicy: 'no-referrer' });
      img.onerror = function () { p.textContent = initials; };
      p.appendChild(img);
    } else p.textContent = initials;
    return p;
  }

  /* Header account area: "Log in" for visitors, a picture and menu for logged in users. */
  function renderAccount(box, user) {
    box.textContent = '';
    var page = location.pathname;
    if (!user) {
      if (page === '/login' || page === '/signup') { box.hidden = true; return; }
      var here = page + location.search;
      box.appendChild(el('a', { 'class': 'login-link', href: '/login?next=' + encodeURIComponent(here) }, [svgIcon('user'), 'Log in']));
      box.hidden = false;
      return;
    }
    var first = (user.name || '').split(/\s+/)[0] || 'Account';
    var btn = el('button', { 'class': 'acct-btn', type: 'button', 'aria-haspopup': 'true', 'aria-expanded': 'false', 'aria-label': 'Account menu for ' + (user.name || user.email) },
      [picture(user), el('span', { 'class': 'nm', text: first })]);
    var via = { google: 'Google' }[user.via] || 'Email';
    var out = el('button', { type: 'button' }, [svgIcon('logout'), 'Log out']);
    var menu = el('div', { 'class': 'acct-menu', role: 'menu', hidden: '' }, [
      el('div', { 'class': 'who' }, [el('b', { text: user.name || 'Signed in' }), el('span', { text: user.email || 'No email shared' }),
        el('span', { 'class': 'via', text: 'Signed in with ' + via })]),
      el('a', { href: '/profile', role: 'menuitem' }, [svgIcon('user'), 'Profile settings']),
      el('a', { href: '/profile#history', role: 'menuitem' }, [svgIcon('history'), 'My history']),
      el('a', { href: '/analyze', role: 'menuitem' }, [svgIcon('target'), 'Analyze a file']),
      out
    ]);
    out.setAttribute('role', 'menuitem');
    function toggle(open) { menu.hidden = !open; btn.setAttribute('aria-expanded', String(open)); }
    btn.addEventListener('click', function (e) { e.stopPropagation(); toggle(menu.hidden); });
    document.addEventListener('click', function (e) { if (!box.contains(e.target)) toggle(false); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !menu.hidden) { toggle(false); btn.focus(); } });
    out.addEventListener('click', function () {
      out.disabled = true;
      fetch('/api/auth/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
        .finally(function () { location.href = '/'; });
    });
    box.appendChild(btn); box.appendChild(menu);
    box.hidden = false;
  }

  // Pages can wait for this to know who is logged in: TruthLens.auth.then(function (me) { ... })
  window.TruthLens = window.TruthLens || {};
  window.TruthLens.auth = fetch('/api/auth/me', { credentials: 'same-origin' })
    .then(function (r) { return r.ok ? r.json() : { user: null, providers: [] }; })
    .catch(function () { return { user: null, providers: [] }; });

  document.addEventListener('DOMContentLoaded', function () {
    var acct = document.getElementById('account');
    if (acct) window.TruthLens.auth.then(function (me) { renderAccount(acct, me.user); });
    // The profile page calls this after a change so the header shows the new name at once
    window.TruthLens.showUser = function (user) { if (acct) renderAccount(acct, user); };

    var header = document.querySelector('.top');
    var mb = document.getElementById('menu-toggle');
    if (mb && header) {
      mb.addEventListener('click', function () {
        var open = header.classList.toggle('open');
        mb.setAttribute('aria-expanded', String(open));
        mb.setAttribute('aria-label', open ? 'Close menu' : 'Open menu');
      });
      header.querySelectorAll('.nav a').forEach(function (a) {
        a.addEventListener('click', function () { header.classList.remove('open'); mb.setAttribute('aria-expanded', 'false'); });
      });
      window.addEventListener('resize', function () { if (window.innerWidth > 900) header.classList.remove('open'); });
    }

    var models = document.getElementById('model-status');
    var formats = document.getElementById('format-list');
    if (!models && !formats) return;
    fetch('/api/status').then(function (r) { return r.json(); }).then(function (s) {
      if (models) models.innerHTML = s.models.map(function (m) {
        return '<tr><td><b style="font-weight:700">' + esc(m.name) + '</b></td><td class="muted">' + esc(m.use) + '</td><td><span class="state ' +
          (m.active ? 'on">Active' : 'off">Not loaded') + '</span></td><td class="muted mono" style="font-size:12px">' +
          (m.active ? 'Weights found and in use' : esc(m.how)) + '</td></tr>';
      }).join('');
      if (formats) formats.innerHTML = Object.keys(s.formats).map(function (k) {
        return '<div class="card feature"><div class="tile">' + icon(k) + '</div><h3>' + esc(NAMES[k] || k) + '</h3><p>' +
          s.formats[k].length + ' formats</p><div class="chips">' +
          s.formats[k].map(function (e) { return '<span class="chip">' + esc(e.slice(1)) + '</span>'; }).join('') + '</div></div>';
      }).join('');
    }).catch(function () {
      if (models) models.innerHTML = '<tr><td colspan="4" class="muted">Model status is unavailable. Is the server running?</td></tr>';
    });
  });
})();
