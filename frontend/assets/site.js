/* TruthLens AI: theme toggle, mobile menu and live status, shared by every page */
(function () {
  var root = document.documentElement;
  var KEY = 'truthlens.theme';
  var NAMES = { image: 'Images', video: 'Video', audio: 'Audio', text: 'Writing', code: 'Code' };

  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; });
  }
  function icon(name) {
    return '<svg class="i" aria-hidden="true"><use href="/assets/icons.svg#' + name + '"/></svg>';
  }
  function label(t) {
    var b = document.getElementById('theme-toggle');
    if (b) b.setAttribute('aria-label', t === 'dark' ? 'Switch to light mode' : 'Switch to dark mode');
  }

  document.addEventListener('DOMContentLoaded', function () {
    label(root.getAttribute('data-theme'));
    var tb = document.getElementById('theme-toggle');
    if (tb) tb.addEventListener('click', function () {
      var t = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      root.setAttribute('data-theme', t);
      try { localStorage.setItem(KEY, t); } catch (e) {}
      label(t);
    });

    var header = document.querySelector('.top');
    var mb = document.getElementById('menu-toggle');
    if (mb && header) {
      mb.addEventListener('click', function () {
        var open = header.classList.toggle('open');
        mb.setAttribute('aria-expanded', String(open));
      });
      header.querySelectorAll('.nav a').forEach(function (a) {
        a.addEventListener('click', function () { header.classList.remove('open'); mb.setAttribute('aria-expanded', 'false'); });
      });
    }

    var models = document.getElementById('model-status');
    var formats = document.getElementById('format-list');
    if (!models && !formats) return;
    fetch('/api/status').then(function (r) { return r.json(); }).then(function (s) {
      if (models) models.innerHTML = s.models.map(function (m) {
        return '<tr><td><b style="font-weight:600">' + esc(m.name) + '</b></td><td class="muted">' + esc(m.use) + '</td><td><span class="state ' +
          (m.active ? 'on">Active' : 'off">Not loaded') + '</span></td><td class="muted mono" style="font-size:12px">' +
          (m.active ? 'Weights found and in use' : esc(m.how)) + '</td></tr>';
      }).join('');
      if (formats) formats.innerHTML = Object.keys(s.formats).map(function (k) {
        return '<div class="card"><div class="tile">' + icon(k) + '</div><h3>' + esc(NAMES[k] || k) + '</h3><p class="muted" style="margin:4px 0 0;font-size:13px">' +
          s.formats[k].length + ' formats</p><div class="chips">' +
          s.formats[k].map(function (e) { return '<span class="chip">' + esc(e.slice(1)) + '</span>'; }).join('') + '</div></div>';
      }).join('');
    }).catch(function () {
      if (models) models.innerHTML = '<tr><td colspan="4" class="muted">Model status is unavailable. Is the server running?</td></tr>';
    });
  });
})();
