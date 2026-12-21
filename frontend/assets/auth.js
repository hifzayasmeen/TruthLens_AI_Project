/* TruthLens AI: log in and sign up pages */
(function () {
  var params = new URLSearchParams(location.search);

  // Only return to a page on this site (the server checks this again)
  function nextPage() {
    var n = params.get('next') || '';
    return /^\/(?![\/\\])/.test(n) && !/^\/(login|signup)\b/.test(n) ? n : '/analyze';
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

  document.addEventListener('DOMContentLoaded', function () {
    var form = document.getElementById('auth-form');
    if (!form) return;
    var mode = form.getAttribute('data-mode');
    var errBox = document.getElementById('auth-error');
    var submit = form.querySelector('button[type="submit"]');
    var submitLabel = submit.querySelector('span');
    var label = submitLabel.textContent;
    var next = nextPage();
    var f = { name: document.getElementById('name'), email: document.getElementById('email'), password: document.getElementById('password') };

    function showError(msg) {
      errBox.querySelector('span').textContent = msg;
      errBox.hidden = !msg;
    }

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

    // Errors sent back by the server after a Google / GitHub attempt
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
