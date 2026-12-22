import os, re, sys, time, uuid, shutil, hashlib, logging, mimetypes, tempfile, threading, ipaddress, socket, urllib.parse
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
import requests
from fastapi import FastAPI, UploadFile, File, HTTPException, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, Response, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

BASE = Path(__file__).resolve().parent  # backend/
ROOT = BASE.parent                      # repository root; paths work no matter where the server is started
sys.path.insert(0, str(BASE))           # lets `uvicorn backend.main:app` import the sibling modules below
import auth  # noqa: E402  (first: it also reads the optional .env file)
import analyzers as A, report, profile  # noqa: E402

FRONT = ROOT / "frontend"
log = logging.getLogger("uvicorn.error")
app = FastAPI(title="TruthLens AI")
app.mount("/assets", StaticFiles(directory=FRONT / "assets"), name="assets")
app.include_router(auth.router)  # /login and /signup APIs, Google sign in
app.include_router(profile.router)  # profile settings and each user's saved history


@app.exception_handler(RequestValidationError)
async def bad_request(request: Request, exc: RequestValidationError):
    """A missing or wrong form field, as one readable sentence instead of FastAPI's list."""
    fields = sorted({str(e["loc"][-1]) for e in exc.errors() if e.get("loc")})
    return JSONResponse({"detail": "Missing or invalid field: " + ", ".join(fields) if fields else "Invalid request."}, status_code=422)


@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception):
    """Any bug that escapes a route still answers in JSON, and the traceback goes to the server log."""
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse({"detail": "Something went wrong on the server. Please try again."}, status_code=500)

# Vercel sets VERCEL=1. Its functions accept request bodies up to 4.5 MB, so uploads are capped at 4 MB there.
ON_VERCEL = bool(os.getenv("VERCEL"))
MAX_BYTES = int(os.getenv("MAX_UPLOAD_MB", "4" if ON_VERCEL else "50")) * 1024 * 1024
MAX_RESULTS, RESULT_TTL = 200, 3600  # keep at most 200 results, each for 1 hour
RESULTS, _lock = OrderedDict(), threading.Lock()  # id -> (created_at, result), oldest first
KNOWN_EXT = set().union(*A.FORMATS.values())
UA = {"User-Agent": "Mozilla/5.0 (compatible; TruthLens/1.0)"}
SOCIAL = ("youtube.com", "youtu.be", "instagram.com", "tiktok.com", "x.com", "twitter.com", "facebook.com", "fb.watch",
          "vimeo.com", "dailymotion.com", "reddit.com", "twitch.tv", "streamable.com", "threads.net")
VERDICTS = {"media": ("Likely fake", "Suspicious", "Likely real"),
            "writing": ("Likely AI generated", "Mixed signals", "Likely human written")}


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
        return JSONResponse({"detail": f"File too large ({MAX_BYTES // 2**20} MB max)"}, status_code=413)
    return await call_next(request)


def rm(p):  # safe delete (Windows can keep files locked for a moment)
    for _ in range(5):
        try: os.remove(p); return
        except PermissionError: time.sleep(.3)
        except OSError: return


def human_size(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB": return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
    return h.hexdigest()


def finish(res, kind, name, t0, digest, size):
    """Turn an analyzer result into the API response and store it for reports."""
    s = max(0.0, min(100.0, float(res.pop("score"))))
    kind = res.pop("kind", kind)
    labels = VERDICTS["writing" if kind in ("text", "code") else "media"]
    level = "fake" if s >= 60 else "mixed" if s >= 40 else "real"
    meta = {"File": name, "Type": kind.capitalize(), "Size": human_size(size), "SHA-256": digest, **res.pop("metadata", {})}
    res.update(id=uuid.uuid4().hex, kind=kind, filename=name, fake=round(s, 1), level=level,
               verdict=labels[("fake", "mixed", "real").index(level)], metadata=meta,
               elapsed=round(time.time() - t0, 1), created=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    save_result(res); return res


def kind_of(path, name):
    ext = os.path.splitext(name)[1].lower()
    return next((k for k, v in A.FORMATS.items() if ext in v), None) or A.sniff(path)


def run(path, name):
    kind = kind_of(path, name)
    if not kind: raise HTTPException(400, "Unsupported file type. Upload an image, video, audio clip, document or source code file.")
    t0 = time.time()
    try: res = A.ANALYZERS[kind](path, name)
    except A.InputError as e: raise HTTPException(400, str(e))
    except MemoryError:
        log.exception("Out of memory while analysing %s", name)
        raise HTTPException(413, "This file is too large to analyse on this server. Try a smaller or shorter file.")
    except Exception:
        # Unreadable files are reported by the analyzers as InputError, so anything here is a server side fault
        log.exception("Analysis failed for %s", name)
        raise HTTPException(500, "The analysis failed on the server. Please try again or use another file.")
    return finish(res, kind, name, t0, sha256_file(path), os.path.getsize(path))


def run_text(text, mode, name):
    t0 = time.time()
    try: res = A.analyze_text_str(text, mode, name)
    except A.InputError as e: raise HTTPException(400, str(e))
    data = text.encode("utf-8", "replace")
    return finish(res, "text", name or ("Pasted code" if res["kind"] == "code" else "Pasted text"), t0,
                  hashlib.sha256(data).hexdigest(), len(data))


def saved(request, response, res):
    """Add the check to the user's history when someone is logged in. `saved` tells the page if it worked."""
    res["saved"] = profile.record(request, response, res)
    return res


@app.post("/api/analyze")
async def analyze(request: Request, response: Response, file: UploadFile = File(...)):
    size, name = 0, os.path.basename(file.filename or "upload")
    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(name)[1][:10]) as t:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_BYTES: break
            t.write(chunk)
    try:
        if size > MAX_BYTES: raise HTTPException(413, f"File too large ({MAX_BYTES // 2**20} MB max)")
        if size == 0: raise HTTPException(400, "The file is empty.")
        res = await run_in_threadpool(run, t.name, name)  # heavy work off the event loop
    finally: await run_in_threadpool(rm, t.name)
    return await run_in_threadpool(saved, request, response, res)


@app.post("/api/analyze-text")
def analyze_text(request: Request, response: Response, text: str = Form(...), mode: str = Form("auto")):
    if len(text) > A.MAX_TEXT: raise HTTPException(413, f"Text is too long ({A.MAX_TEXT:,} characters max)")
    return saved(request, response, run_text(text, mode if mode in ("auto", "text", "code") else "auto", ""))


def check_host(url):
    """Allow only http(s) URLs whose host resolves to public (global) IP addresses."""
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname: raise HTTPException(400, "Invalid URL")
    try: infos = socket.getaddrinfo(u.hostname, None)
    except (OSError, UnicodeError): raise HTTPException(400, "Could not resolve the link's host")
    for i in infos:
        ip = ipaddress.ip_address(i[4][0].split("%")[0])  # drop an IPv6 zone such as %eth0
        if getattr(ip, "ipv4_mapped", None): ip = ip.ipv4_mapped
        if not ip.is_global: raise HTTPException(400, "Private addresses are blocked")
    return u


def fetch(url):
    """GET a URL; every redirect hop is re-checked so it cannot reach internal hosts."""
    for _ in range(5):
        check_host(url)
        r = requests.get(url, stream=True, timeout=15, allow_redirects=False, headers=UA)
        if not r.is_redirect: break
        url = urllib.parse.urljoin(url, r.headers["location"]); r.close()
    else: raise HTTPException(400, "Too many redirects")
    if r.status_code >= 400:
        r.close(); raise HTTPException(400, f"The link returned an error (HTTP {r.status_code}).")
    return r


def save_stream(r, ext):
    size = 0
    with r, tempfile.NamedTemporaryFile(delete=False, suffix=ext) as t:
        for chunk in r.iter_content(1024 * 1024):
            size += len(chunk)
            if size > MAX_BYTES: break
            t.write(chunk)
    if size > MAX_BYTES: rm(t.name); raise HTTPException(400, f"File too large ({MAX_BYTES // 2**20} MB max)")
    return t.name


def page_text(r):
    raw = b""
    with r:
        for chunk in r.iter_content(1 << 16):
            raw += chunk
            if len(raw) > 3 << 20: break
    return A.html_to_text(raw.decode(r.encoding or "utf-8", errors="replace"))


def social(url):
    import yt_dlp
    d = tempfile.mkdtemp()
    o = {"outtmpl": d + "/%(id)s.%(ext)s", "format": "best[height<=480]/bv*[height<=480]/bv*/best/worst", "no_color": True,
         "quiet": True, "noplaylist": True, "socket_timeout": 20, "match_filter": yt_dlp.utils.match_filter_func("duration < 300"),
         "allowed_extractors": ["default", "-generic"]}  # site extractors only; the generic one would fetch any URL
    try:
        with yt_dlp.YoutubeDL(o) as y: y.download([url])
    except BaseException as e:
        shutil.rmtree(d, ignore_errors=True); log.warning("yt-dlp failed for %s: %s", url, e)
        raise HTTPException(400, "Could not download this link (unsupported site, or the site is blocking downloads). Download the video and upload the file instead.")
    fs = os.listdir(d)
    if not fs:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, "Video skipped (longer than 5 minutes or blocked). Please upload a short clip file instead.")
    return os.path.join(d, fs[0]), fs[0], d


def is_social(host):
    host = host.lower()
    return any(host == d or host.endswith("." + d) for d in SOCIAL)


@app.post("/api/analyze-url")
def analyze_url(request: Request, response: Response, url: str = Form(...)):
    return saved(request, response, check_url(url))


def check_url(url):
    url = url.strip()
    if not url: raise HTTPException(400, "Please paste a link.")
    if re.match(r"(?i)^[a-z][a-z0-9+.\-]*:(?!\d)", url) and not re.match(r"(?i)^https?://", url):
        raise HTTPException(400, "Only http and https links can be checked.")
    if not re.match(r"(?i)^https?://", url): url = "https://" + url
    u = check_host(url)
    ext = os.path.splitext(u.path)[1].lower()
    name = urllib.parse.unquote(os.path.basename(u.path)) or u.hostname
    path = tmpdir = None
    try:
        if is_social(u.hostname) and ext not in KNOWN_EXT:
            path, name, tmpdir = social(url)  # YouTube / Instagram / X / TikTok ... via yt-dlp
        else:
            r = fetch(url)
            ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
            if ext in KNOWN_EXT:
                path = save_stream(r, ext)
            elif ctype.startswith(("image/", "video/", "audio/")) or ctype in ("application/pdf", "text/plain"):
                e = {"image/jpeg": ".jpg", "audio/mpeg": ".mp3", "video/quicktime": ".mov"}.get(ctype) or mimetypes.guess_extension(ctype) or ""
                path = save_stream(r, e); name = name if os.path.splitext(name)[1] else name + e
            elif ctype in ("text/html", "application/xhtml+xml"):
                text = page_text(r)
                res = run_text(text, "text", (u.hostname + u.path)[:90])
                res["findings"].insert(0, "Analysed the written text of the web page. To check a photo or video on the page, open it and paste its own link")
                return res
            else:
                r.close(); path, name, tmpdir = social(url)
    except HTTPException: raise
    except requests.Timeout:
        raise HTTPException(504, "The link took too long to respond. Try again later or upload the file instead.")
    except requests.RequestException as e:
        log.warning("Download failed for %s: %s", url, e)
        raise HTTPException(502, "The link could not be downloaded. Check the link, or download the file and upload it instead.")
    except Exception:
        log.exception("Download failed for %s", url)
        raise HTTPException(500, "Download failed on the server. Download the file and upload it instead.")
    try: return run(path, name)
    finally:
        rm(path)
        if tmpdir: shutil.rmtree(tmpdir, ignore_errors=True)


@app.get("/api/result/{rid}")
def result(rid: str):
    res = get_result(rid)
    if res is None: raise HTTPException(404, "This result has expired. Results are kept for 1 hour while the server is running.")
    return res


def pdf_response(res):
    stem = re.sub(r"[^\w.-]+", "_", os.path.splitext(str(res["filename"]))[0])[:40] or "result"
    return Response(report.build(res), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="truthlens_{stem}.pdf"'})


@app.get("/api/report/{rid}")
def get_report(rid: str):
    res = get_result(rid)
    if res is None: raise HTTPException(404, "Result not found (reports expire after 1 hour)")
    return pdf_response(res)


@app.post("/api/report")
async def post_report(request: Request):
    """Build the PDF from a result the browser already has. Used when this server no longer holds the result,
    for example on Vercel, where each request can reach a different server instance."""
    try:
        res = await request.json()
    except Exception:
        raise HTTPException(400, "Invalid result data")
    need = ("kind", "filename", "fake", "verdict", "level", "signals", "findings", "metadata")
    if not isinstance(res, dict) or any(k not in res for k in need):
        raise HTTPException(400, "Invalid result data")
    try:
        return await run_in_threadpool(pdf_response, res)
    except (KeyError, TypeError, ValueError, AttributeError, OSError) as e:  # fields of the wrong shape sent by the browser
        log.warning("Report from posted result failed: %r", e)
        raise HTTPException(400, "Could not build a report from this result")


@app.get("/api/status")
def status():
    return {"max_upload_mb": MAX_BYTES // 2**20, "max_text": A.MAX_TEXT,
            "formats": {k: sorted(v) for k, v in A.FORMATS.items()}, "models": A.model_status()}


@app.get("/api/health")
def health(): return {"ok": True}


def page(fname):
    # no-cache: the browser always asks for the latest page, so new links and styles show after an update
    def endpoint(): return FileResponse(FRONT / fname, headers={"Cache-Control": "no-cache"})
    return endpoint


# Page order: Home (about the site), How it works, Analyze (the tool), then the account pages
for route, fname in (("/", "index.html"), ("/how-it-works", "how-it-works.html"), ("/analyze", "analyze.html"),
                     ("/login", "login.html"), ("/signup", "signup.html"), ("/profile", "profile.html"),
                     ("/reset-password", "reset-password.html")):
    app.add_api_route(route, page(fname), methods=["GET"], include_in_schema=False)
    # the same page also answers at its file name, e.g. /analyze.html
    app.add_api_route("/" + fname, page(fname), methods=["GET"], include_in_schema=False)
app.add_api_route("/about", lambda: RedirectResponse("/", status_code=301), methods=["GET"], include_in_schema=False)
app.add_api_route("/favicon.ico", lambda: FileResponse(FRONT / "assets" / "favicon.svg", media_type="image/svg+xml"),
                  methods=["GET"], include_in_schema=False)
