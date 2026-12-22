"""Trained detectors: EfficientNet + XceptionNet (timm CNNs) and wav2vec2 (audio).
Weights are produced by backend/train.py (or copied in). Missing weights -> detector is skipped."""
import os, logging, numpy as np
from pathlib import Path
log = logging.getLogger("uvicorn.error")
W = os.getenv("WEIGHTS_DIR", str(Path(__file__).resolve().parent.parent / "weights")); _c = {}
CNNS = ("efficientnet_b0", "legacy_xception")
LABELS = {"efficientnet_b0": "EfficientNet-B0", "legacy_xception": "XceptionNet"}

def has_weights(name): return os.path.exists(f"{W}/{name}.pt")

def has_w2v(): return os.path.isdir(os.getenv("W2V_DIR", f"{W}/wav2vec2"))

def _face(img):
    try:
        import cv2
        g = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
        fs = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml").detectMultiScale(g, 1.2, 5)
    except Exception:
        return img
    if not len(fs): return img
    x, y, w, h = max(fs, key=lambda b: b[2] * b[3]); p = int(.2 * w)
    return img.crop((max(x - p, 0), max(y - p, 0), x + w + p, y + h + p))

def _load(name):
    if name not in _c:
        p = f"{W}/{name}.pt"; _c[name] = None
        if os.path.exists(p):
            try:
                import torch, timm, torchvision  # noqa: F401  (torchvision is used in cnn_scores)
            except ImportError as e:  # weights copied in without the ML packages: skip this detector
                log.warning("%s weights found but %s is not installed, so the detector is skipped", name, e.name)
                return None
            m = timm.create_model(name, pretrained=False, num_classes=1)
            m.load_state_dict(torch.load(p, map_location="cpu")); _c[name] = m.eval()
    return _c[name]

def cnn_scores(img):
    out = {}
    for n in CNNS:
        m = _load(n)
        if m is None: continue
        import torch, torchvision.transforms as T  # present whenever _load returned a model
        x = T.Compose([T.Resize((299, 299)), T.ToTensor(), T.Normalize([.5] * 3, [.5] * 3)])(_face(img).convert("RGB"))[None]
        with torch.no_grad(): out[n] = float(torch.sigmoid(m(x))[0, 0]) * 100
    return out

def w2v_score(y, sr):
    d = os.getenv("W2V_DIR", f"{W}/wav2vec2")
    if not os.path.isdir(d) or _c.get("w2v", 0) is None: return None
    try:
        import torch
        from transformers import AutoFeatureExtractor, Wav2Vec2ForSequenceClassification
    except ImportError as e:  # model folder present without the ML packages: skip this detector
        log.warning("wav2vec2 weights found but %s is not installed, so the detector is skipped", e.name)
        _c["w2v"] = None
        return None
    if "w2v" not in _c: _c["w2v"] = (AutoFeatureExtractor.from_pretrained(d), Wav2Vec2ForSequenceClassification.from_pretrained(d).eval())
    fe, m = _c["w2v"]
    with torch.no_grad(): p = torch.softmax(m(**fe(y[:sr * 8], sampling_rate=sr, return_tensors="pt")).logits, -1)[0, 1]
    return float(p) * 100