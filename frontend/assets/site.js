/* TruthLens AI: theme toggle and model status, shared by every page */
(function () {
  var root = document.documentElement;
  var KEY = 'truthlens.theme';

  function label(t) {
    var b = document.getElementById('theme-toggle');
    if (!b) return;
    b.querySelector('span').textContent = t === 'dark' ? 'Light mode' : 'Dark mode';
    b.setAttribute('aria-pressed', String(t === 'dark'));
  }

  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; });
  }

  document.addEventListener('DOMContentLoaded', function () {
    label(root.getAttribute('data-theme'));
    var b = document.getElementById('theme-toggle');
    if (b) b.addEventListener('click', function () {
      var t = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      root.setAttribute('data-theme', t);
      try { localStorage.setItem(KEY, t); } catch (e) {}
      label(t);
    });

    var body = document.getElementById('model-status');
    var fmt = document.getElementById('format-list');
    if (!body && !fmt) return;
    fetch('/api/status').then(function (r) { return r.json(); }).then(function (s) {
      if (body) body.innerHTML = s.models.map(function (m) {
        return '<tr><td>' + esc(m.name) + '</td><td>' + esc(m.use) + '</td><td><span class="state ' + (m.active ? 'on">Active' : 'off">Not loaded') +
          '</span></td><td class="muted">' + (m.active ? 'Weights found and in use' : esc(m.how)) + '</td></tr>';
      }).join('');
      if (fmt) fmt.innerHTML = Object.keys(s.formats).map(function (k) {
        return '<tr><td>' + esc(k.charAt(0).toUpperCase() + k.slice(1)) + '</td><td class="mono">' +
          esc(s.formats[k].map(function (e) { return e.slice(1).toUpperCase(); }).join('  ')) + '</td></tr>';
      }).join('') + '<tr><td>Limit</td><td class="mono">' + s.max_upload_mb + ' MB per file</td></tr>';
    }).catch(function () {
      if (body) body.innerHTML = '<tr><td colspan="4" class="muted">Model status is unavailable. Is the server running?</td></tr>';
    });
  });
})();
