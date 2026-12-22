"""Accounts: sign up and log in with email and password, or with Google through OAuth 2.0.

- With SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY set, accounts live in Supabase Auth. Google sign in then runs in
  the browser with supabase.auth.signInWithOAuth, and /auth/callback hands the session to POST /api/auth/supabase.
- Without Supabase, users are stored in a SQLite file (DATABASE_PATH, default data/truthlens.db) and Google sign in
  uses GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET directly through /auth/google.
- The login session is an HttpOnly cookie signed with HMAC-SHA256 (SECRET_KEY), so no extra packages are needed.
- OAuth uses the authorization code flow with a `state` value and PKCE, both kept in a short lived signed cookie.

Settings come from environment variables, or from a .env file in the repository root (see .env.example).
"""
import base64, hashlib, hmac, json, logging, os, re, secrets, sqlite3, threading, time, urllib.parse
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import requests
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("uvicorn.error")


def _load_env(path):
    """Tiny .env reader (KEY=VALUE per line). Variables already set in the environment win."""
    try: lines = path.read_text(encoding="utf-8").splitlines()
    except OSError: return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line: continue
        k, v = line.split("=", 1)
        k, v = k.strip().removeprefix("export ").strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'": v = v[1:-1]
        os.environ.setdefault(k, v)


_load_env(ROOT / ".env")

ON_VERCEL = bool(os.getenv("VERCEL"))
# Vercel only allows writing to /tmp, and that folder is cleared now and then: use a hosted database for real users there
DB_PATH = Path(os.getenv("DATABASE_PATH") or ("/tmp/truthlens.db" if ON_VERCEL else ROOT / "data" / "truthlens.db"))
PUBLIC_URL = os.getenv("PUBLIC_URL", "").rstrip("/")  # e.g. https://truthlens.vercel.app; used to build OAuth redirect URIs
SESSION_COOKIE, STATE_COOKIE = "tl_session", "tl_oauth"
SESSION_AGE, STATE_AGE = 30 * 24 * 3600, 600  # stay logged in 30 days; an OAuth attempt must finish within 10 minutes
DEFAULT_NEXT = "/analyze"

_secret = os.getenv("SECRET_KEY", "")
if not _secret:
    _secret = secrets.token_urlsafe(32)
    log.warning("SECRET_KEY is not set: using a random key, so everyone is logged out when the server restarts%s",
                ". On Vercel each instance gets its own key and logins will not stick: set SECRET_KEY" if ON_VERCEL else "")
KEY = _secret.encode()

PROVIDERS = {
    "google": {"name": "Google", "scope": "openid email profile",
               "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
               "token": "https://oauth2.googleapis.com/token"},
}
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
MIN_PW, MAX_PW = 8, 256
router = APIRouter()


def creds(provider):
    p = provider.upper()
    return os.getenv(f"{p}_CLIENT_ID", "").strip(), os.getenv(f"{p}_CLIENT_SECRET", "").strip()


def enabled(provider): return sb_provider(provider) if SUPABASE else all(creds(provider))


# ---------- Supabase Auth ----------
SB_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SB_KEY = (os.getenv("SUPABASE_PUBLISHABLE_KEY") or os.getenv("SUPABASE_ANON_KEY") or "").strip()
SUPABASE = bool(SB_URL and SB_KEY)
_sb_settings, _sb_settings_at = {}, 0.0


def _sb(path, body, token=None, method="POST", **params):
    """Call the Supabase Auth API, as the user when `token` is given. Returns (HTTP status, JSON body as a dict)."""
    headers = {"apikey": SB_KEY, "Content-Type": "application/json"}
    if token: headers["Authorization"] = f"Bearer {token}"
    try:
        r = requests.request(method, f"{SB_URL}/auth/v1{path}", params=params, json=body, timeout=15, headers=headers)
    except requests.RequestException:
        log.exception("Supabase Auth could not be reached")
        raise HTTPException(503, "The account service could not be reached. Please try again in a moment.")
    try: d = r.json()
    except ValueError: d = {}
    return r.status_code, d if isinstance(d, dict) else {}


def _sb_error(d):
    """Supabase Auth errors come as {error_code, msg} or, from older endpoints, {error, error_description}."""
    return (d.get("error_code") or d.get("error") or ""), (d.get("msg") or d.get("error_description") or d.get("message") or "")


def sb_provider(provider):
    """True when Supabase is set up and this provider is turned on in its dashboard (checked every 5 minutes)."""
    global _sb_settings, _sb_settings_at
    if not SUPABASE: return False
    if time.time() - _sb_settings_at > 300:
        try:
            r = requests.get(f"{SB_URL}/auth/v1/settings", headers={"apikey": SB_KEY}, timeout=5)
            _sb_settings = r.json().get("external", {}) if r.ok else {}
            _sb_settings_at = time.time()
        except (requests.RequestException, ValueError, AttributeError):
            _sb_settings, _sb_settings_at = {}, time.time() - 240  # try again in a minute
    return bool(_sb_settings.get(provider))


def _sb_user(u):
    """Turn a Supabase user into the dict kept in the session cookie."""
    meta = u.get("user_metadata") or {}
    email = (u.get("email") or meta.get("email") or "").strip().lower() or None
    # display_name is set in Profile settings. Google rewrites name and full_name at every sign in.
    name = " ".join(str(meta.get("display_name") or meta.get("name") or meta.get("full_name") or "").split())[:80]
    # avatar_custom is a photo uploaded in Profile settings ("none" after the user removed it)
    custom = meta.get("avatar_custom")
    avatar = None if custom == "none" else custom or meta.get("avatar_url") or meta.get("picture")
    return {"id": u["id"], "name": name or (email.split("@")[0] if email else "User"), "email": email,
            "avatar": avatar if str(avatar or "").startswith("https://") else None}


# ---------- database ----------
_init_lock = threading.Lock()
_ready = False


@contextmanager
def _db():
    global _ready
    if not _ready:
        with _init_lock:
            if not _ready:
                DB_PATH.parent.mkdir(parents=True, exist_ok=True)
                with sqlite3.connect(DB_PATH) as con:
                    con.executescript("""
                        CREATE TABLE IF NOT EXISTS users (
                            id       INTEGER PRIMARY KEY AUTOINCREMENT,
                            email    TEXT UNIQUE COLLATE NOCASE,   -- NULL when a provider gave no verified email
                            name     TEXT NOT NULL,
                            password TEXT,                          -- NULL for accounts that only use Google
                            avatar   TEXT,
                            verified INTEGER NOT NULL DEFAULT 0,    -- 1 once a provider has confirmed the email
                            created  TEXT NOT NULL
                        );
                        CREATE TABLE IF NOT EXISTS oauth_accounts (
                            provider TEXT NOT NULL,
                            subject  TEXT NOT NULL,                 -- the provider's own user id
                            user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                            PRIMARY KEY (provider, subject)
                        );""")
                con.close()
                _ready = True
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con: yield con  # commits on success, rolls back on error
    finally: con.close()


def _now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- passwords ----------
def hash_password(pw):
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${h.hex()}"


def check_password(pw, stored):
    try:
        _, n, r, p, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=len(h) // 2)
    except (ValueError, AttributeError): return False
    return hmac.compare_digest(calc.hex(), h)


_DUMMY_HASH = hash_password(secrets.token_hex(8))  # checked for unknown emails so the reply takes the same time

# Slow down password guessing: at most 10 failed logins per email and per IP address in 15 minutes
_fails, _fails_lock, FAIL_LIMIT, FAIL_WINDOW = {}, threading.Lock(), 10, 900


def _too_many(*keys):
    now = time.time()
    with _fails_lock:
        for k in keys: _fails[k] = [t for t in _fails.get(k, ()) if now - t < FAIL_WINDOW]
        return any(len(_fails[k]) >= FAIL_LIMIT for k in keys)


def _record_fail(*keys):
    with _fails_lock:
        for k in keys: _fails.setdefault(k, []).append(time.time())


# ---------- signed cookies ----------
def _b64(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
def _unb64(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
def _mac(body): return _b64(hmac.new(KEY, body.encode(), hashlib.sha256).digest())


def sign(kind, data, max_age):
    body = _b64(json.dumps({**data, "k": kind, "exp": int(time.time()) + max_age}, separators=(",", ":")).encode())
    return body + "." + _mac(body)


def unsign(token, kind):
    try:
        body, sig = token.split(".")
        if not hmac.compare_digest(sig, _mac(body)): return None
        data = json.loads(_unb64(body))
    except Exception: return None
    return data if data.get("k") == kind and data.get("exp", 0) > time.time() else None


def base_url(request):
    if PUBLIC_URL: return PUBLIC_URL
    proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}"


def _secure(request): return base_url(request).startswith("https://")


def safe_next(target):
    """Only allow redirects to a path on this site (blocks //evil.com and similar)."""
    target = str(target or "")
    if not target.startswith("/") or target.startswith(("//", "/\\")) or any(c in target for c in "\r\n\t"):
        return DEFAULT_NEXT
    return target if not target.startswith(("/login", "/signup")) else DEFAULT_NEXT


def _public(u):
    return {"id": u["id"], "name": u["name"], "email": u["email"], "avatar": u["avatar"], "via": u.get("via", "email")}


def _tokens(d):
    """The parts of a Supabase session kept in the login cookie, so the server can act as the user."""
    exp = d.get("expires_at") or time.time() + int(d.get("expires_in") or 3600)
    return {"at": d["access_token"], "rt": d.get("refresh_token"), "ae": int(exp)} if d.get("access_token") else {}


def _set_session(resp, request, data):
    data = {k: v for k, v in data.items() if k not in ("k", "exp")}
    token = sign("session", data, SESSION_AGE)
    if len(token) > 3900:  # browsers drop cookies over 4 KB. Keep the login and leave out the Supabase tokens
        log.warning("Session cookie too large (%d bytes): Supabase tokens left out", len(token))
        token = sign("session", {k: v for k, v in data.items() if k not in ("at", "rt", "ae")}, SESSION_AGE)
    resp.set_cookie(SESSION_COOKIE, token, max_age=SESSION_AGE, httponly=True, samesite="lax", secure=_secure(request), path="/")
    request.state.tl_session = data  # later calls in this request see the new values
    return resp


def _start_session(resp, request, user, via, tokens=None):
    data = {"id": user["id"], "name": user["name"], "email": user["email"], "avatar": user["avatar"], "via": via, **(tokens or {})}
    return _set_session(resp, request, data)


def update_session(resp, request, **changes):
    """Change values in the login cookie of the current user, for example a new name."""
    s = current_user(request)
    if s: _set_session(resp, request, {**s, **changes})


def end_session(resp, request):
    resp.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=_secure(request))
    request.state.tl_session = None


def session_ended(request, msg="Your session has ended. Please log in again."):
    """A 401 error that also removes the login cookie, so the browser goes back to the log in page."""
    cookie = f"{SESSION_COOKIE}=; Max-Age=0; Path=/; HttpOnly; SameSite=lax" + ("; Secure" if _secure(request) else "")
    return HTTPException(401, msg, headers={"Set-Cookie": cookie})


def sb_access(request, response):
    """The Supabase access token of the logged in user, renewed shortly before it expires.
    The renewed tokens are written to `response` as a new login cookie."""
    s = current_user(request)
    if not s: raise HTTPException(401, "Please log in first.")
    if not SUPABASE: raise HTTPException(501, "Profiles and history need Supabase, which is not set up on this server.")
    if not s.get("rt"): raise session_ended(request, "Please log in again to use your profile and history.")
    if s.get("ae", 0) - 60 > time.time(): return s["at"]
    status, d = _sb("/token", {"refresh_token": s["rt"]}, grant_type="refresh_token")
    if status != 200 or not d.get("access_token"): raise session_ended(request)
    _set_session(response, request, {**s, **_tokens(d)})
    return d["access_token"]


def current_user(request):
    """The logged in user as a dict, or None. Use it in any route that should know who is calling."""
    if hasattr(request.state, "tl_session"): return request.state.tl_session
    return unsign(request.cookies.get(SESSION_COOKIE, ""), "session")


def require_user(request):
    """FastAPI dependency: `user = Depends(auth.require_user)` makes a route answer 401 to visitors who are not logged in."""
    u = current_user(request)
    if not u: raise HTTPException(401, "Please log in first.")
    return u


async def _json_body(request):
    if "application/json" not in request.headers.get("content-type", ""):
        raise HTTPException(415, "Send the form as JSON.")  # also stops cross site HTML form posts
    try: d = await request.json()
    except Exception: raise HTTPException(400, "Invalid request.")
    if not isinstance(d, dict): raise HTTPException(400, "Invalid request.")
    return d


def _ip(request):
    fwd = request.headers.get("x-forwarded-for", "")
    return (fwd.split(",")[0].strip() if fwd else "") or (request.client.host if request.client else "?")


# ---------- email and password ----------
@router.get("/api/auth/me")
def me(request: Request):
    u = current_user(request)
    return {"user": _public(u) if u else None,
            "providers": [{"id": k, "name": v["name"], "enabled": enabled(k)} for k, v in PROVIDERS.items()]}


@router.post("/api/auth/signup")
async def signup(request: Request):
    d = await _json_body(request)
    name = " ".join(str(d.get("name", "")).split())[:80]
    email = str(d.get("email", "")).strip().lower()
    pw = str(d.get("password", ""))
    if not name: raise HTTPException(400, "Please enter your name.")
    if len(email) > 254 or not EMAIL_RE.match(email): raise HTTPException(400, "Please enter a valid email address.")
    if len(pw) < MIN_PW: raise HTTPException(400, f"The password must be at least {MIN_PW} characters long.")
    if len(pw) > MAX_PW: raise HTTPException(400, f"The password can be at most {MAX_PW} characters long.")
    if SUPABASE: return _sb_signup(request, name, email, pw)
    pw_hash = hash_password(pw)
    with _db() as con:
        row = con.execute("SELECT password FROM users WHERE email = ?", (email,)).fetchone()
        if row:
            raise HTTPException(409, "An account with this email already exists. Log in instead." if row["password"] else
                                "This email already has an account that signs in with Google. Use the Google button to log in.")
        cur = con.execute("INSERT INTO users (email, name, password, avatar, verified, created) VALUES (?, ?, ?, NULL, 0, ?)",
                          (email, name, pw_hash, _now()))
        user = {"id": cur.lastrowid, "name": name, "email": email, "avatar": None}
    return _start_session(JSONResponse({"user": _public(user)}, status_code=201), request, user, "email")


@router.post("/api/auth/login")
async def login(request: Request):
    d = await _json_body(request)
    email = str(d.get("email", "")).strip().lower()
    pw = str(d.get("password", ""))[:MAX_PW]
    if not email or not pw: raise HTTPException(400, "Please enter your email and password.")
    keys = ("email:" + email, "ip:" + _ip(request))
    if _too_many(*keys): raise HTTPException(429, "Too many failed attempts. Please wait 15 minutes and try again.")
    if SUPABASE: return _sb_login(request, email, pw, keys)
    with _db() as con:
        row = con.execute("SELECT id, name, email, avatar, password FROM users WHERE email = ?", (email,)).fetchone()
    if row and not row["password"]:
        raise HTTPException(400, "This account signs in with Google. Use the Google button above.")
    if not check_password(pw, row["password"] if row else _DUMMY_HASH) or not row:
        _record_fail(*keys)
        raise HTTPException(401, "Wrong email or password.")
    user = dict(row)
    return _start_session(JSONResponse({"user": _public(user)}), request, user, "email")


def _sb_signup(request, name, email, pw):
    # The confirmation email comes back through /auth/callback, which is already an allowed Redirect URL in
    # Supabase for Google sign in. The callback page then shows the log in page with a confirmation message.
    status, d = _sb("/signup", {"email": email, "password": pw, "data": {"name": name}}, redirect_to=f"{base_url(request)}/auth/callback")
    code, msg = _sb_error(d)
    if status == 200 and d.get("access_token"):  # "Confirm email" is off in Supabase: logged in straight away
        user = _sb_user(d["user"])
        return _start_session(JSONResponse({"user": _public(user)}, status_code=201), request, user, "email", _tokens(d))
    if status == 200 and d.get("id"):
        if d.get("identities") == []:  # Supabase's answer when the email is already registered and confirmed
            raise HTTPException(409, "An account with this email already exists. Log in instead.")
        return JSONResponse({"user": None, "confirm": True,
                             "message": f"Almost done: we sent a confirmation link to {email}. Open it, then log in."}, status_code=201)
    if code in ("user_already_exists", "email_exists"):
        raise HTTPException(409, "An account with this email already exists. Log in instead.")
    if status == 429 or code == "over_email_send_rate_limit":
        raise HTTPException(429, "Too many sign ups right now, so the confirmation email could not be sent. Please try again later.")
    if status < 500 and msg: raise HTTPException(400, msg)
    log.error("Supabase sign up failed: HTTP %s %s %s", status, code, msg)
    raise HTTPException(502, "Could not create the account right now. Please try again.")


def _sb_login(request, email, pw, keys):
    status, d = _sb("/token", {"email": email, "password": pw}, grant_type="password")
    if status == 200 and d.get("user"):
        user = _sb_user(d["user"])
        return _start_session(JSONResponse({"user": _public(user)}), request, user, "email", _tokens(d))
    code, msg = _sb_error(d)
    if code == "email_not_confirmed":
        raise HTTPException(403, "Please confirm your email first: open the link we sent you when you signed up.")
    if status == 429: raise HTTPException(429, "Too many attempts. Please wait a few minutes and try again.")
    if status in (400, 401, 422):
        _record_fail(*keys)
        raise HTTPException(401, "Wrong email or password.")
    log.error("Supabase login failed: HTTP %s %s %s", status, code, msg)
    raise HTTPException(502, "Could not log in right now. Please try again.")


# ---------- forgotten password ----------
@router.post("/api/auth/forgot")
async def forgot_password(request: Request):
    """Ask Supabase to email a link for choosing a new password. The answer is the same whether or not the
    email has an account, so this cannot be used to find out who is registered."""
    if not SUPABASE: raise HTTPException(501, "Password reset needs Supabase, which is not set up on this server.")
    d = await _json_body(request)
    email = str(d.get("email", "")).strip().lower()
    if len(email) > 254 or not EMAIL_RE.match(email): raise HTTPException(400, "Please enter a valid email address.")
    keys = ("forgot:" + email, "ip:forgot:" + _ip(request))
    if _too_many(*keys): raise HTTPException(429, "Too many reset requests. Please wait 15 minutes and try again.")
    _record_fail(*keys)  # every request counts toward the limit
    status, r = _sb("/recover", {"email": email}, redirect_to=f"{base_url(request)}/auth/callback")
    code, msg = _sb_error(r)
    if status == 429 or code == "over_email_send_rate_limit":
        raise HTTPException(429, "Too many emails were sent recently. Please try again in an hour.")
    if status >= 400 and status != 404:
        log.error("Supabase password recovery failed: HTTP %s %s %s", status, code, msg)
        raise HTTPException(502, "The reset email could not be sent right now. Please try again later.")
    return {"ok": True, "message": f"If {email} has an account, a link to choose a new password is on its way. Check your inbox and spam folder."}


@router.post("/api/auth/reset")
async def reset_password(request: Request):
    """Called by /reset-password with the session from the email link and the new password."""
    if not SUPABASE: raise HTTPException(501, "Password reset needs Supabase, which is not set up on this server.")
    d = await _json_body(request)
    token, pw = str(d.get("access_token", "")), str(d.get("password", ""))
    if not token or len(token) > 8192: raise HTTPException(400, "This reset link is incomplete. Please request a new one.")
    if len(pw) < MIN_PW: raise HTTPException(400, f"The password must be at least {MIN_PW} characters long.")
    if len(pw) > MAX_PW: raise HTTPException(400, f"The password can be at most {MAX_PW} characters long.")
    status, u = _sb("/user", {"password": pw}, token=token, method="PUT")
    code, msg = _sb_error(u)
    if status == 401 or code in ("bad_jwt", "session_not_found", "session_expired"):
        raise HTTPException(401, "This reset link has expired. Please request a new one.")
    if code == "same_password": raise HTTPException(400, "The new password must be different from the old one.")
    if status != 200 or not u.get("id"):
        if status < 500 and msg: raise HTTPException(400, msg)
        log.error("Supabase password reset failed: HTTP %s %s %s", status, code, msg)
        raise HTTPException(502, "The password could not be changed right now. Please try again.")
    try: _sb("/logout", {}, token=token, scope="others")  # whoever knew the old password is signed out
    except HTTPException: pass
    rt = str(d.get("refresh_token") or "")[:512] or None
    exp = d.get("expires_at") if isinstance(d.get("expires_at"), int) else 0
    tokens = {"at": token, "rt": rt, "ae": min(exp or 0, int(time.time()) + 3600) or int(time.time()) + 600} if rt else {}
    user = _sb_user(u)
    return _start_session(JSONResponse({"user": _public({**user, "via": "email"})}), request, user, "email", tokens)


@router.post("/api/auth/logout")
def logout(request: Request):
    s = current_user(request) or {}
    if SUPABASE and s.get("at") and s.get("ae", 0) > time.time():
        try: _sb("/logout", {}, token=s["at"], scope="local")  # the stored tokens stop working at Supabase too
        except HTTPException: pass
    resp = JSONResponse({"ok": True})
    end_session(resp, request)
    return resp


# ---------- OAuth (Google) ----------
def _login_error(msg):
    resp = RedirectResponse("/login?" + urllib.parse.urlencode({"error": msg}), status_code=302)
    resp.delete_cookie(STATE_COOKIE, path="/auth")
    return resp


# ---------- Google through Supabase (browser flow) ----------
@router.get("/api/auth/config")
def supabase_config():
    """The public Supabase settings the browser client needs. The publishable key is safe to show."""
    return {"url": SB_URL, "key": SB_KEY} if SUPABASE else {"url": None, "key": None}


@router.post("/api/auth/supabase")
async def supabase_session(request: Request):
    """Called by /auth/callback with the Supabase access token. Supabase confirms who it belongs to and the
    usual login cookie is set, so the rest of the site works the same as for an email login."""
    if not SUPABASE: raise HTTPException(404, "Supabase is not set up on this server.")
    d = await _json_body(request)
    token = str(d.get("access_token", ""))
    if not token or len(token) > 8192: raise HTTPException(400, "The sign in did not return a session. Please try again.")
    try:
        r = requests.get(f"{SB_URL}/auth/v1/user", timeout=15, headers={"apikey": SB_KEY, "Authorization": f"Bearer {token}"})
        u = r.json() if r.ok else {}
    except (requests.RequestException, ValueError):
        log.exception("Supabase Auth could not be reached")
        raise HTTPException(503, "The account service could not be reached. Please try again in a moment.")
    if not isinstance(u, dict) or not u.get("id"):
        raise HTTPException(401, "Your sign in could not be confirmed. Please try again.")
    user = _sb_user(u)
    via = "google" if (u.get("app_metadata") or {}).get("provider") == "google" else "email"
    rt = str(d.get("refresh_token") or "")[:512] or None
    exp = d.get("expires_at") if isinstance(d.get("expires_at"), int) else 0
    tokens = {"at": token, "rt": rt, "ae": min(exp or 0, int(time.time()) + 3600) or int(time.time()) + 600} if rt else {}
    return _start_session(JSONResponse({"user": _public({**user, "via": via})}), request, user, via, tokens)


@router.get("/auth/callback", include_in_schema=False)
def auth_callback_page():
    # Supabase sends the browser here after Google. The page finishes the sign in with frontend/assets/auth.js
    return FileResponse(ROOT / "frontend" / "auth-callback.html", headers={"Cache-Control": "no-cache"})


@router.get("/auth/{provider}")
def oauth_start(provider: str, request: Request, next: str = DEFAULT_NEXT):
    p = PROVIDERS.get(provider)
    if not p: raise HTTPException(404, "Unknown sign in provider")
    client_id, _ = creds(provider)
    if not all(creds(provider)):
        return _login_error(f"Sign in with {p['name']} is not set up on this server yet. Use email and password for now.")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    params = {"client_id": client_id, "redirect_uri": f"{base_url(request)}/auth/{provider}/callback",
              "response_type": "code", "scope": p["scope"], "state": state,
              "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256"}
    if provider == "google": params["prompt"] = "select_account"
    resp = RedirectResponse(p["authorize"] + "?" + urllib.parse.urlencode(params), status_code=302)
    resp.set_cookie(STATE_COOKIE, sign("oauth", {"p": provider, "s": state, "v": verifier, "n": safe_next(next)}, STATE_AGE),
                    max_age=STATE_AGE, httponly=True, samesite="lax", secure=_secure(request), path="/auth")
    return resp


def _profile(provider, code, redirect_uri, verifier):
    """Swap the code for an access token, then read the user's id, name, email and picture."""
    client_id, client_secret = creds(provider)
    r = requests.post(PROVIDERS[provider]["token"], timeout=15, headers={"Accept": "application/json"},
                      data={"client_id": client_id, "client_secret": client_secret, "code": code, "code_verifier": verifier,
                            "redirect_uri": redirect_uri, "grant_type": "authorization_code"})
    tok = r.json() if r.content else {}
    access = tok.get("access_token")
    if not access: raise RuntimeError(f"token exchange failed: HTTP {r.status_code} {tok.get('error')} {tok.get('error_description', '')}")
    auth_h = {"Authorization": f"Bearer {access}"}
    u = requests.get("https://openidconnect.googleapis.com/v1/userinfo", headers=auth_h, timeout=15).json()
    return {"id": str(u["sub"]), "name": u.get("name"), "email": u.get("email"),
            "verified": bool(u.get("email_verified")), "avatar": u.get("picture")}


def _oauth_user(provider, prof):
    """Find or create the account for this provider login. A verified email links to an existing account with that email."""
    email = (prof.get("email") or "").strip().lower() if prof.get("verified") else ""
    avatar = prof.get("avatar") if str(prof.get("avatar") or "").startswith("https://") else None
    name = " ".join(str(prof.get("name") or "").split())[:80] or (email.split("@")[0] if email else f"{PROVIDERS[provider]['name']} user")
    with _db() as con:
        link = con.execute("SELECT user_id FROM oauth_accounts WHERE provider = ? AND subject = ?", (provider, prof["id"])).fetchone()
        if link:
            uid = link["user_id"]
        else:
            row = con.execute("SELECT id, verified FROM users WHERE email = ?", (email,)).fetchone() if email else None
            if row:
                uid = row["id"]
                if not row["verified"]:
                    # The email owner just proved it through the provider. Anyone could have typed this email in the
                    # sign up form, so the old unverified password and name are dropped: they may come from someone else.
                    con.execute("UPDATE users SET password = NULL, name = ?, verified = 1 WHERE id = ?", (name, uid))
            else:
                uid = con.execute("INSERT INTO users (email, name, password, avatar, verified, created) VALUES (?, ?, NULL, ?, ?, ?)",
                                  (email or None, name, avatar, 1 if email else 0, _now())).lastrowid
            con.execute("INSERT INTO oauth_accounts (provider, subject, user_id) VALUES (?, ?, ?)", (provider, prof["id"], uid))
        if avatar: con.execute("UPDATE users SET avatar = ? WHERE id = ?", (avatar, uid))
        return dict(con.execute("SELECT id, name, email, avatar FROM users WHERE id = ?", (uid,)).fetchone())


@router.get("/auth/{provider}/callback")
def oauth_callback(provider: str, request: Request, code: str = "", state: str = "", error: str = ""):
    p = PROVIDERS.get(provider)
    if not p: raise HTTPException(404, "Unknown sign in provider")
    if error:
        code_name = re.sub(r"[^\w-]", "", error)[:40]
        return _login_error("Sign in was cancelled." if error == "access_denied" else f"{p['name']} could not sign you in ({code_name}).")
    saved = unsign(request.cookies.get(STATE_COOKIE, ""), "oauth")
    if not saved or saved.get("p") != provider or not code or not hmac.compare_digest(str(saved.get("s")), state):
        return _login_error("The sign in link expired or was opened in another browser. Please try again.")
    try:
        prof = _profile(provider, code, f"{base_url(request)}/auth/{provider}/callback", saved["v"])
        user = _oauth_user(provider, prof)
    except Exception:
        log.exception("%s sign in failed", p["name"])
        return _login_error(f"Could not sign in with {p['name']}. Please try again.")
    resp = RedirectResponse(safe_next(saved.get("n")), status_code=302)
    resp.delete_cookie(STATE_COOKIE, path="/auth")
    return _start_session(resp, request, user, provider)
