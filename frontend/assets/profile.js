/* TruthLens AI: profile settings page with details, photo, password, history and account options */
(function () {
  var TL = window.TruthLens;
  var COLORS = { real: 'var(--real)', mixed: 'var(--mixed)', fake: 'var(--fake)' };
  var KINDS = { image: 'image', video: 'video', audio: 'audio', text: 'text', code: 'code' };

  function $(id) { return document.getElementById(id); }

  function toLogin() { location.replace('/login?next=' + encodeURIComponent('/profile')); }

  // fetch with JSON in and out. A 401 means the login is gone, so the page moves to the log in page.
  function api(method, url, body) {
    var opts = { method: method, credentials: 'same-origin', headers: {} };
    if (body instanceof FormData) opts.body = body;
    else if (body) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (r.status === 401) setTimeout(toLogin, 2500);
        if (!r.ok) throw new Error(d.detail || 'Something went wrong (status ' + r.status + '). Please try again.');
        return d;
      });
    }, function () { throw new Error('Could not reach the server. Please check your connection.'); });
  }

  // Message boxes are red for problems and green when `ok` is true
  function say(box, msg, ok) {
    box.querySelector('span').textContent = msg || '';
    box.classList.toggle('ok', !!ok);
    box.querySelector('use').setAttribute('href', '/assets/icons.svg#' + (ok ? 'check' : 'alert'));
    box.hidden = !msg;
  }

  // Disable a button while its request runs. With `text` the label changes too and comes back afterwards.
  function busy(btn, on, text) {
    btn.disabled = on;
    var s = btn.querySelector('span');
    if (!s) return;  // buttons with an icon keep their content
    if (on && text) { btn.dataset.label = s.textContent; s.textContent = text; }
    else if (!on && btn.dataset.label) { s.textContent = btn.dataset.label; delete btn.dataset.label; }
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

  function day(iso) {
    var d = new Date(iso);
    return isNaN(d) ? '' : d.toLocaleDateString([], { day: 'numeric', month: 'long', year: 'numeric' });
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
    if (TL.showUser) TL.showUser(user);  // keep the header in step
  }

  /* ---------- history ---------- */
  function renderStats(items) {
    var count = function (level) { return items.filter(function (h) { return h.level === level; }).length; };
    $('h-stats').hidden = !items.length;
    $('st-total').textContent = items.length;
    $('st-real').textContent = count('real');
    $('st-mixed').textContent = count('mixed');
    $('st-fake').textContent = count('fake');
  }

  function renderHistory(items) {
    var rows = $('h-rows');
    rows.textContent = '';
    renderStats(items);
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

  /* ---------- page ---------- */
  document.addEventListener('DOMContentLoaded', function () {
    TL.auth.then(function (me) {
      if (!me.user) return toLogin();
      var user = me.user;
      $('profile').hidden = false;
      showUser(user);
      $('p-new-name').value = user.name || '';
      $('p-email-box').value = user.email || '';
      if (location.hash === '#history') $('history').scrollIntoView();
      loadHistory();

      // Account details from Supabase: member since and whether a photo was uploaded
      api('GET', '/api/profile').then(function (d) {
        if (d.created_at) $('p-since').textContent = 'Member since ' + day(d.created_at);
        $('p-photo-remove').hidden = !d.has_custom_avatar;
      }).catch(function () {});

      /* details: name */
      var nameForm = $('name-form');
      nameForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var box = nameForm.querySelector('.error'), btn = nameForm.querySelector('button[type="submit"]');
        var name = $('p-new-name').value.trim();
        if (!name) { say(box, 'Please enter your name.'); return; }
        say(box, '');
        busy(btn, true, 'Saving...');
        api('PATCH', '/api/profile', { name: name }).then(function (d) {
          user = d.user; showUser(user);
          say(box, 'Your name is saved.', true);
        }).catch(function (err) { say(box, err.message); }).then(function () { busy(btn, false); });
      });

      /* details: photo */
      var photo = $('p-photo'), removeBtn = $('p-photo-remove'), photoMsg = $('photo-msg');
      document.querySelector('label[for="p-photo"]').addEventListener('keydown', function (e) {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); photo.click(); }
      });
      photo.addEventListener('change', function () {
        var f = photo.files[0];
        photo.value = '';
        if (!f) return;
        if (!/^image\//.test(f.type)) { say(photoMsg, 'Please choose an image file.'); return; }
        if (f.size > 4 * 1048576) { say(photoMsg, 'The photo can be at most 4 MB.'); return; }
        var fd = new FormData(); fd.append('file', f, f.name || 'photo');
        say(photoMsg, 'Uploading your photo...', true);
        api('POST', '/api/profile/avatar', fd).then(function (d) {
          user = d.user; showUser(user); removeBtn.hidden = false;
          say(photoMsg, 'Your new photo is saved.', true);
        }).catch(function (err) { say(photoMsg, err.message); });
      });
      removeBtn.addEventListener('click', function () {
        busy(removeBtn, true);
        api('DELETE', '/api/profile/avatar').then(function (d) {
          user = d.user; showUser(user); removeBtn.hidden = true;
          say(photoMsg, 'Your photo is removed.', true);
        }).catch(function (err) { say(photoMsg, err.message); }).then(function () { busy(removeBtn, false); });
      });

      /* password: change it, or get an email link (also lets Google users add a password) */
      var pwForm = $('pw-form'), google = user.via === 'google';
      pwForm.hidden = google;
      if (google) {
        $('pw-link-title').textContent = 'Add a password';
        $('pw-link-text').textContent = 'You sign in with Google. A password lets you log in with your email address too.';
        $('pw-link-btn').textContent = 'Email me a link to set one';
      }
      $('pw-link-btn').addEventListener('click', function () {
        var btn = $('pw-link-btn');
        busy(btn, true);
        api('POST', '/api/auth/forgot', { email: user.email }).then(function (d) {
          say($('pw-link-msg'), d.message, true);
        }).catch(function (err) { say($('pw-link-msg'), err.message); }).then(function () { busy(btn, false); });
      });
      pwForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var box = pwForm.querySelector('.error'), btn = pwForm.querySelector('button[type="submit"]');
        var cur = $('pw-current').value, nw = $('pw-new').value, again = $('pw-again').value;
        if (!cur) { say(box, 'Please enter your current password.'); return; }
        if (nw.length < 8) { say(box, 'The new password must be at least 8 characters long.'); return; }
        if (nw !== again) { say(box, 'The two new passwords do not match.'); return; }
        say(box, '');
        busy(btn, true, 'Changing...');
        api('POST', '/api/profile/password', { current_password: cur, new_password: nw }).then(function () {
          pwForm.reset();
          say(box, 'Your password is changed. Other devices have been signed out.', true);
        }).catch(function (err) { say(box, err.message); }).then(function () { busy(btn, false); });
      });

      /* history: delete all */
      $('h-clear').addEventListener('click', function () {
        if (!confirm('Delete your whole history? This cannot be undone.')) return;
        api('DELETE', '/api/history').then(function () {
          renderHistory([]);
          say($('h-msg'), 'Your history is deleted.', true);
        }).catch(function (e) { say($('h-msg'), e.message); });
      });

      /* privacy and account */
      var aMsg = $('a-msg');
      $('a-export').addEventListener('click', function () {
        var btn = $('a-export');
        busy(btn, true);
        fetch('/api/profile/export', { credentials: 'same-origin' }).then(function (r) {
          if (r.status === 401) setTimeout(toLogin, 2500);
          if (!r.ok) return r.json().catch(function () { return {}; }).then(function (d) { throw new Error(d.detail || 'The download could not be prepared.'); });
          return r.blob();
        }).then(function (blob) {
          var url = URL.createObjectURL(blob), a = document.createElement('a');
          a.href = url; a.download = 'truthlens_my_data.json';
          document.body.appendChild(a); a.click(); a.remove();
          setTimeout(function () { URL.revokeObjectURL(url); }, 5000);
          say(aMsg, 'Your data file is downloaded.', true);
        }).catch(function (err) { say(aMsg, err.message); }).then(function () { busy(btn, false); });
      });
      $('a-signout').addEventListener('click', function () {
        if (!confirm('Sign out of TruthLens on every device, including this one?')) return;
        api('POST', '/api/profile/signout-all').then(function () { location.replace('/login'); })
          .catch(function (err) { say(aMsg, err.message); });
      });
      $('a-delete').addEventListener('click', function () {
        var typed = prompt('This removes your account, photo and history for good.\nType DELETE to confirm.');
        if (typed === null) return;
        if (typed.trim().toUpperCase() !== 'DELETE') { say(aMsg, 'The account was not deleted. Type DELETE to confirm.'); return; }
        api('POST', '/api/profile/delete', { confirm: 'DELETE' }).then(function () {
          alert('Your account is deleted.');
          location.replace('/');
        }).catch(function (err) { say(aMsg, err.message); });
      });
    });
  });
})();
