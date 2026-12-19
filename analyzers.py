import io, os, base64, numpy as np
import models
from PIL import Image, ImageChops

AI_TAGS = ("stable diffusion", "midjourney", "dall", "firefly", "comfyui", "novelai", "generated")
_hf = None

def _b64(img):
    b = io.BytesIO(); img.save(b, "PNG"); return base64.b64encode(b.getvalue()).decode()

def colorize(h):  # h in 0..1 -> RGB heatmap
    return np.stack([h * 255, (1 - abs(h - .5) * 2) * 180, (1 - h) * 120], -1).astype("uint8")

def ela_map(img, q=90):
    rgb = img.convert("RGB"); b = io.BytesIO(); rgb.save(b, "JPEG", quality=q); b.seek(0)
    return np.asarray(ImageChops.difference(rgb, Image.open(b))).astype(float).mean(2)

def overlay(img, a):
    img = img.convert("RGB"); img.thumbnail((640, 640))
    a = np.asarray(Image.fromarray(a.astype("float32")).resize(img.size))
    h = (a - a.min()) / (np.ptp(a) + 1e-6)
    mix = .55 * np.asarray(img) + .45 * colorize(h)
    return _b64(Image.fromarray(mix.astype("uint8")))

def hf_score(img):
    """Optional trained model. Enable with: set USE_HF=1 (needs torch + transformers)."""
    global _hf
    if os.getenv("USE_HF") != "1": return None
    try:
        if _hf is None:
            from transformers import pipeline
            _hf = pipeline("image-classification", model=os.getenv("DF_MODEL", "dima806/deepfake_vs_real_image_detection"))
        for o in _hf(img.convert("RGB")):
            l = o["label"].lower()
            if "fake" in l or "ai" in l: return o["score"] * 100
            if "real" in l: return 100 - o["score"] * 100
    except Exception:
        return None

def image_heuristics(img):
    a = ela_map(img); h, w = a.shape; bs = max(16, min(h, w) // 16)
    blocks = [a[i:i+bs, j:j+bs].mean() for i in range(0, h-bs+1, bs) for j in range(0, w-bs+1, bs)]
    ela_s = float(np.clip(np.std(blocks) / (np.mean(blocks) + 1e-6) * 45, 0, 100))
    g = np.asarray(img.convert("L").resize((256, 256))).astype(float)
    F = np.abs(np.fft.fftshift(np.fft.fft2(g))); yy, xx = np.ogrid[:256, :256]
    hi = F[np.hypot(yy-128, xx-128) > 80].sum() / (F.sum() + 1e-9)
    fft_s = float(np.clip((0.02 - hi) * 3000, 0, 100))
    return dict(score=.75 * ela_s + .25 * fft_s, ela=ela_s, fft=fft_s, a=a)

def analyze_image(path):
    img = Image.open(path); img.load(); f = []; meta = 0
    ex = img.getexif()
    txt = " ".join([str(v) for v in img.info.values() if isinstance(v, str)] + [str(v) for v in ex.values()]).lower()
    if any(t in txt for t in AI_TAGS): meta += 40; f.append("Metadata mentions an AI generation tool")
    if not ex: meta += 10; f.append("No EXIF camera data (common in AI-generated or re-shared images)")
    else: f.append("EXIF camera data present")
    if "photoshop" in txt or "gimp" in txt: meta += 10; f.append("Editing software found in metadata")
    h = image_heuristics(img)
    f.append(f"Error Level Analysis inconsistency: {h['ela']:.0f}/100")
    f.append(f"Frequency-spectrum anomaly: {h['fft']:.0f}/100")
    s = min(100, h["score"] + meta); m = hf_score(img); c = models.cnn_scores(img)
    ml = [v for v in [m] + list(c.values()) if v is not None]
    if m is not None: f.append(f"Vision Transformer fake probability: {m:.0f}%")
    for k, v in c.items(): f.append(f"{k} fake probability: {v:.0f}%")
    if ml: s = .7 * np.mean(ml) + .3 * s
    return dict(score=s, findings=f, heatmap=overlay(img, h["a"]))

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

def analyze_video(path):
    import cv2
    cap = cv2.VideoCapture(path); n = int(cap.get(7)) or 1
    sc, mism, diffs, best, prev, mls = [], [], [], None, None, []
    for i in np.linspace(0, max(n-1, 0), 12).astype(int):
        cap.set(1, int(i)); ok, fr = cap.read()
        if not ok: continue
        img = Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)); h = image_heuristics(img); sc.append(h["score"]); mls += list(models.cnn_scores(img).values())
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY); fs = faces(g)
        if len(fs):
            x, y, w, hh = max(fs, key=lambda b: b[2] * b[3])
            mism.append(abs(np.log((cv2.Laplacian(g[y:y+hh, x:x+w], cv2.CV_64F).var() + 1) / (cv2.Laplacian(g, cv2.CV_64F).var() + 1))))
        if best is None or h["score"] > best[0]: best = (h["score"], img, h["a"])
        sm = cv2.resize(g, (64, 64)).astype(float)
        if prev is not None: diffs.append(np.abs(sm - prev).mean())
        prev = sm
    cap.release()
    if not sc: raise ValueError("cannot read video frames")
    img_s = float(np.mean(sc)); flick = float(np.clip(np.std(diffs) / (np.mean(diffs) + 1e-6) * 60, 0, 100)) if diffs else 0
    f = [f"Analysed {len(sc)} frames", f"Average frame manipulation score: {img_s:.0f}/100", f"Frame-to-frame inconsistency: {flick:.0f}/100"]
    if mism:
        face_s = float(np.clip(np.mean(mism) * 30, 0, 100)); f.append(f"Face vs background sharpness mismatch (face-swap cue): {face_s:.0f}/100")
        s = .4 * img_s + .35 * face_s + .25 * flick
    else:
        f.append("No clear face found; face-swap check skipped"); s = .6 * img_s + .4 * flick
    try: ls = lip_sync(path)
    except Exception: ls = None
    if ls: f.append(f"Lip-sync: mouth/audio correlation {ls[0]:.2f} (mismatch {ls[1]:.0f}/100)"); s = .8 * s + .2 * ls[1]
    else: f.append("Lip-sync check skipped (no clear speaking face or no audio track)")
    if mls: f.append(f"CNN frame models average fake probability: {np.mean(mls):.0f}%"); s = .7 * np.mean(mls) + .3 * s
    return dict(score=min(s, 100), findings=f, heatmap=overlay(best[1], best[2]))

def analyze_audio(path):
    import librosa
    y, sr = librosa.load(path, sr=16000, duration=30)
    S = np.abs(librosa.stft(y)); fr = librosa.fft_frequencies(sr=sr)
    hi = S[fr > 4000].sum() / (S.sum() + 1e-9)
    f0 = librosa.yin(y, fmin=70, fmax=400, sr=sr); rms = librosa.feature.rms(y=y)[0]
    pitch_s = float(np.clip((20 - np.std(f0)) * 3, 0, 100))
    dyn_s = float(np.clip((0.8 - np.std(rms) / (np.mean(rms) + 1e-9)) * 100, 0, 100))
    hi_s = float(np.clip((0.04 - hi) * 1500, 0, 100))
    mel = librosa.power_to_db(librosa.feature.melspectrogram(y=y, sr=sr, n_mels=96))
    h = (mel - mel.min()) / (np.ptp(mel) + 1e-6)
    spec = Image.fromarray(colorize(h[::-1])).resize((640, 300))
    f = [f"Unnatural pitch flatness: {pitch_s:.0f}/100", f"Low loudness dynamics: {dyn_s:.0f}/100",
         f"Missing high-frequency detail: {hi_s:.0f}/100", "Heatmap shows the mel-spectrogram"]
    s = (pitch_s + dyn_s + hi_s) / 3; m = models.w2v_score(y, sr)
    if m is not None: f.append(f"wav2vec2 voice-clone probability: {m:.0f}%"); s = .7 * m + .3 * s
    return dict(score=s, findings=f, heatmap=_b64(spec))

def lip_sync(path):
    """Correlate mouth-region motion with audio loudness; low correlation = possible lip-sync fake."""
    import cv2, librosa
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
    return c, float(np.clip((0.4 - c) * 150, 0, 100))