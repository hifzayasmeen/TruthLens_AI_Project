import os, time, uuid, logging, tempfile, threading, ipaddress, socket, urllib.parse
from collections import OrderedDict
from pathlib import Path
import requests
from fastapi import FastAPI, UploadFile, File, HTTPException, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response, JSONResponse
import analyzers as A, report

BASE = Path(__file__).resolve().parent  # paths work no matter which folder the server is started from
log = logging.getLogger("uvicorn.error")
app = FastAPI(title="TruthLens AI")
EXT = {"image": {".jpg", ".jpeg", ".png", ".webp", ".bmp"}, "video": {".mp4", ".avi", ".mov", ".mkv", ".webm"},
       "audio": {".wav", ".mp3", ".flac", ".m4a", ".ogg"}}
MAX_BYTES = int(os.getenv("MAX_UPLOAD_MB", "50")) * 1024 * 1024
MAX_RESULTS, RESULT_TTL = 200, 3600  # keep at most 200 results, each for 1 hour
RESULTS, _lock = OrderedDict(), threading.Lock()  # id -> (created_at, result), oldest first

def save_result(res):
    now = time.time()
    with _lock:
        while RESULTS and (len(RESULTS) >= MAX_RESULTS or now - next(iter(RESULTS.values()))[0] > RESULT_TTL):
            RESULTS.popitem(last=False)
        RESULTS[res["id"]] = (now, res)

def get_result(rid):
    with _lock: item = RESULTS.get(rid)
    return item[1] if item and time.time() - item[0] <= RESULT_TTL else None

@app.middleware("http")
async def limit_body(request: Request, call_next):  # reject oversized uploads before they are received
    cl = request.headers.get("content-length", "")
    if cl.isdigit() and int(cl) > MAX_BYTES + 1024 * 1024:  # +1MB for multipart overhead
        return JSONResponse({"detail": f"File too large ({MAX_BYTES // 2**20}MB max)"}, status_code=413)
    return await call_next(request)

def rm(p):  # safe delete (Windows can keep files locked for a moment)
    for _ in range(5):
        try: os.remove(p); return
        except PermissionError: time.sleep(.3)
        except OSError: return

def run(path, name):
    ext = os.path.splitext(name)[1].lower()
    kind = next((k for k, v in EXT.items() if ext in v), None)
    if not kind: raise HTTPException(400, "Unsupported file type")
    try: res = getattr(A, "analyze_" + kind)(path)
    except Exception:
        log.exception("Analysis failed for %s", name)  # details stay in the server console
        raise HTTPException(422, "Could not analyze this file. It may be corrupted or in an unsupported format.")
    s = res.pop("score"); res.update(kind=kind, filename=name, fake=round(s, 1),
        verdict="Likely FAKE" if s >= 60 else "Suspicious" if s >= 40 else "Likely REAL", id=uuid.uuid4().hex)
    save_result(res); return res

@app.post("/api/analyze")
async def analyze(file: UploadFile = File(...)):
    size = 0
    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(file.filename)[1]) as t:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_BYTES: break
            t.write(chunk)
    try:
        if size > MAX_BYTES: raise HTTPException(413, f"File too large ({MAX_BYTES // 2**20}MB max)")
        return await run_in_threadpool(run, t.name, file.filename)  # heavy work off the event loop
    finally: await run_in_threadpool(rm, t.name)

def check_host(url):
    """Allow only http(s) URLs whose host resolves to public (global) IP addresses."""
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname: raise HTTPException(400, "Invalid URL")
    try: infos = socket.getaddrinfo(u.hostname, None)
    except (OSError, UnicodeError): raise HTTPException(400, "Could not resolve the link's host")
    for i in infos:
        ip = ipaddress.ip_address(i[4][0])
        if getattr(ip, "ipv4_mapped", None): ip = ip.ipv4_mapped
        if not ip.is_global: raise HTTPException(400, "Private addresses are blocked")
    return u

def download(url, ext):
    """Direct media download; every redirect hop is re-checked so it cannot reach internal hosts."""
    for _ in range(5):
        check_host(url)
        r = requests.get(url, stream=True, timeout=15, allow_redirects=False)
        if not r.is_redirect: break
        url = urllib.parse.urljoin(url, r.headers["location"]); r.close()
    else: raise HTTPException(400, "Too many redirects")
    size = 0
    with r, tempfile.NamedTemporaryFile(delete=False, suffix=ext) as t:
        for chunk in r.iter_content(1024 * 1024):
            size += len(chunk)
            if size > MAX_BYTES: break
            t.write(chunk)
    if size > MAX_BYTES: rm(t.name); raise HTTPException(400, f"File too large ({MAX_BYTES // 2**20}MB max)")
    return t.name

def social(url):
    import yt_dlp
    d = tempfile.mkdtemp()
    o = {"outtmpl": d + "/%(id)s.%(ext)s", "format": "best[height<=480]/bv*[height<=480]/bv*/best/worst", "no_color": True,
         "quiet": True, "noplaylist": True, "socket_timeout": 20, "match_filter": yt_dlp.utils.match_filter_func("duration < 300"),
         "allowed_extractors": ["default", "-generic"]}  # site extractors only; the generic one would fetch any URL
    try:
        with yt_dlp.YoutubeDL(o) as y: y.download([url])
    except BaseException as e:
        log.warning("yt-dlp failed for %s: %s", url, e)
        raise HTTPException(400, "Could not download this link (unsupported site, or YouTube may be blocking it). Download the video and upload the file instead.")
    fs = os.listdir(d)
    if not fs: raise HTTPException(400, "Video skipped (longer than 5 minutes or blocked). Please upload a short clip file instead.")
    return d + "/" + fs[0], fs[0]

@app.post("/api/analyze-url")
def analyze_url(url: str = Form(...)):
    try:
        u = check_host(url)
        ext = os.path.splitext(u.path)[1].lower()
        if any(ext in v for v in EXT.values()):  # direct media link
            path, name = download(url, ext), os.path.basename(u.path)
        else: path, name = social(url)  # YouTube / Instagram / X / TikTok ... via yt-dlp
    except HTTPException: raise
    except Exception:
        log.exception("Download failed for %s", url)
        raise HTTPException(400, "Download failed. Check the link, or download the file and upload it instead.")
    try: return run(path, name)
    finally: rm(path)

@app.get("/api/report/{rid}")
def get_report(rid: str):
    res = get_result(rid)
    if res is None: raise HTTPException(404, "Result not found (reports expire after 1 hour)")
    return Response(report.build(res), media_type="application/pdf",
                    headers={"Content-Disposition": "attachment; filename=truthlens_report.pdf"})

@app.get("/")
def home(): return FileResponse(BASE / "frontend" / "index.html")

@app.exception_handler(Exception)
async def _err(request, exc):
    log.error("Unhandled error on %s", request.url.path, exc_info=exc)
    return JSONResponse({"detail": "Internal server error. Check the server console for details."}, status_code=500)

@app.get("/api/health")
def health(): return {"ok": True}