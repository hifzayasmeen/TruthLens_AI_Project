/* TruthLens AI: profile settings page with name, password and the history saved to the account */
(function () {
  var TL = window.TruthLens;
  var COLORS = { real: 'var(--real)', mixed: 'var(--mixed)', fake: 'var(--fake)' };
  var KINDS = { image: 'image', video: 'video', audio: 'audio', text: 'text', code: 'code' };

  function $(id) { return document.getElementById(id); }

  function api(method, url, body) {
    var opts = { method: method, credentials: 'same-origin', headers: {} };
    if (body) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (r.status === 401) setTimeout(function () { location.replace('/login?next=' + encodeURIComponent('/profile')); }, 2500);
        if (!r.ok) throw new Error(d.detail || 'Something went wrong (status ' + r.status + '). Please try again.');
        return d;
      });
    }, function () { throw new Error('Could not reach the server. Please check your connection.'); });
  }

  // Messages use the same box as the log in page: red for problems and green when `ok` is true
  function say(box, msg, ok) {
    box.querySelector('span').textContent = msg || '';
    box.classList.toggle('ok', !!ok);
    box.querySelector('use').setAttribute('href', '/assets/icons.svg#' + (ok ? 'check' : 'alert'));
    box.hidden = !msg;
  }

  function busy(form, on, text) {
    var b = form.querySelector('button[type="submit"]');
    var s = b.querySelector('span');
    if (!b.dataset.label) b.dataset.label = s.textContent;
    b.disabled = on;
    s.textContent = on ? text : b.dataset.label;
  }

  function icon(name) {
    var s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    var u = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    s.setAttribute('class', 'i'); s.setAttribute('aria-hidden', 'true');
    u.setAttribute('href', '/assets/icons.svg#' + name); s.appendChild(u);
    return s;
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function showUser(user) {
    $('p-name').textContent = user.name || 'Your account';
    $('p-email').textContent = user.email || 'No email shared';
    $('p-via').textContent = 'Signed in with ' + (user.via === 'google' ? 'Google' : 'email');
    var pic = $('p-pic');
    pic.textContent = '';
    var initials = (user.name || user.email || '?').split(/\s+/).map(function (w) { return w[0]; }).join('').slice(0, 2).toUpperCase();
    if (user.avatar) {
      var img = document.createElement('img');
      img.src = user.avatar; img.alt = ''; img.referrerPolicy = 'no-referrer';
      img.onerror = function () { pic.textContent = initials; };
      pic.appendChild(img);
    } else pic.textContent = initials;
  }

  /* ---------- history ---------- */
  function renderHistory(items) {
    var rows = $('h-rows');
    rows.textContent = '';
    $('h-wrap').hidden = !items.length;
    $('h-clear').hidden = !items.length;
    var empty = $('h-empty');
    empty.hidden = !!items.length;
    empty.querySelector('b').textContent = 'No saved checks yet';
    empty.querySelector('span').textContent = 'Every check you run while logged in is saved here.';

    items.forEach(function (h) {
      var tr = el('tr');
      var name = el('div', 'name');
      var tile = el('span', 'tile');
      tile.appendChild(icon(KINDS[h.kind] || 'text'));
      name.appendChild(tile); name.appendChild(document.createTextNode(h.name));
      var td = el('td'); td.appendChild(name); tr.appendChild(td);

      var score = el('td', 'mono', Math.round(h.fake || 0) + '%');
      score.style.color = COLORS[h.level] || 'var(--ink)'; score.style.fontWeight = '600';
      tr.appendChild(score);

      td = el('td'); td.appendChild(el('span', 'badge ' + (COLORS[h.level] ? h.level : 'mixed'), h.verdict || ''));
      tr.appendChild(td);

      var date = new Date(h.created_at);
      td = el('td', 'muted', isNaN(date) ? '' : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }));
      td.style.whiteSpace = 'nowrap';
      tr.appendChild(td);

      td = el('td', 'h-actions');
      var open = el('a', 'btn ghost small', 'Open');
      open.href = '/analyze?r=' + encodeURIComponent(h.result_id);
      var del = el('button', 'btn ghost small', 'Delete');
      del.type = 'button';
      del.setAttribute('aria-label', 'Delete ' + h.name + ' from your history');
      del.addEventListener('click', function () {
        del.disabled = true;
        api('DELETE', '/api/history/' + encodeURIComponent(h.result_id)).then(function () {
          items = items.filter(function (x) { return x !== h; });
          renderHistory(items);
          say($('h-msg'), 'Deleted from your history.', true);
        }).catch(function (e) { del.disabled = false; say($('h-msg'), e.message); });
      });
      td.appendChild(open); td.appendChild(del);
      tr.appendChild(td);
      rows.appendChild(tr);
    });
  }

  function loadHistory() {
    api('GET', '/api/history').then(function (d) { renderHistory(d.items || []); }).catch(function (e) {
      $('h-empty').hidden = true;
      say($('h-msg'), e.message);
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    TL.auth.then(function (me) {
      if (!me.user) { location.replace('/login?next=' + encodeURIComponent('/profile')); return; }
      var user = me.user;
      $('profile').hidden = false;
      showUser(user);
      $('p-new-name').value = user.name || '';
      $('p-email-box').value = user.email || '';
      $('pw-card').hidden = user.via === 'google';
      if (location.hash === '#history') $('history').scrollIntoView();
      loadHistory();

      var nameForm = $('name-form');
      nameForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var box = nameForm.querySelector('.error');
        var name = $('p-new-name').value.trim();
        if (!name) { say(box, 'Please enter your name.'); return; }
        say(box, '');
        busy(nameForm, true, 'Saving...');
        api('PATCH', '/api/profile', { name: name }).then(function (d) {
          user = d.user;
          showUser(user);
          if (TL.showUser) TL.showUser(user);
          say(box, 'Your name is saved.', true);
        }).catch(function (err) { say(box, err.message); }).then(function () { busy(nameForm, false); });
      });

      var pwForm = $('pw-form');
      pwForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var box = pwForm.querySelector('.error');
        var cur = $('pw-current').value, nw = $('pw-new').value, again = $('pw-again').value;
        if (!cur) { say(box, 'Please enter your current password.'); return; }
        if (nw.length < 8) { say(box, 'The new password must be at least 8 characters long.'); return; }
        if (nw !== again) { say(box, 'The two new passwords do not match.'); return; }
        say(box, '');
        busy(pwForm, true, 'Changing...');
        api('POST', '/api/profile/password', { current_password: cur, new_password: nw }).then(function () {
          pwForm.reset();
          say(box, 'Your password is changed. Other devices have been signed out.', true);
        }).catch(function (err) { say(box, err.message); }).then(function () { busy(pwForm, false); });
      });

      $('h-clear').addEventListener('click', function () {
        if (!confirm('Delete your whole history? This cannot be undone.')) return;
        api('DELETE', '/api/history').then(function () {
          renderHistory([]);
          say($('h-msg'), 'Your history is deleted.', true);
        }).catch(function (e) { say($('h-msg'), e.message); });
      });
    });
  });
})();
