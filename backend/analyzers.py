"""Forensic analyzers for every supported input type.

Each analyze_* function returns a dict with:
  score     0..100 probability that the content is AI generated or manipulated
  findings  plain language explanations
  signals   [{"name", "score", "note"}] individual checks shown as a breakdown
  metadata  {label: value} facts read from the file
plus optional extras: heatmap (base64 PNG), timeline (video), highlights (text/code).
"""
import io, os, re, json, base64, logging, zipfile, warnings, html as htmlmod, importlib.util
import numpy as np
import models
from PIL import Image, ImageChops, UnidentifiedImageError, features

log = logging.getLogger("uvicorn.error")
logging.getLogger("pypdf").setLevel(logging.ERROR)  # damaged PDFs are reported to the user as InputError

# Images above this many pixels are refused before they are decoded. A small PNG can describe a huge
# canvas, and decoding it would use gigabytes of memory (a decompression bomb).
MAX_PIXELS = int(os.getenv("MAX_IMAGE_PIXELS", "40000000"))
Image.MAX_IMAGE_PIXELS = MAX_PIXELS

try:  # optional HEIC/HEIF support for iPhone photos
    import pillow_heif; pillow_heif.register_heif_opener(); _HEIF = True
except Exception:
    _HEIF = False


class InputError(ValueError):
    """Problem with the user's input (shown to the user as is)."""


# ---------------------------------------------------------------- formats
FORMATS = {
    "image": {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
             | ({".avif"} if features.check("avif") else set()) | ({".heic", ".heif"} if _HEIF else set()),
    "video": {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".wmv", ".flv", ".3gp", ".mpeg", ".mpg"},
    "audio": {".wav", ".mp3", ".flac", ".m4a", ".ogg", ".oga", ".opus", ".aac", ".wma", ".aif", ".aiff"},
    "text": {".txt", ".md", ".markdown", ".pdf", ".docx", ".rst"},
    "code": {".py", ".ipynb", ".js", ".jsx", ".mjs", ".ts", ".tsx", ".java", ".c", ".h", ".cpp", ".cc", ".hpp",
             ".cs", ".go", ".rs", ".rb", ".php", ".swift", ".kt", ".scala", ".r", ".sql", ".sh", ".ps1",
             ".html", ".htm", ".css", ".scss", ".vue", ".dart", ".lua", ".pl", ".m"},
}
MAX_TEXT = 200_000  # characters analysed from a document or paste

LANGS = {".py": "Python", ".ipynb": "Python (Jupyter)", ".js": "JavaScript", ".jsx": "JavaScript (React)", ".mjs": "JavaScript",
         ".ts": "TypeScript", ".tsx": "TypeScript (React)", ".java": "Java", ".c": "C", ".h": "C/C++ header", ".cpp": "C++",
         ".cc": "C++", ".hpp": "C++ header", ".cs": "C#", ".go": "Go", ".rs": "Rust", ".rb": "Ruby", ".php": "PHP",
         ".swift": "Swift", ".kt": "Kotlin", ".scala": "Scala", ".r": "R", ".sql": "SQL", ".sh": "Shell", ".ps1": "PowerShell",
         ".html": "HTML", ".htm": "HTML", ".css": "CSS", ".scss": "SCSS", ".vue": "Vue", ".dart": "Dart", ".lua": "Lua",
         ".pl": "Perl", ".m": "MATLAB / Objective-C"}


def sniff(path):
    """Guess the kind of a file that has no known extension by reading its first bytes."""
    with open(path, "rb") as f:
        head = f.read(8192)
    if not head:
        return None
    if head.startswith(b"%PDF"):
        return "text"
    if head.startswith(b"PK"):
        try:
            with zipfile.ZipFile(path) as z:
                if "word/document.xml" in z.namelist():
                    return "text"
        except zipfile.BadZipFile:
            pass
        return None
    if head[4:8] == b"ftyp":
        return "audio" if head[8:12] in (b"M4A ", b"M4B ") else "video"
    if head.startswith(b"\x1aE\xdf\xa3") or (head[:4] == b"RIFF" and head[8:12] == b"AVI "):
        return "video"
    if head.startswith((b"ID3", b"fLaC", b"OggS")) or (head[:4] == b"RIFF" and head[8:12] == b"WAVE") \
            or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio"
    try:
        with Image.open(path) as im:
            im.verify()
        return "image"
    except Exception:
        pass
    if b"\x00" not in head:
        try:
            sample = head.decode("utf-8")
        except UnicodeDecodeError:
            sample = head.decode("utf-8", errors="ignore")
            if len(sample) < len(head) * 0.9:
                return None
        return "code" if looks_like_code(sample) else "text"
    return None


# ---------------------------------------------------------------- shared helpers
def _b64(img):
    b = io.BytesIO(); img.save(b, "PNG"); return base64.b64encode(b.getvalue()).decode()


# Heatmap colour scale matching the site theme: cream (low), soft amber, rose, deep red (high)
RAMP_STOPS = (0, .35, .65, 1)
RAMP_RGB = ((250, 240, 235), (240, 200, 150), (220, 110, 120), (175, 35, 60))


def colorize(h):  # h in 0..1 -> RGB heatmap
    h = np.clip(np.asarray(h, dtype=float), 0, 1)
    return np.stack([np.interp(h, RAMP_STOPS, [c[i] for c in RAMP_RGB]) for i in range(3)], -1).astype("uint8")


def clip(v):
    return float(np.clip(v, 0, 100))


def sig(name, score, note):
    return {"name": name, "score": round(clip(score), 1), "note": note}


# Generator names that some tools write into file metadata or C2PA "Content Credentials".
AI_MARKS = ("stable diffusion", "midjourney", "dall-e", "dall\u00b7e", "firefly", "comfyui", "novelai", "automatic1111",
            "trainedalgorithmicmedia", "openai", "runwayml", "elevenlabs", "imagen", "ideogram", "leonardo.ai")
AI_PARAM_KEYS = {"parameters", "prompt", "workflow", "sd-metadata", "invokeai_metadata", "dream", "negative_prompt"}
AI_SIZES = {(512, 512), (768, 768), (1024, 1024), (1024, 1792), (1792, 1024), (1536, 1024), (1024, 1536),
            (832, 1216), (1216, 832), (896, 1152), (1152, 896), (2048, 2048), (1344, 768), (768, 1344)}


def scan_marks(path, extra_text=""):
    """Look for AI generator names in the first and last 1 MB of the raw file (metadata, C2PA manifests)."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        raw = f.read(1 << 20)
        if size > 2 << 20:
            f.seek(-(1 << 20), 2); raw += f.read()
    txt = raw.decode("latin-1").lower() + " " + extra_text.lower()
    return sorted({m for m in AI_MARKS if m in txt}), ("c2pa" in txt)


# ---------------------------------------------------------------- images
def ela_map(img, q=90):
    rgb = img.convert("RGB"); b = io.BytesIO(); rgb.save(b, "JPEG", quality=q); b.seek(0)
    diff = np.asarray(ImageChops.difference(rgb, Image.open(b)))
    # Channel mean without a float64 copy of the whole image: uint16 sum, then float32
    return diff.sum(2, dtype=np.uint16).astype(np.float32) / 3


def overlay(img, a):
    img = img.convert("RGB"); img.thumbnail((720, 720))
    a = np.asarray(Image.fromarray(a.astype("float32")).resize(img.size))
    h = (a - a.min()) / (np.ptp(a) + 1e-6)
    mix = .55 * np.asarray(img) + .45 * colorize(h)
    return _b64(Image.fromarray(mix.astype("uint8")))


_hf = None


def hf_score(img):
    """Optional pretrained Vision Transformer. Enable with: set USE_HF=1 (needs torch + transformers)."""
    global _hf
    if os.getenv("USE_HF") != "1":
        return None
    try:
        if _hf is None:
            from transformers import pipeline
            _hf = pipeline("image-classification", model=os.getenv("DF_MODEL", "dima806/deepfake_vs_real_image_detection"))
        for o in _hf(img.convert("RGB")):
            l = o["label"].lower()
            if "fake" in l or "ai" in l: return o["score"] * 100
            if "real" in l: return 100 - o["score"] * 100
    except Exception as e:  # optional model: the forensic checks still give a result without it
        log.warning("Vision Transformer skipped: %s", e)
        return None


def image_heuristics(img):
    a = ela_map(img); h, w = a.shape; bs = max(16, min(h, w) // 16)
    blocks = [a[i:i+bs, j:j+bs].mean() for i in range(0, h-bs+1, bs) for j in range(0, w-bs+1, bs)] or [a.mean()]
    ela_s = clip(np.std(blocks) / (np.mean(blocks) + 1e-6) * 45)
    g = np.asarray(img.convert("L").resize((256, 256))).astype(float)
    F = np.abs(np.fft.fftshift(np.fft.fft2(g))); yy, xx = np.ogrid[:256, :256]
    hi = F[np.hypot(yy-128, xx-128) > 80].sum() / (F.sum() + 1e-9)
    fft_s = clip((0.02 - hi) * 3000)
    return dict(score=.75 * ela_s + .25 * fft_s, ela=ela_s, fft=fft_s, a=a)


def _clean(v):
    return str(v).replace("\x00", "").strip()[:80]


def image_metadata(img, ex):
    m = {"Format": img.format or "unknown", "Dimensions": f"{img.width} x {img.height} px", "Colour mode": img.mode}
    for tag, label in ((271, "Camera make"), (272, "Camera model"), (305, "Software"), (306, "Modified"), (315, "Artist")):
        if ex.get(tag): m[label] = _clean(ex[tag])
    try:
        sub = ex.get_ifd(0x8769)
        for tag, label in ((36867, "Captured"), (42036, "Lens"), (34855, "ISO"), (33434, "Exposure")):
            if sub.get(tag): m[label] = _clean(sub[tag])
        if ex.get_ifd(0x8825): m["GPS location"] = "present"
    except Exception:
        pass
    return m


def open_image(path):
    """Open and fully decode an image, or raise InputError with a message for the user."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(path)
            if img.width * img.height > MAX_PIXELS:
                raise InputError(f"This image is {img.width} x {img.height} pixels. The limit is {MAX_PIXELS // 1_000_000} megapixels.")
            img.seek(0)
            img.load()
    except InputError: raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise InputError(f"This image is too large to analyse. The limit is {MAX_PIXELS // 1_000_000} megapixels.")
    except UnidentifiedImageError:
        raise InputError("This file is not a readable image. It may be damaged or saved with the wrong file extension.")
    except (OSError, SyntaxError, ValueError, EOFError) as e:
        raise InputError(f"This image is damaged or incomplete and cannot be read ({str(e)[:80]}).")
    return img


def analyze_image(path, name=""):
    img = open_image(path)
    f, meta = [], 0
    ex = img.getexif()
    info_txt = " ".join(v if isinstance(v, str) else v.decode("latin-1", "ignore") if isinstance(v, bytes) else ""
                        for v in img.info.values())
    txt = (info_txt + " " + " ".join(str(v) for v in ex.values())).lower()
    marks, c2pa = scan_marks(path, txt)
    strong = False
    if marks:
        meta += 60; strong = True; f.append("File metadata names an AI generator: " + ", ".join(marks))
    if AI_PARAM_KEYS & {k.lower() for k in img.info}:
        meta += 50; strong = True; f.append("Image contains generation settings (prompt or sampler parameters) left by an AI tool")
    if c2pa and not marks:
        f.append("Content Credentials (C2PA) found with no AI generator listed")
    if (img.width, img.height) in AI_SIZES:
        meta += 10; f.append(f"Size {img.width} x {img.height} matches a common AI generator output size")
    if not ex:
        meta += 10; f.append("No EXIF camera data. This is common in AI images but also in screenshots and images shared on social media")
    else:
        f.append("EXIF camera data is present")
    if "photoshop" in txt or "gimp" in txt:
        meta += 10; f.append("Editing software is recorded in the metadata")
    h = image_heuristics(img)
    f.append(f"Error level analysis found compression inconsistency of {h['ela']:.0f}/100")
    f.append(f"Frequency spectrum anomaly is {h['fft']:.0f}/100 (AI images often lack fine high frequency detail)")
    signals = [sig("Error level analysis", h["ela"], "Uneven JPEG recompression error across the image"),
               sig("Frequency spectrum", h["fft"], "Missing natural high frequency detail"),
               sig("Metadata", min(meta, 100), "Generator tags, camera data, editing software")]
    s = min(100, h["score"] + meta)
    m = hf_score(img); c = models.cnn_scores(img)
    ml = [v for v in [m] + list(c.values()) if v is not None]
    if m is not None:
        f.append(f"Vision Transformer gives a fake probability of {m:.0f}%"); signals.append(sig("Vision Transformer", m, "Pretrained deepfake classifier"))
    for k, v in c.items():
        f.append(f"{models.LABELS.get(k, k)} gives a fake probability of {v:.0f}%"); signals.append(sig(models.LABELS.get(k, k), v, "CNN trained on face forgeries"))
    if ml: s = .7 * np.mean(ml) + .3 * s
    if strong: s = max(s, 90)
    return dict(score=s, findings=f, signals=signals, metadata=image_metadata(img, ex), heatmap=overlay(img, h["a"]))


# ---------------------------------------------------------------- video
_fc = None


def faces(g):
    """Face boxes; returns [] if this OpenCV build has no CascadeClassifier (e.g. OpenCV 5)."""
    global _fc
    try:
        import cv2
        if _fc is None: _fc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        return _fc.detectMultiScale(g, 1.2, 5)
    except Exception:
        return []


def analyze_video(path, name=""):
    import cv2
    cap = cv2.VideoCapture(path); n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
    fps = cap.get(cv2.CAP_PROP_FPS) or 0; w, hgt = int(cap.get(3)), int(cap.get(4))
    cc = int(cap.get(cv2.CAP_PROP_FOURCC)); codec = "".join(chr((cc >> 8 * i) & 0xFF) for i in range(4)).strip("\x00 ")
    sc, mism, diffs, best, prev, mls, timeline = [], [], [], None, None, [], []
    for i in np.linspace(0, max(n-1, 0), 12).astype(int):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(i)); ok, fr = cap.read()
        if not ok: continue
        img = Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)); h = image_heuristics(img); sc.append(h["score"])
        mls += list(models.cnn_scores(img).values())
        timeline.append({"t": round(i / fps, 2) if fps else int(i), "s": round(h["score"], 1)})
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY); fs = faces(g)
        if len(fs):
            x, y, fw, fh = max(fs, key=lambda b: b[2] * b[3])
            mism.append(abs(np.log((cv2.Laplacian(g[y:y+fh, x:x+fw], cv2.CV_64F).var() + 1) / (cv2.Laplacian(g, cv2.CV_64F).var() + 1))))
        if best is None or h["score"] > best[0]: best = (h["score"], img, h["a"], timeline[-1]["t"])
        sm = cv2.resize(g, (64, 64)).astype(float)
        if prev is not None: diffs.append(np.abs(sm - prev).mean())
        prev = sm
    cap.release()
    if not sc: raise InputError("Could not read any frames from this video. The file may be damaged or use an unsupported codec.")
    marks, c2pa = scan_marks(path)
    img_s = float(np.mean(sc)); flick = clip(np.std(diffs) / (np.mean(diffs) + 1e-6) * 60) if diffs else 0
    f = [f"Analysed {len(sc)} frames spread across the video",
         f"Average frame manipulation score is {img_s:.0f}/100",
         f"Frame to frame inconsistency is {flick:.0f}/100"]
    signals = [sig("Frame forensics", img_s, "Error level and spectrum checks on sampled frames"),
               sig("Temporal consistency", flick, "Irregular changes between frames")]
    if mism:
        face_s = clip(np.mean(mism) * 30)
        f.append(f"Face and background sharpness mismatch (a face swap cue) is {face_s:.0f}/100")
        signals.append(sig("Face boundary", face_s, "Face sharper or softer than its surroundings"))
        s = .4 * img_s + .35 * face_s + .25 * flick
    else:
        f.append("No clear face found, so the face swap check was skipped"); s = .6 * img_s + .4 * flick
    try: ls = lip_sync(path)
    except InputError: ls = None  # no decodable audio track
    except Exception as e:
        log.warning("Lip sync check skipped: %s", e); ls = None
    if ls:
        f.append(f"Lip sync: mouth movement and audio correlation is {ls[0]:.2f} (mismatch {ls[1]:.0f}/100)")
        signals.append(sig("Lip sync", ls[1], "Mouth movement compared with speech loudness")); s = .8 * s + .2 * ls[1]
    else:
        f.append("Lip sync check skipped (no clear speaking face or no audio track)")
    if mls:
        f.append(f"CNN frame models give an average fake probability of {np.mean(mls):.0f}%")
        signals.append(sig("CNN frame models", np.mean(mls), "EfficientNet / XceptionNet on face crops")); s = .7 * np.mean(mls) + .3 * s
    if marks:
        f.append("File metadata names an AI generator: " + ", ".join(marks)); s = max(s, 90)
    elif c2pa:
        f.append("Content Credentials (C2PA) found with no AI generator listed")
    meta = {"Resolution": f"{w} x {hgt} px", "Frame rate": f"{fps:.2f} fps" if fps else "unknown",
            "Duration": f"{n / fps:.1f} s" if fps else "unknown", "Frames": str(n), "Codec": codec or "unknown",
            "Most suspicious frame": f"at {best[3]} s" if fps else f"frame {best[3]}"}
    return dict(score=min(s, 100), findings=f, signals=signals, metadata=meta, timeline=timeline,
                heatmap=overlay(best[1], best[2]))


def lip_sync(path):
    """Correlate mouth-region motion with audio loudness; low correlation = possible lip-sync fake."""
    import cv2
    librosa = audio_lib()
    cap = cv2.VideoCapture(path); fps = cap.get(5) or 25; k = 0; prev = None; mot, t = [], []
    while k < 900:
        ok, fr = cap.read()
        if not ok: break
        k += 1
        if k % 2: continue
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY); fs = faces(g)
        if not len(fs): prev = None; continue
        x, y, w, h = max(fs, key=lambda b: b[2] * b[3]); m = cv2.resize(g[y + 2 * h // 3:y + h, x:x + w], (48, 24)).astype(float)
        if prev is not None: mot.append(np.abs(m - prev).mean()); t.append(k / fps)
        prev = m
    cap.release()
    if len(mot) < 20: return None
    y, sr = librosa.load(path, sr=16000); rms = librosa.feature.rms(y=y, hop_length=160)[0]
    c = float(np.corrcoef(mot, np.interp(t, np.arange(len(rms)) / 100, rms))[0, 1])
    return c, clip((0.4 - c) * 150)


# ---------------------------------------------------------------- audio
def audio_lib():
    """librosa when installed, otherwise the numpy version in audio_lite.py (used on Vercel, where librosa does not fit)."""
    try:
        import librosa
    except ImportError:
        import audio_lite as librosa
    return librosa


def analyze_audio(path, name=""):
    librosa = audio_lib()
    try:
        with warnings.catch_warnings():  # librosa warns before its fallback decoder: the outcome is handled below
            warnings.simplefilter("ignore", UserWarning); warnings.simplefilter("ignore", FutureWarning)
            y, sr = librosa.load(path, sr=16000, duration=30)
    except InputError: raise
    except Exception as e:
        log.info("Audio decode failed for %s: %s", name, e)
        raise InputError("This audio file could not be decoded. It may be damaged. Try a WAV, FLAC, OGG or MP3 file.")
    if len(y) < sr: raise InputError("The audio is shorter than one second, which is too short to analyse.")
    if not np.isfinite(y).all() or float(np.max(np.abs(y))) < 1e-3:
        raise InputError("The audio is silent, so there is no voice to analyse.")
    S = np.abs(librosa.stft(y)); fr = librosa.fft_frequencies(sr=sr)
    hi = S[fr > 4000].sum() / (S.sum() + 1e-9)
    f0 = librosa.yin(y, fmin=70, fmax=400, sr=sr); rms = librosa.feature.rms(y=y)[0]
    pitch_s = clip((20 - np.std(f0)) * 3)
    dyn_s = clip((0.8 - np.std(rms) / (np.mean(rms) + 1e-9)) * 100)
    hi_s = clip((0.04 - hi) * 1500)
    mel = librosa.power_to_db(librosa.feature.melspectrogram(y=y, sr=sr, n_mels=96))
    h = (mel - mel.min()) / (np.ptp(mel) + 1e-6)
    spec = Image.fromarray(colorize(h[::-1])).resize((720, 300))
    f = [f"Pitch variation is unnaturally flat at {pitch_s:.0f}/100",
         f"Loudness dynamics are low at {dyn_s:.0f}/100",
         f"High frequency detail is missing at {hi_s:.0f}/100",
         "The heatmap shows the mel spectrogram of the first 30 seconds"]
    signals = [sig("Pitch flatness", pitch_s, "Cloned voices often vary pitch less"),
               sig("Loudness dynamics", dyn_s, "Synthetic speech has even loudness"),
               sig("High frequency detail", hi_s, "Many voice models cut off above 4 kHz")]
    s = (pitch_s + dyn_s + hi_s) / 3; m = models.w2v_score(y, sr)
    if m is not None:
        f.append(f"wav2vec2 voice clone model gives {m:.0f}%"); signals.append(sig("wav2vec2", m, "Trained on ASVspoof")); s = .7 * m + .3 * s
    marks, _ = scan_marks(path)
    if marks: f.append("File metadata names an AI generator: " + ", ".join(marks)); s = max(s, 90)
    meta = {"Analysed length": f"{len(y) / sr:.1f} s"}
    try:
        import soundfile as sf
        i = sf.info(path); meta.update({"Duration": f"{i.duration:.1f} s", "Sample rate": f"{i.samplerate} Hz",
                                        "Channels": str(i.channels), "Encoding": i.subtype_info or i.format})
    except Exception:
        pass
    return dict(score=s, findings=f, signals=signals, metadata=meta, heatmap=_b64(spec))


# ---------------------------------------------------------------- text and code
def read_text_file(path, name=""):
    """Return (text, extra metadata) for plain text, PDF, DOCX and notebook files."""
    ext = os.path.splitext(name)[1].lower()
    with open(path, "rb") as fh:
        head = fh.read(8)
    if ext == ".pdf" or head.startswith(b"%PDF"):
        try:
            from pypdf import PdfReader
        except ImportError:
            raise InputError("PDF support needs the pypdf package. Run: pip install pypdf")
        from pypdf.errors import PyPdfError
        try:
            r = PdfReader(path)
            if r.is_encrypted: raise InputError("This PDF is password protected. Remove the password and upload it again.")
            text = "\n\n".join((p.extract_text() or "") for p in r.pages[:40])
            meta = {"Pages": str(len(r.pages))}
            d = r.metadata or {}
        except InputError: raise
        except (PyPdfError, OSError, ValueError, KeyError, TypeError) as e:
            log.info("PDF read failed for %s: %s", name, e)
            raise InputError("This PDF is damaged or incomplete and cannot be read.")
        for k, label in (("/Producer", "PDF producer"), ("/Creator", "PDF creator"), ("/Author", "Author")):
            if d.get(k): meta[label] = _clean(d[k])
        if not text.strip(): raise InputError("This PDF has no selectable text (it may be scanned images).")
        return text, meta
    if ext == ".docx" or head.startswith(b"PK"):
        try:
            with zipfile.ZipFile(path) as z:
                xml = z.read("word/document.xml").decode("utf-8", "ignore")
        except (zipfile.BadZipFile, KeyError):
            raise InputError("This file is not a readable Word document.")
        xml = re.sub(r"</w:p>", "\n\n", xml); xml = re.sub(r"<w:tab/>", "\t", xml)
        return htmlmod.unescape(re.sub(r"<[^>]+>", "", xml)), {"Format": "Word document"}
    with open(path, "rb") as fh:
        raw = fh.read(MAX_TEXT * 4)
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252"):
        try: text = raw.decode(enc); break
        except UnicodeDecodeError: continue
    else:
        text = raw.decode("utf-8", "replace")
    if ext == ".ipynb":
        try:
            nb = json.loads(text)
            text = "\n\n".join("".join(c.get("source", [])) for c in nb.get("cells", []) if c.get("cell_type") == "code")
            return text, {"Format": "Jupyter notebook"}
        except ValueError:
            pass
    return text, {}


def html_to_text(doc):
    """Readable text of a web page: paragraphs, headings and list items."""
    doc = re.sub(r"(?is)<(script|style|noscript|svg|nav|header|footer|aside|form)\b.*?</\1>", " ", doc)
    parts = [re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", "", m))).strip()
             for m in re.findall(r"(?is)<(?:p|h[1-3]|li|blockquote)\b[^>]*>(.*?)</(?:p|h[1-3]|li|blockquote)>", doc)]
    text = "\n\n".join(p for p in parts if len(p.split()) >= 4)
    if len(text.split()) < 40:
        text = re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", doc))).strip()
    return text


def looks_like_code(text):
    lines = [l for l in text.splitlines() if l.strip()][:400]
    if not lines: return False
    pat = re.compile(r"[;{}]\s*$|^\s*(def|class|import|from|#include|function|const|let|var|public|private|protected|return|using|"
                     r"package|fn|func|SELECT|CREATE|<\?php|<!DOCTYPE|<html|<div)\b|^\s*(#|//)|=>|\)\s*:\s*$|^\s*[\w.\[\]]+\s*=\s*\S", re.I)
    return sum(1 for l in lines if pat.search(l)) / len(lines) > 0.3


def guess_language(text, name=""):
    ext = os.path.splitext(name)[1].lower()
    if ext in LANGS: return LANGS[ext]
    tests = [("Python", r"^\s*(def |import |from \w+ import|elif |print\()"), ("Java", r"public (static )?(class|void)|System\.out"),
             ("C#", r"using System|namespace \w+|Console\.Write"), ("C/C++", r"#include|int main\s*\(|std::|printf\("),
             ("JavaScript / TypeScript", r"\b(const|let) \w+\s*=|=>|console\.log|function \w+\("), ("PHP", r"<\?php"),
             ("Go", r"^package \w+|\bfunc \w+\("), ("Rust", r"\bfn \w+\(|let mut "), ("HTML", r"<(html|div|body|head)\b"),
             ("SQL", r"(?i)\b(select .+ from|create table|insert into)\b"), ("CSS", r"^[.#]?[\w-]+\s*\{[^}]*:")]
    best = max(tests, key=lambda t: len(re.findall(t[1], text, re.M)))
    return best[0] if re.search(best[1], text, re.M) else "Unknown"


# Phrases that large language models overuse. Weight 2 = strong tell, 1 = weak tell.
STRONG = ("delve", "delves", "delving", "tapestry", "testament to", "as an ai", "i hope this helps", "it's important to note",
          "it is important to note", "it's worth noting", "it is worth noting", "in today's fast-paced", "ever-evolving",
          "navigate the complexities", "embark on", "let's dive", "dive into", "in the realm of", "multifaceted",
          "game-changer", "unlock the potential", "harness the power", "a rich tapestry", "plays a pivotal role",
          "in conclusion,", "certainly!", "great question", "stands as a", "serves as a")
WEAK = ("furthermore", "moreover", "additionally", "in summary", "overall,", "crucial", "vital", "pivotal", "seamless",
        "seamlessly", "leverage", "leveraging", "robust", "comprehensive", "nuanced", "foster", "fostering", "underscore",
        "underscores", "intricate", "meticulous", "meticulously", "notably", "key takeaways", "landscape", "realm",
        "showcase", "showcasing", "streamline", "paramount", "holistic", "transformative", "empower", "invaluable")
_PHRASE_RE = re.compile(r"(?<![a-z])(" + "|".join(re.escape(p) for p in sorted(STRONG + WEAK, key=len, reverse=True)) + r")(?![a-z])")
INFORMAL = re.compile(r"\b(?i:lol|lmao|gonna|wanna|kinda|sorta|tbh|tho|btw|idk|imo|ya|yeah|nah|dunno|dont|cant|wont|im|ive|didnt|"
                      r"isnt|doesnt|thats|whats)\b|!!|\?\?|(?m:^|[.!?]\s+)[a-z]")
_SENT_SPLIT = re.compile(r"(?:(?<=[.!?])|(?<=[.!?][\"')\]])|(?<=\d\]))\s+(?=[\"'(\[]?[A-Z0-9])")

_txt_model = None


def text_model_score(text):
    """Optional RoBERTa ChatGPT detector. Enable with USE_HF=1."""
    global _txt_model
    if os.getenv("USE_HF") != "1": return None
    try:
        if _txt_model is None:
            from transformers import pipeline
            _txt_model = pipeline("text-classification", model=os.getenv("TEXT_MODEL", "Hello-SimpleAI/chatgpt-detector-roberta"))
        o = _txt_model(text[:3000], truncation=True, max_length=512)[0]
        l = o["label"].lower()
        if "human" in l or "real" in l or l == "label_0": return 100 - o["score"] * 100
        return o["score"] * 100
    except Exception as e:  # optional model: the text checks still give a result without it
        log.warning("RoBERTa text detector skipped: %s", e)
        return None


def split_sentences(text):
    """List of (sentence, starts_new_paragraph)."""
    out = []
    for para in re.split(r"\n\s*\n", text):
        first = True
        for line in re.split(r"\n(?=\s*(?:[-*\u2022]|\d+[.)]|#+)\s)", para.strip()):
            for s in _SENT_SPLIT.split(re.sub(r"\s*\n\s*", " ", line).strip()):
                if s.strip(): out.append((s.strip(), first)); first = False
    return out


def analyze_prose(text):
    words = re.findall(r"[A-Za-z][A-Za-z'\-]*", text)
    nw = len(words)
    if nw < 40: raise InputError(f"The text has {nw} words. At least 40 words are needed for a reliable result.")
    sents = split_sentences(text)
    lens = np.array([len(s.split()) for s, _ in sents if len(s.split()) >= 3] or [nw])
    low = text.lower()
    hits = [m.group(1) for m in _PHRASE_RE.finditer(low)]
    weighted = sum(2 if h in STRONG else 1 for h in hits)
    rate = weighted / nw * 1000
    paras = [p for p in re.split(r"\n\s*\n", text) if len(p.split()) >= 15]
    dashes = text.count("\u2014") + len(re.findall(r"\s--\s", text))
    bold_leads = len(re.findall(r"(?m)^\s*(?:[-*\u2022]|\d+\.)?\s*\*\*[^*\n]{2,60}\*\*:?", text))
    headings = len(re.findall(r"(?m)^#{1,4} \S", text))
    informal = len(INFORMAL.findall(text))
    first_person = len(re.findall(r"\b(I|I'm|I've|my|me)\b", text))

    parts, f = [], []
    if len(lens) >= 5:
        cv = float(np.std(lens) / (np.mean(lens) + 1e-9))
        burst = clip((0.65 - cv) * 250); parts.append((burst, .3))
        f.append(f"Sentence length variation (burstiness) is {cv:.2f}. Human writing usually varies more than 0.5")
    else:
        burst = None; f.append("Too few sentences to measure sentence length variation")
    phr = clip((rate - 3) * 7); parts.append((phr, .35))
    common = sorted(set(hits), key=hits.count, reverse=True)[:6]
    f.append(f"Found {len(hits)} phrases that AI models overuse" + (": " + ", ".join(f'"{h}"' for h in common) if common else ""))
    if len(paras) >= 3:
        pl = np.array([len(p.split()) for p in paras]); pcv = float(np.std(pl) / (np.mean(pl) + 1e-9))
        para = clip((0.55 - pcv) * 220); parts.append((para, .15))
        f.append(f"Paragraph length variation is {pcv:.2f} across {len(paras)} paragraphs")
    else:
        para = None
    style = clip(dashes / nw * 1000 * 6 + bold_leads * 12 + headings * 6); parts.append((style, .2))
    if dashes or bold_leads or headings:
        f.append(f"Formatting typical of chatbot answers: {dashes} long dashes, {bold_leads} bold list labels, {headings} markdown headings")
    human = clip(informal / max(len(sents), 1) * 120 + (10 if first_person > 2 else 0))
    if informal: f.append(f"Found {informal} informal writing traces (slang, missing apostrophes, lowercase starts) which point to a human writer")
    s = sum(v * w for v, w in parts) / sum(w for _, w in parts) - .35 * human
    signals = [sig("Sentence burstiness", burst if burst is not None else 0, "Uniform sentence lengths suggest AI"),
               sig("AI phrase markers", phr, f"{rate:.1f} weighted hits per 1000 words"),
               sig("Formatting style", style, "Long dashes, bold labels, markdown headings"),
               sig("Human traces", human, "Informal writing lowers the score")]
    if para is not None: signals.insert(2, sig("Paragraph uniformity", para, "Paragraphs of near equal length"))
    m = text_model_score(text)
    if m is not None:
        f.append(f"RoBERTa AI text detector gives {m:.0f}%"); signals.append(sig("RoBERTa detector", m, "Transformer classifier")); s = .7 * m + .3 * s
    hl = []
    for sent, new_para in sents[:1500]:
        found = sorted({h.group(1) for h in _PHRASE_RE.finditer(sent.lower())})
        why = ("AI style phrase: " + ", ".join(found)) if found else ("Long dash" if "\u2014" in sent else "")
        hl.append({"t": sent, "f": 1 if why else 0, "why": why, "p": new_para})
    meta = {"Words": str(nw), "Sentences": str(len(sents)), "Paragraphs": str(len(re.split(r'\n\s*\n', text.strip()))),
            "Average sentence": f"{np.mean(lens):.1f} words"}
    return dict(kind="text", score=s, findings=f, signals=signals, metadata=meta, highlights=hl)


AI_COMMENT = re.compile(r"(?i)^(step \d+|initiali[sz]e|create (a|an|the)|define (a|an|the)|check (if|whether|that)|loop (through|over)|"
                        r"iterate (through|over)|return (the|a|an)|calculate|compute|helper function|function to|this function|"
                        r"example usage|usage example|main function|import (necessary|required)|set ?up|handle|get the|update the|"
                        r"convert|print the|add the|append|increment|validate|ensure|store the|read the|load the|call the|"
                        r"test the|edge case|base case|recursive case|time complexity|space complexity)\b")
TODO_RE = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")
DEBUG_RE = re.compile(r"""(print|console\.log|System\.out\.println|printf|echo)\s*\(?\s*["'](here|test|debug|asdf|ok|working|hi|hello|x+|[0-9]+)\b""", re.I)
AI_BOILER = re.compile(r"(?i)(example usage|an error occurred|please enter a valid|invalid input\. please|# output:|"
                       r"\bArgs:\s*$|\bReturns:\s*$|\bRaises:\s*$|@param\b|@returns?\b|:param \w+:|:return:)")
KEYWORDS = set("if else elif for while return def class import from in is not and or try except finally with as pass break continue "
               "function var let const new this self true false none null public private static void int float double char string "
               "bool boolean long short struct include using namespace package func fn mut match case switch default".split())


def analyze_code(text, name=""):
    lines = text.splitlines()
    code_lines = [l for l in lines if l.strip()]
    if len(code_lines) < 5: raise InputError("The code has fewer than 5 lines. Paste a larger piece of code for a reliable result.")
    comments, flags, in_doc, doc_q, in_block = [], [], False, "", False
    for i, l in enumerate(lines):
        st = l.strip(); text_c = None; is_comment = False
        if in_doc:
            is_comment = True; text_c = st.replace(doc_q, "")
            if doc_q in st: in_doc = False
        elif in_block:
            is_comment = True; text_c = st.lstrip("*").replace("*/", "").strip()
            if "*/" in st: in_block = False
        elif st.startswith(('"""', "'''")):
            doc_q = st[:3]; is_comment = True; text_c = st[3:].replace(doc_q, "")
            in_doc = st.count(doc_q) == 1
        elif st.startswith("/*"):
            is_comment = True; text_c = st[2:].lstrip("*").replace("*/", "").strip(); in_block = "*/" not in st
        elif re.match(r"^(#(?![!\w]*include|define|pragma|ifn?def|endif|import|!)|//|--\s|<!--|%\s)", st):
            is_comment = True; text_c = re.sub(r"^(#+|//+|--|<!--|%)\s*", "", st).replace("-->", "").strip()
        else:
            m = re.search(r"\s(#|//)\s+(.+)$", l)
            if m and not re.search(r"""["'][^"']*(#|//)""", l): text_c = m.group(2).strip()
        if text_c: comments.append((i, text_c.strip()))
        flags.append(is_comment)
    n_comment_lines = sum(flags); n_code = max(len(code_lines) - n_comment_lines, 1)
    density = n_comment_lines / len(code_lines)
    commented_code = [(i, c) for i, c in comments if re.search(r"[;{}]\s*$|^\w[\w.\[\]]*(\s*=[^=]|\()|^(print|return|if|for)\b.*[(:=]", c)]
    skip = {i for i, _ in commented_code}
    ai_c = [(i, c) for i, c in comments if i not in skip and not TODO_RE.search(c) and
            (AI_COMMENT.match(c) or (len(c.split()) >= 4 and c[:1].isupper() and not re.search(r"[=;{}()\[\]]", c)))]
    todos = [i for i, l in enumerate(lines) if TODO_RE.search(l)]
    debug = [i for i, l in enumerate(lines) if DEBUG_RE.search(l)]
    boiler = [i for i, l in enumerate(lines) if AI_BOILER.search(l)]
    trailing = sum(1 for l in lines if l != l.rstrip()) / max(len(lines), 1)
    indents = [len(l) - len(l.lstrip()) for l in code_lines if l[:1] in (" ", "\t")]
    mixed = any(l.startswith("\t") for l in code_lines) and any(l.startswith(" ") for l in code_lines)
    unit = 2 if indents and all(x % 2 == 0 for x in indents) and any(x % 4 for x in indents) else 4
    odd = sum(1 for x in indents if x % unit) / max(len(indents), 1)
    names = re.findall(r"(?:\bdef|\bfunction|\bclass|\blet|\bconst|\bvar|\bint|\bfloat|\bdouble|\bString|\bstring|\bauto|\bbool|"
                       r"\bvoid|\bfunc|\bfn)\s+([A-Za-z_]\w*)|^\s*([A-Za-z_]\w*)\s*=[^=]", text, re.M)
    names = [a or b for a, b in names if (a or b).lower() not in KEYWORDS]
    avg_name = float(np.mean([len(x) for x in names])) if names else 6.0

    dens_s = clip(density * 220)
    style_s = clip(len(ai_c) / max(len(comments), 1) * 120) if comments else 0
    name_s = clip((avg_name - 3.5) * 16)
    boil_s = clip(len(boiler) * 18)
    fmt_s = clip(100 - trailing * 400 - (40 if mixed else 0) - odd * 300)
    human = clip(len(todos) * 25 + len(commented_code) * 10 + len(debug) * 20 + (25 if mixed else 0) + trailing * 150)
    s = .2 * dens_s + .3 * style_s + .15 * name_s + .2 * boil_s + .15 * fmt_s - .5 * human
    f = [f"{n_comment_lines} of {len(code_lines)} non blank lines are comments ({density * 100:.0f}%)",
         f"{len(ai_c)} of {len(comments)} comments read like step by step explanations typical of AI assistants",
         f"Average declared name length is {avg_name:.1f} characters across {len(names)} names",
         f"Formatting consistency is {fmt_s:.0f}/100 (trailing spaces, mixed tabs, irregular indentation lower it)"]
    if boiler: f.append(f"{len(boiler)} boilerplate patterns such as 'Example usage', 'Args:' or generic error messages")
    traces = [t for t in (f"{len(todos)} TODO/FIXME notes" if todos else "", f"{len(commented_code)} lines of commented out code" if commented_code else "",
                          f"{len(debug)} quick debug prints" if debug else "", "mixed tabs and spaces" if mixed else "") if t]
    if traces: f.append("Human work traces found: " + ", ".join(traces))
    signals = [sig("Comment density", dens_s, "Share of lines that are comments"),
               sig("Comment style", style_s, "Explanatory full sentence comments"),
               sig("Naming", name_s, "Long descriptive identifiers"),
               sig("Boilerplate", boil_s, "Example usage blocks, Args/Returns docs, generic errors"),
               sig("Formatting uniformity", fmt_s, "Perfectly regular whitespace"),
               sig("Human traces", human, "TODOs, commented out code and debug prints lower the score")]
    ai_lines = {i: "Explanatory comment" for i, _ in ai_c} | {i: "Boilerplate pattern" for i in boiler}
    hum_lines = {i: "Commented out code" for i, _ in commented_code} | {i: "TODO note" for i in todos} | {i: "Debug print" for i in debug}
    hl = [{"t": l, "f": 1 if i in ai_lines else 2 if i in hum_lines else 0, "why": ai_lines.get(i) or hum_lines.get(i, "")}
          for i, l in enumerate(lines[:3000])]
    meta = {"Language": guess_language(text, name), "Lines": str(len(lines)), "Code lines": str(n_code),
            "Comment lines": str(n_comment_lines), "Indentation": "mixed tabs and spaces" if mixed else ("tabs" if any(l.startswith("\t") for l in code_lines) else f"{unit} spaces")}
    return dict(kind="code", score=s, findings=f, signals=signals, metadata=meta, highlights=hl)


def analyze_text_str(text, mode="auto", name=""):
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()[:MAX_TEXT]
    if not text: raise InputError("No text found to analyse.")
    if mode == "auto": mode = "code" if looks_like_code(text) else "text"
    return analyze_code(text, name) if mode == "code" else analyze_prose(text)


def analyze_text(path, name=""):
    text, meta = read_text_file(path, name)
    ext = os.path.splitext(name)[1].lower()
    mode = "code" if ext in FORMATS["code"] else "text" if ext in FORMATS["text"] else "auto"
    res = analyze_text_str(text, mode, name)
    res["metadata"] = {**meta, **res["metadata"]}
    return res


ANALYZERS = {"image": analyze_image, "video": analyze_video, "audio": analyze_audio, "text": analyze_text, "code": analyze_text}


# ---------------------------------------------------------------- model status (for the How it works page)
def model_status():
    has = lambda m: importlib.util.find_spec(m) is not None
    hf = os.getenv("USE_HF") == "1" and has("transformers") and has("torch")
    out = [{"name": "Vision Transformer (ViT)", "use": "Images", "active": hf, "how": "Set USE_HF=1 before starting the server"},
           {"name": "RoBERTa AI text detector", "use": "Text", "active": hf, "how": "Set USE_HF=1 before starting the server"}]
    for arch in models.CNNS:
        out.append({"name": models.LABELS.get(arch, arch), "use": "Images and video frames", "active": models.has_weights(arch),
                    "how": f"Train with: python backend/train.py image data/ff --arch {arch}"})
    out.append({"name": "wav2vec2", "use": "Audio", "active": models.has_w2v(), "how": "Train with: python backend/train.py audio data/asv"})
    return out
