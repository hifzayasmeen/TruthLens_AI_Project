import os, uuid, tempfile, ipaddress, socket, urllib.parse
import requests
from fastapi import FastAPI, UploadFile, File, HTTPException, Form
from fastapi.responses import FileResponse, Response, JSONResponse
import analyzers as A, report

app = FastAPI(title="TruthLens AI"); RESULTS = {}
EXT = {"image": {".jpg", ".jpeg", ".png", ".webp", ".bmp"}, "video": {".mp4", ".avi", ".mov", ".mkv", ".webm"},
       "audio": {".wav", ".mp3", ".flac", ".m4a", ".ogg"}}

def rm(p):  # safe delete (Windows can keep files locked for a moment)
    import time
    for _ in range(5):
        try: os.remove(p); return
        except PermissionError: time.sleep(.3)
        except OSError: return

def run(path, name):
    ext = os.path.splitext(name)[1].lower()
    kind = next((k for k, v in EXT.items() if ext in v), None)
    if not kind: raise HTTPException(400, "Unsupported file type")
    try: res = getattr(A, "analyze_" + kind)(path)
    except Exception as e: raise HTTPException(422, f"Could not analyze file: {e}")
    s = res.pop("score"); res.update(kind=kind, filename=name, fake=round(s, 1),
        verdict="Likely FAKE" if s >= 60 else "Suspicious" if s >= 40 else "Likely REAL", id=uuid.uuid4().hex)
    RESULTS[res["id"]] = res; return res

@app.post("/api/analyze")
async def analyze(file: UploadFile = File(...)):
    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(file.filename)[1]) as t:
        t.write(await file.read())
    try: return run(t.name, file.filename)
    finally: rm(t.name)

def social(url):
    import yt_dlp
    d = tempfile.mkdtemp()
    o = {"outtmpl": d + "/%(id)s.%(ext)s", "format": "best[height<=480]/bv*[height<=480]/bv*/best/worst", "no_color": True,
         "quiet": True, "noplaylist": True, "socket_timeout": 20, "match_filter": yt_dlp.utils.match_filter_func("duration < 300")}
    try:
        with yt_dlp.YoutubeDL(o) as y: y.download([url])
    except BaseException as e:
        raise ValueError("Could not download this link (YouTube may be blocking it). Download the video and upload the file instead. " + str(e)[:150])
    fs = os.listdir(d)
    if not fs: raise ValueError("Video skipped (longer than 5 minutes or blocked). Please upload a short clip file instead.")
    return d + "/" + fs[0], fs[0]

@app.post("/api/analyze-url")
def analyze_url(url: str = Form(...)):
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname: raise HTTPException(400, "Invalid URL")
    try:
        if any(ipaddress.ip_address(i[4][0]).is_private for i in socket.getaddrinfo(u.hostname, None)):
            raise HTTPException(400, "Private addresses are blocked")
        ext = os.path.splitext(u.path)[1].lower()
        if any(ext in v for v in EXT.values()):  # direct media link
            r = requests.get(url, stream=True, timeout=15); data = r.raw.read(50_000_001)
            if len(data) > 50_000_000: raise HTTPException(400, "File too large (50MB max)")
            name = os.path.basename(u.path)
            with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as t: t.write(data)
            path = t.name
        else: path, name = social(url)  # YouTube / Instagram / X / TikTok ... via yt-dlp
    except HTTPException: raise
    except Exception as e: raise HTTPException(400, f"Download failed: {e}")
    try: return run(path, name)
    finally: rm(path)

@app.get("/api/report/{rid}")
def get_report(rid: str):
    if rid not in RESULTS: raise HTTPException(404, "Result not found")
    return Response(report.build(RESULTS[rid]), media_type="application/pdf",
                    headers={"Content-Disposition": "attachment; filename=truthlens_report.pdf"})

@app.get("/")
def home(): return FileResponse("frontend/index.html")

@app.exception_handler(Exception)
async def _err(request, exc): return JSONResponse({"detail": f"Server error: {exc}"}, status_code=500)

@app.get("/api/health")
def health(): return {"ok": True}