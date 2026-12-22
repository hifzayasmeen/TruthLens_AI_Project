/* TruthLens AI: shared Supabase browser client.
   The project URL and publishable key come from the server (/api/auth/config), which reads them from .env.
   Load /assets/vendor/supabase.min.js before this file.
   Use it as TruthLens.supabase().then(function (sb) { ... }) */
(function () {
  var TL = window.TruthLens = window.TruthLens || {};
  var client = null;

  var config = fetch('/api/auth/config', { credentials: 'same-origin' })
    .then(function (r) { return r.ok ? r.json() : {}; })
    .catch(function () { return {}; });

  // True when the server has Supabase keys and the client library loaded
  TL.supabaseReady = config.then(function (c) { return !!(c.url && c.key && window.supabase); });

  TL.supabase = function () {
    return config.then(function (c) {
      if (!c.url || !c.key || !window.supabase) throw new Error('Supabase is not set up on this server.');
      if (!client) {
        client = window.supabase.createClient(c.url, c.key, {
          auth: {
            flowType: 'pkce',           // Google returns a ?code that /auth/callback exchanges
            detectSessionInUrl: false,  // the callback page does the exchange itself
            persistSession: true,       // keeps the PKCE verifier across the trip to Google
            autoRefreshToken: false     // the site keeps its own login cookie after the callback
          }
        });
      }
      return client;
    });
  };
})();
