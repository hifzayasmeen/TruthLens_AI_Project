/* TruthLens AI: log in, sign up and reset password pages, and the /auth/callback page */
(function () {
  var params = new URLSearchParams(location.search);
  var NEXT_KEY = 'tl_next';  // where to go after Google, kept while the browser visits Google

  // Only return to a page on this site (the server checks this again)
  function safeNext(n) {
    n = n || '';
    return /^\/(?![\/\\])/.test(n) && !/^\/(login|signup|auth)\b/.test(n) ? n : '/analyze';
  }
  function nextPage() { return safeNext(params.get('next')); }

  // Supabase sends the browser back to /auth/callback?code=... after Google
  function finishGoogle(box) {
    // Links from Supabase emails also land here: send them to the page that handles them
    var type = new URLSearchParams(location.hash.slice(1)).get('type');
    if (type === 'recovery') return location.replace('/reset-password' + location.hash);
    if (type === 'signup' || type === 'email' || type === 'invite') return location.replace('/login' + location.hash);
    var title = box.querySelector('[data-title]');
    var text = box.querySelector('[data-text]');
    var hash = new URLSearchParams(location.hash.slice(1));
    var next = safeNext(sessionStorage.getItem(NEXT_KEY));
    sessionStorage.removeItem(NEXT_KEY);

    function fail(msg) {
      box.classList.add('failed');
      title.textContent = 'Google sign in did not finish';
      text.textContent = msg;
      box.querySelector('[data-back]').hidden = false;
    }

    var err = params.get('error_description') || hash.get('error_description') || params.get('error') || hash.get('error');
    var code = params.get('code');
    history.replaceState(null, '', location.pathname);  // keep the code out of the address bar and history
    if (err) return fail(err.replace(/\+/g, ' ') + '. Please try again.');
    if (!code) return fail('The sign in link has no code. Please start again from the log in page.');

    window.TruthLens.supabase().then(function (sb) {
      return sb.auth.exchangeCodeForSession(code);
    }).then(function (res) {
      if (res.error || !res.data || !res.data.session) {
        throw new Error('The sign in could not be completed. If you opened the link in another browser start again here.');
      }
      return fetch('/api/auth/supabase', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ access_token: res.data.session.access_token, refresh_token: res.data.session.refresh_token,
          expires_at: res.data.session.expires_at })
      });
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok) throw new Error(d.detail || 'The server could not log you in (status ' + r.status + ').');
      });
    }).then(function () {
      // The server keeps the session in its login cookie now. Remove the copy in this browser storage
      // without signing out, because signing out would end the session the server just stored.
      Object.keys(localStorage).forEach(function (k) { if (/^sb\b.*auth\b.*token/.test(k)) localStorage.removeItem(k); });
      location.replace(next);
    }).catch(function (e) {
      fail(e.message === 'Failed to fetch' ? 'Could not reach the server. Please check your connection and try again.' : e.message);
    });
  }

  function strength(pw) {
    if (!pw) return 0;
    var s = 0;
    if (pw.length >= 8) s++;
    if (pw.length >= 12) s++;
    if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) s++;
    if (/\d/.test(pw) && /[^A-Za-z0-9]/.test(pw)) s++;
    return Math.max(1, Math.min(4, s));
  }

  // Message box: red for problems and green when `ok` is true
  function say(box, msg, ok) {
    box.querySelector('span').textContent = msg || '';
    box.classList.toggle('ok', !!ok);
    box.setAttribute('role', ok ? 'status' : 'alert');
    box.querySelector('use').setAttribute('href', '/assets/icons.svg#' + (ok ? 'check' : 'alert'));
    box.hidden = !msg;
  }

  function postJSON(url, body) {
    return fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok) throw new Error(d.detail || 'Something went wrong (status ' + r.status + '). Please try again.');
          return d;
        });
      }, function () { throw new Error('Could not reach the server. Please check your connection.'); });
  }

  function peekButtons(root) {
    root.querySelectorAll('.peek').forEach(function (b) {
      b.addEventListener('click', function () {
        var input = document.getElementById(b.getAttribute('aria-controls'));
        var show = input.type === 'password';
        input.type = show ? 'text' : 'password';
        b.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
        b.querySelector('use').setAttribute('href', '/assets/icons.svg#' + (show ? 'eye-off' : 'eye'));
        input.focus();
      });
    });
  }

  // /reset-password: ask for a link by email, or choose the new password after opening the link
  function resetPage() {
    var hash = new URLSearchParams(location.hash.slice(1));
    var ask = document.getElementById('reset-request');
    var choose = document.getElementById('reset-new');
    history.replaceState(null, '', location.pathname);  // the link's tokens should not stay in the address bar

    if (hash.get('error_description')) say(ask.querySelector('.error'), hash.get('error_description') + '. Please request a new link.');
    if (hash.get('type') === 'recovery' && hash.get('access_token')) {
      ask.hidden = true; choose.hidden = false;
      document.getElementById('reset-title').textContent = 'Choose a new password';
      document.getElementById('reset-lede').textContent = 'Your link is confirmed. Pick a new password for your account.';
      var pw = document.getElementById('password'), again = document.getElementById('password-again');
      var meter = document.getElementById('strength');
      pw.addEventListener('input', function () { meter.setAttribute('data-score', strength(pw.value)); });
      peekButtons(choose);
      pw.focus();
      choose.addEventListener('submit', function (e) {
        e.preventDefault();
        var box = choose.querySelector('.error'), btn = choose.querySelector('button[type="submit"]');
        if (pw.value.length < 8) return say(box, 'The password must be at least 8 characters long.');
        if (pw.value !== again.value) return say(box, 'The two passwords do not match.');
        say(box, ''); btn.disabled = true;
        postJSON('/api/auth/reset', { access_token: hash.get('access_token'), refresh_token: hash.get('refresh_token'),
          expires_at: parseInt(hash.get('expires_at'), 10) || 0, password: pw.value })
          .then(function () {
            say(box, 'Your password is changed and you are logged in. Taking you to your profile.', true);
            setTimeout(function () { location.replace('/profile'); }, 1500);
          })
          .catch(function (err) { btn.disabled = false; say(box, err.message); });
      });
      return;
    }

    var email = document.getElementById('reset-email');
    email.value = params.get('email') || '';
    ask.addEventListener('submit', function (e) {
      e.preventDefault();
      var box = ask.querySelector('.error'), btn = ask.querySelector('button[type="submit"]');
      var value = email.value.trim();
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(value)) return say(box, 'Please enter a valid email address.');
      say(box, ''); btn.disabled = true;
      postJSON('/api/auth/forgot', { email: value })
        .then(function (d) { say(box, d.message, true); })
        .catch(function (err) { say(box, err.message); })
        .then(function () { btn.disabled = false; });
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    var callback = document.getElementById('auth-callback');
    if (callback) return finishGoogle(callback);
    if (document.getElementById('reset-box')) return resetPage();
    var form = document.getElementById('auth-form');
    if (!form) return;
    var mode = form.getAttribute('data-mode');
    var errBox = document.getElementById('auth-error');
    var submit = form.querySelector('button[type="submit"]');
    var submitLabel = submit.querySelector('span');
    var label = submitLabel.textContent;
    var next = nextPage();
    var f = { name: document.getElementById('name'), email: document.getElementById('email'), password: document.getElementById('password') };

    // The same box shows errors, and good news when `ok` is true
    function showError(msg, ok) {
      errBox.querySelector('span').textContent = msg;
      errBox.classList.toggle('ok', !!ok);
      errBox.setAttribute('role', ok ? 'status' : 'alert');
      errBox.querySelector('use').setAttribute('href', '/assets/icons.svg#' + (ok ? 'check' : 'alert'));
      errBox.hidden = !msg;
    }

    // Back from the confirmation email Supabase sends after sign up (details come in the #fragment)
    var hash = new URLSearchParams(location.hash.slice(1));
    if (hash.get('error_description')) showError(hash.get('error_description') + '. Sign up again or log in.');
    else if (hash.get('type') === 'signup' || hash.get('type') === 'email') showError('Your email is confirmed. Log in below.', true);
    if (location.hash) history.replaceState(null, '', location.pathname + location.search);

    // Already logged in: go straight on
    window.TruthLens.auth.then(function (me) {
      if (me.user) { location.replace(next); return; }
      (me.providers || []).forEach(function (p) {
        var b = document.querySelector('.oauth-btn[data-provider="' + p.id + '"]');
        if (b && !p.enabled) { b.classList.add('off'); b.title = 'Sign in with ' + p.name + ' is not set up on this server yet'; }
      });
    });

    // Keep ?next= on the provider buttons and on the "Log in" / "Sign up" switch link
    document.querySelectorAll('.oauth-btn').forEach(function (a) {
      a.href = '/auth/' + a.getAttribute('data-provider') + '?next=' + encodeURIComponent(next);
    });
    document.querySelectorAll('[data-keep-next]').forEach(function (a) {
      if (params.get('next')) a.href += '?next=' + encodeURIComponent(next);
    });
    document.querySelectorAll('[data-keep-email]').forEach(function (a) {
      a.addEventListener('click', function () {
        var v = f.email.value.trim();
        a.href = '/reset-password' + (v ? '?email=' + encodeURIComponent(v) : '');
      });
    });

    // Google through Supabase: the button opens Google and Supabase brings the browser back to /auth/callback.
    // Without Supabase keys on the server the button keeps its /auth/google link.
    var google = document.querySelector('.oauth-btn[data-provider="google"]');
    var useSupabase = false;
    if (window.TruthLens.supabaseReady) window.TruthLens.supabaseReady.then(function (ok) { useSupabase = ok; });
    if (google) google.addEventListener('click', function (e) {
      if (!useSupabase || google.classList.contains('off')) return;  // the server explains what is missing
      e.preventDefault();
      if (google.getAttribute('aria-disabled') === 'true') return;
      google.setAttribute('aria-disabled', 'true');
      showError('');
      sessionStorage.setItem(NEXT_KEY, next);
      window.TruthLens.supabase().then(function (sb) {
        return sb.auth.signInWithOAuth({ provider: 'google', options: { redirectTo: window.location.origin + '/auth/callback' } });
      }).then(function (res) {
        if (res && res.error) throw res.error;
      }).catch(function (err) {
        google.removeAttribute('aria-disabled');
        showError('Could not open Google sign in. ' + (err && err.message ? err.message : 'Please try again.'));
      });
    });

    // Errors sent back by the server after a Google attempt
    if (params.get('error')) {
      showError(params.get('error'));
      params.delete('error');
      history.replaceState(null, '', location.pathname + (params.toString() ? '?' + params : ''));
    }

    // Show / hide password
    form.querySelectorAll('.peek').forEach(function (b) {
      b.addEventListener('click', function () {
        var input = document.getElementById(b.getAttribute('aria-controls'));
        var show = input.type === 'password';
        input.type = show ? 'text' : 'password';
        b.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
        b.querySelector('use').setAttribute('href', '/assets/icons.svg#' + (show ? 'eye-off' : 'eye'));
        input.focus();
      });
    });

    var meter = document.getElementById('strength');
    if (meter) f.password.addEventListener('input', function () { meter.setAttribute('data-score', strength(f.password.value)); });

    form.addEventListener('submit', function (e) {
      e.preventDefault();
      showError('');
      var data = { email: f.email.value.trim(), password: f.password.value };
      if (mode === 'signup') data.name = f.name.value.trim();

      if (mode === 'signup' && !data.name) return showError('Please enter your name.'), f.name.focus();
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(data.email)) return showError('Please enter a valid email address.'), f.email.focus();
      if (!data.password) return showError('Please enter your password.'), f.password.focus();
      if (mode === 'signup' && data.password.length < 8) return showError('The password must be at least 8 characters long.'), f.password.focus();

      submit.disabled = true;
      submitLabel.textContent = mode === 'signup' ? 'Creating account...' : 'Logging in...';
      fetch('/api/auth/' + mode, {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data)
      }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok) {
            var detail = Array.isArray(d.detail) ? d.detail.map(function (x) { return x.msg; }).join('. ') : d.detail;
            throw new Error(detail || 'Something went wrong (status ' + r.status + '). Please try again.');
          }
          if (d.confirm) {  // the account needs its email confirmed before the first log in
            showError(d.message, true);
            form.reset();
            submit.disabled = false;
            submitLabel.textContent = label;
            return;
          }
          location.replace(next);
        });
      }).catch(function (err) {
        showError(err.message === 'Failed to fetch' ? 'Could not reach the server. Is it running?' : err.message);
        submit.disabled = false;
        submitLabel.textContent = label;
      });
    });
  });
})();
