"""Profile settings and analysis history for logged in users, stored in Supabase.

Every call to Supabase carries the user's own access token, so the row level security rules in
supabase/schema.sql decide what each user can read or delete: nobody can reach another user's history.
"""
import logging
import requests
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
import auth

log = logging.getLogger("uvicorn.error")
router = APIRouter()
TABLE = "analyses"
LIST_FIELDS = "result_id,kind,name,verdict,level,fake,created_at"
HISTORY_LIMIT = 200
NOT_SET_UP = "History is not set up yet. Run supabase/schema.sql once in the Supabase SQL Editor."


def _rest(request, method, token, params=None, body=None, prefer=None):
    """Call the Supabase Data API as the user. Returns the requests response."""
    headers = {"apikey": auth.SB_KEY, "Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    if prefer: headers["Prefer"] = prefer
    try:
        r = requests.request(method, f"{auth.SB_URL}/rest/v1/{TABLE}", params=params, json=body, headers=headers, timeout=15)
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
