"""Accounts: sign up and log in with email and password, or with Google / GitHub through OAuth 2.0.

- Users are stored in a SQLite file (DATABASE_PATH, default data/truthlens.db).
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
from fastapi.responses import JSONResponse, RedirectResponse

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
    "github": {"name": "GitHub", "scope": "read:user user:email",
               "authorize": "https://github.com/login/oauth/authorize",
               "token": "https://github.com/login/oauth/access_token"},
}
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
MIN_PW, MAX_PW = 8, 256
router = APIRouter()


def creds(provider):
    p = provider.upper()
    return os.getenv(f"{p}_CLIENT_ID", "").strip(), os.getenv(f"{p}_CLIENT_SECRET", "").strip()


def enabled(provider): return all(creds(provider))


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
                            password TEXT,                          -- NULL for accounts that only use Google / GitHub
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


def _start_session(resp, request, user, via):
    data = {"id": user["id"], "name": user["name"], "email": user["email"], "avatar": user["avatar"], "via": via}
    resp.set_cookie(SESSION_COOKIE, sign("session", data, SESSION_AGE), max_age=SESSION_AGE, httponly=True,
                    samesite="lax", secure=_secure(request), path="/")
    return resp


def current_user(request):
    """The logged in user as a dict, or None. Use it in any route that should know who is calling."""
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
    pw_hash = hash_password(pw)
    with _db() as con:
        row = con.execute("SELECT password FROM users WHERE email = ?", (email,)).fetchone()
        if row:
            raise HTTPException(409, "An account with this email already exists. Log in instead." if row["password"] else
                                "This email already has an account that signs in with Google or GitHub. Use that button to log in.")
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
    with _db() as con:
        row = con.execute("SELECT id, name, email, avatar, password FROM users WHERE email = ?", (email,)).fetchone()
    if row and not row["password"]:
        raise HTTPException(400, "This account signs in with Google or GitHub. Use one of the buttons above.")
    if not check_password(pw, row["password"] if row else _DUMMY_HASH) or not row:
        _record_fail(*keys)
        raise HTTPException(401, "Wrong email or password.")
    user = dict(row)
    return _start_session(JSONResponse({"user": _public(user)}), request, user, "email")


@router.post("/api/auth/logout")
def logout(request: Request):
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=_secure(request))
    return resp


# ---------- OAuth (Google, GitHub) ----------
def _login_error(msg):
    resp = RedirectResponse("/login?" + urllib.parse.urlencode({"error": msg}), status_code=302)
    resp.delete_cookie(STATE_COOKIE, path="/auth")
    return resp


@router.get("/auth/{provider}")
def oauth_start(provider: str, request: Request, next: str = DEFAULT_NEXT):
    p = PROVIDERS.get(provider)
    if not p: raise HTTPException(404, "Unknown sign in provider")
    client_id, _ = creds(provider)
    if not enabled(provider):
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
    if provider == "google":
        u = requests.get("https://openidconnect.googleapis.com/v1/userinfo", headers=auth_h, timeout=15).json()
        return {"id": str(u["sub"]), "name": u.get("name"), "email": u.get("email"),
                "verified": bool(u.get("email_verified")), "avatar": u.get("picture")}
    gh = {**auth_h, "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    u = requests.get("https://api.github.com/user", headers=gh, timeout=15).json()
    emails = requests.get("https://api.github.com/user/emails", headers=gh, timeout=15).json()
    emails = [e for e in emails if isinstance(e, dict) and e.get("verified")] if isinstance(emails, list) else []
    best = next((e for e in emails if e.get("primary")), emails[0] if emails else None)
    return {"id": str(u["id"]), "name": u.get("name") or u.get("login"), "email": best and best["email"],
            "verified": bool(best), "avatar": u.get("avatar_url")}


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
