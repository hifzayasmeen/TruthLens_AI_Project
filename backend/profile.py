"""Profile settings and analysis history for logged in users, stored in Supabase.

Every call to Supabase carries the user's own access token, so the row level security rules in
supabase/schema.sql decide what each user can read or delete: nobody can reach another user's history.
"""
import io, json, logging, time
from collections import Counter
from datetime import datetime, timezone
import requests
from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from PIL import ImageOps
import auth, analyzers

log = logging.getLogger("uvicorn.error")
router = APIRouter()
TABLE = "analyses"
LIST_FIELDS = "result_id,kind,name,verdict,level,fake,created_at"
HISTORY_LIMIT = 200
NOT_SET_UP = "History is not set up yet. Run supabase/schema.sql once in the Supabase SQL Editor."
RERUN_SQL = "This feature is not set up yet. Run the latest supabase/schema.sql once more in the Supabase SQL Editor."
AVATAR_BUCKET, AVATAR_SIZE, AVATAR_MAX_BYTES = "avatars", 256, 8 * 1024 * 1024


def _rest(request, method, token, params=None, body=None, prefer=None, path=TABLE):
    """Call the Supabase Data API as the user. Returns the requests response."""
    headers = {"apikey": auth.SB_KEY, "Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    if prefer: headers["Prefer"] = prefer
    try:
        r = requests.request(method, f"{auth.SB_URL}/rest/v1/{path}", params=params, json=body, headers=headers, timeout=15)
    except requests.RequestException:
        log.exception("Supabase could not be reached")
        raise HTTPException(503, "The history service could not be reached. Please try again in a moment.")
    if r.status_code == 404 or (r.status_code >= 400 and "PGRST205" in r.text):
        raise HTTPException(503, NOT_SET_UP)
    if r.status_code == 401: raise auth.session_ended(request)
    if r.status_code >= 400:
        log.error("Supabase history request failed: HTTP %s %s", r.status_code, r.text[:300])
        raise HTTPException(502, "The history service did not accept the request. Please try again.")
    return r


def _clean_id(result_id):
    rid = str(result_id or "")
    if not rid.isalnum() or len(rid) > 64: raise HTTPException(400, "Unknown result.")
    return rid


# ---------- history ----------
def record(request: Request, response: Response, res: dict) -> bool:
    """Save a finished check to the logged in user's history. Visitors and failures are skipped quietly,
    so the check itself always reaches the user."""
    if not auth.SUPABASE or not auth.current_user(request): return False
    try:
        token = auth.sb_access(request, response)
        # The heatmap image is left out to keep the table small. A reopened result shows everything else.
        data = jsonable_encoder({k: v for k, v in res.items() if k not in ("heatmap", "saved")})
        _rest(request, "POST", token, params={"on_conflict": "user_id,result_id"}, prefer="resolution=ignore-duplicates,return=minimal",
              body={"result_id": res["id"], "kind": res["kind"], "name": str(res.get("filename") or "Untitled")[:200],
                    "verdict": res.get("verdict"), "level": res.get("level"), "fake": res.get("fake"), "result": data})
        return True
    except HTTPException as e:
        log.warning("History not saved: %s", e.detail)
        return False


@router.get("/api/history")
def list_history(request: Request, response: Response):
    token = auth.sb_access(request, response)
    r = _rest(request, "GET", token, params={"select": LIST_FIELDS, "order": "created_at.desc", "limit": str(HISTORY_LIMIT)})
    return {"items": r.json()}


@router.get("/api/history/{result_id}")
def get_history(result_id: str, request: Request, response: Response):
    token = auth.sb_access(request, response)
    r = _rest(request, "GET", token, params={"select": "result", "result_id": f"eq.{_clean_id(result_id)}", "limit": "1"})
    rows = r.json()
    if not rows: raise HTTPException(404, "This result is not in your history.")
    return rows[0]["result"]


@router.delete("/api/history/{result_id}")
def delete_history(result_id: str, request: Request, response: Response):
    token = auth.sb_access(request, response)
    _rest(request, "DELETE", token, params={"result_id": f"eq.{_clean_id(result_id)}"}, prefer="return=minimal")
    return {"ok": True}


@router.delete("/api/history")
def clear_history(request: Request, response: Response):
    token = auth.sb_access(request, response)
    user_id = auth.current_user(request)["id"]
    _rest(request, "DELETE", token, params={"user_id": f"eq.{user_id}"}, prefer="return=minimal")
    return {"ok": True}


# ---------- profile ----------
def _user_update(request, token, body):
    status, d = auth._sb("/user", body, token=token, method="PUT")
    code, msg = auth._sb_error(d)
    if status == 200: return d
    if status == 401: raise auth.session_ended(request)
    if code == "same_password": raise HTTPException(400, "The new password must be different from the current one.")
    if code == "weak_password" or status == 422: raise HTTPException(400, msg or "Please choose a stronger password.")
    if code == "reauthentication_needed": raise HTTPException(400, "Please log out and log in again, then change your password.")
    log.error("Supabase profile update failed: HTTP %s %s %s", status, code, msg)
    raise HTTPException(502, "Could not save your changes right now. Please try again.")


@router.patch("/api/profile")
async def update_profile(request: Request, response: Response):
    d = await auth._json_body(request)
    name = " ".join(str(d.get("name", "")).split())[:80]
    if not name: raise HTTPException(400, "Please enter your name.")
    token = auth.sb_access(request, response)
    _user_update(request, token, {"data": {"display_name": name}})
    auth.update_session(response, request, name=name)
    return {"user": auth._public({**auth.current_user(request), "name": name})}


@router.post("/api/profile/password")
async def change_password(request: Request, response: Response):
    d = await auth._json_body(request)
    s = auth.current_user(request)
    if not s: raise HTTPException(401, "Please log in first.")
    if s.get("via") != "email" or not s.get("email"):
        raise HTTPException(400, "You sign in with Google, so your password is managed by Google.")
    current, new = str(d.get("current_password", ""))[:auth.MAX_PW], str(d.get("new_password", ""))
    if not current: raise HTTPException(400, "Please enter your current password.")
    if len(new) < auth.MIN_PW: raise HTTPException(400, f"The new password must be at least {auth.MIN_PW} characters long.")
    if len(new) > auth.MAX_PW: raise HTTPException(400, f"The new password can be at most {auth.MAX_PW} characters long.")
    auth.sb_access(request, response)  # makes sure the stored session still works before anything changes
    keys = ("pw:" + s["id"], "ip:" + auth._ip(request))
    if auth._too_many(*keys): raise HTTPException(429, "Too many failed attempts. Please wait 15 minutes and try again.")
    # Check the current password. This also gives a fresh session, which Supabase wants for a password change.
    status, fresh = auth._sb("/token", {"email": s["email"], "password": current}, grant_type="password")
    if status != 200 or not fresh.get("access_token"):
        auth._record_fail(*keys)
        raise HTTPException(400, "Your current password is not correct.")
    _user_update(request, fresh["access_token"], {"password": new})
    # Sign out every other device that used the old password. This browser keeps the fresh session.
    try: auth._sb("/logout", {}, token=fresh["access_token"], scope="others")
    except HTTPException: pass
    auth.update_session(response, request, **auth._tokens(fresh))
    return {"ok": True}


# ---------- account overview ----------
@router.get("/api/profile")
def get_profile(request: Request, response: Response):
    """Account details from Supabase and a summary of the saved history."""
    token = auth.sb_access(request, response)
    status, u = auth._sb("/user", None, token=token, method="GET")
    if status == 401: raise auth.session_ended(request)
    if status != 200: raise HTTPException(502, "Your account details could not be loaded. Please try again.")
    stats = {"total": 0, "real": 0, "mixed": 0, "fake": 0, "kinds": {}}
    try:
        rows = _rest(request, "GET", token, params={"select": "level,kind", "limit": "5000"}).json()
        levels, kinds = Counter(r.get("level") for r in rows), Counter(r.get("kind") for r in rows)
        stats = {"total": len(rows), "real": levels["real"], "mixed": levels["mixed"], "fake": levels["fake"], "kinds": dict(kinds)}
    except HTTPException as e:
        if e.status_code == 401: raise
        stats["error"] = e.detail
    s = auth.current_user(request)
    providers = (u.get("app_metadata") or {}).get("providers") or [(u.get("app_metadata") or {}).get("provider") or "email"]
    return {"user": auth._public(s), "created_at": u.get("created_at"), "last_sign_in_at": u.get("last_sign_in_at"),
            "providers": providers, "has_custom_avatar": bool((u.get("user_metadata") or {}).get("avatar_custom") not in (None, "", "none")),
            "stats": stats}


# ---------- profile photo ----------
def _storage(request, method, token, path, data=None, headers=None):
    h = {"apikey": auth.SB_KEY, "Authorization": f"Bearer {token}", **(headers or {})}
    try:
        r = requests.request(method, f"{auth.SB_URL}/storage/v1/object/{path}", data=data, headers=h, timeout=20)
    except requests.RequestException:
        log.exception("Supabase Storage could not be reached")
        raise HTTPException(503, "The photo service could not be reached. Please try again in a moment.")
    if r.status_code == 401: raise auth.session_ended(request)
    return r


def _avatar_path(user_id): return f"{AVATAR_BUCKET}/{user_id}/avatar.jpg"


@router.post("/api/profile/avatar")
async def upload_avatar(request: Request, response: Response, file: UploadFile = File(...)):
    """Square 256 px JPEG in the public avatars bucket, in a folder only this user may write to."""
    raw = await file.read(AVATAR_MAX_BYTES + 1)
    if not raw: raise HTTPException(400, "The file is empty.")
    if len(raw) > AVATAR_MAX_BYTES: raise HTTPException(413, f"The photo can be at most {AVATAR_MAX_BYTES // 2**20} MB.")
    return await run_in_threadpool(_save_avatar, request, response, raw)  # image work off the event loop


def _save_avatar(request, response, raw):
    token = auth.sb_access(request, response)
    tmp = io.BytesIO(raw)
    try:
        img = analyzers.open_image(tmp)  # same checks as an analysed image: real image, sane size
    except analyzers.InputError as e:
        raise HTTPException(400, str(e))
    img = ImageOps.exif_transpose(img).convert("RGB")
    img = ImageOps.fit(img, (AVATAR_SIZE, AVATAR_SIZE))  # centre crop to a square
    out = io.BytesIO(); img.save(out, "JPEG", quality=86, optimize=True)
    uid = auth.current_user(request)["id"]
    r = _storage(request, "POST", token, _avatar_path(uid), data=out.getvalue(),
                 headers={"Content-Type": "image/jpeg", "x-upsert": "true", "cache-control": "3600"})
    if r.status_code >= 400:
        if "Bucket not found" in r.text or "row-level security" in r.text or r.status_code == 403:
            raise HTTPException(503, RERUN_SQL)
        log.error("Avatar upload failed: HTTP %s %s", r.status_code, r.text[:300])
        raise HTTPException(502, "The photo could not be saved. Please try again.")
    url = f"{auth.SB_URL}/storage/v1/object/public/{_avatar_path(uid)}?v={int(time.time())}"  # v makes browsers fetch the new photo
    _update_meta(request, response, token, {"avatar_custom": url}, avatar=url)
    return {"user": auth._public(auth.current_user(request))}


@router.delete("/api/profile/avatar")
def remove_avatar(request: Request, response: Response):
    token = auth.sb_access(request, response)
    r = _storage(request, "DELETE", token, _avatar_path(auth.current_user(request)["id"]))
    if r.status_code >= 400 and r.status_code not in (400, 404):  # 400 and 404 mean there was no uploaded photo
        log.error("Avatar delete failed: HTTP %s %s", r.status_code, r.text[:300])
        raise HTTPException(502, "The photo could not be removed. Please try again.")
    _update_meta(request, response, token, {"avatar_custom": "none"}, avatar=None)
    return {"user": auth._public(auth.current_user(request))}


def _update_meta(request, response, token, data, **session_changes):
    _user_update(request, token, {"data": data})
    auth.update_session(response, request, **session_changes)


# ---------- privacy and account ----------
@router.get("/api/profile/export")
def export_data(request: Request, response: Response):
    """Everything stored about the user, as one JSON file to download."""
    token = auth.sb_access(request, response)
    status, u = auth._sb("/user", None, token=token, method="GET")
    if status != 200: raise HTTPException(502, "Your account details could not be loaded. Please try again.")
    rows = _rest(request, "GET", token, params={"select": "*", "order": "created_at.desc", "limit": "5000"}).json()
    data = {"exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "account": {k: u.get(k) for k in ("id", "email", "created_at", "last_sign_in_at", "user_metadata", "app_metadata")},
            "history": rows}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    out = Response(json.dumps(data, indent=2, ensure_ascii=False), media_type="application/json",
                   headers={"Content-Disposition": f'attachment; filename="truthlens_my_data_{stamp}.json"'})
    for c in response.headers.getlist("set-cookie"): out.headers.append("set-cookie", c)  # keep a renewed login
    return out


@router.post("/api/profile/signout-all")
def sign_out_everywhere(request: Request, response: Response):
    token = auth.sb_access(request, response)
    status, d = auth._sb("/logout", {}, token=token, scope="global")
    if status >= 400 and status != 401:
        log.error("Global sign out failed: HTTP %s %s", status, auth._sb_error(d))
        raise HTTPException(502, "Could not sign out your other devices. Please try again.")
    auth.end_session(response, request)
    return {"ok": True}


@router.post("/api/profile/delete")
async def delete_account(request: Request, response: Response):
    d = await auth._json_body(request)
    if str(d.get("confirm", "")).strip().upper() != "DELETE":
        raise HTTPException(400, "Type DELETE to confirm that the account should be removed.")
    return await run_in_threadpool(_delete_account, request, response)


def _delete_account(request, response):
    token = auth.sb_access(request, response)
    uid = auth.current_user(request)["id"]
    _storage(request, "DELETE", token, _avatar_path(uid))  # a photo may not exist: any answer is fine here
    try:
        _rest(request, "POST", token, body={}, path="rpc/delete_my_account")
    except HTTPException as e:
        if e.status_code == 503: raise HTTPException(503, RERUN_SQL)  # the function is missing
        raise
    auth.end_session(response, request)
    return {"ok": True}
