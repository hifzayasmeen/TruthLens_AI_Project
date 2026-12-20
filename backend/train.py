"""Training for the detectors.
 1) frames : python backend/train.py frames videos/real data/ff/real   (repeat for fake -> data/ff/fake)
 2) image  : python backend/train.py image data/ff --arch efficientnet_b0    (also: legacy_xception)
 3) audio  : python backend/train.py audio data/asv      (folders real/ and fake/ with .wav; e.g. ASVspoof)
Datasets: FaceForensics++, DFDC (videos -> 'frames'), ASVspoof (audio). Run from the repository root. Output goes to weights/ in the repository root."""
import sys, os, glob, argparse
from pathlib import Path
WEIGHTS = Path(__file__).resolve().parent.parent / "weights"
ap = argparse.ArgumentParser(); ap.add_argument("mode"); ap.add_argument("a"); ap.add_argument("b", nargs="?")
ap.add_argument("--arch", default="efficientnet_b0"); ap.add_argument("--epochs", type=int, default=3); n = ap.parse_args()
os.makedirs(WEIGHTS, exist_ok=True)
if n.mode == "frames":
    import cv2; os.makedirs(n.b, exist_ok=True); fc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    for v in glob.glob(n.a + "/*"):
        cap = cv2.VideoCapture(v); k = 0
        while True:
            ok, f = cap.read()
            if not ok: break
            k += 1
            if k % 10: continue
            fs = fc.detectMultiScale(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), 1.2, 5)
            if len(fs): x, y, w, h = fs[0]; cv2.imwrite(f"{n.b}/{os.path.basename(v)}_{k}.jpg", f[y:y+h, x:x+w])
elif n.mode == "image":
    import torch, timm, torchvision.transforms as T
    from torchvision.datasets import ImageFolder
    ds = ImageFolder(n.a, T.Compose([T.Resize((299, 299)), T.RandomHorizontalFlip(), T.ToTensor(), T.Normalize([.5] * 3, [.5] * 3)]))
    fake = ds.class_to_idx["fake"]; dl = torch.utils.data.DataLoader(ds, 32, shuffle=True)
    m = timm.create_model(n.arch, pretrained=True, num_classes=1); opt = torch.optim.AdamW(m.parameters(), 1e-4)
    for e in range(n.epochs):
        for x, y in dl:
            l = torch.nn.functional.binary_cross_entropy_with_logits(m(x)[:, 0], (y == fake).float()); opt.zero_grad(); l.backward(); opt.step()
        print("epoch", e, "loss", float(l))
    torch.save(m.state_dict(), WEIGHTS / f"{n.arch}.pt")
elif n.mode == "audio":
    import torch, librosa
    from transformers import AutoFeatureExtractor, Wav2Vec2ForSequenceClassification
    fe = AutoFeatureExtractor.from_pretrained("facebook/wav2vec2-base")
    m = Wav2Vec2ForSequenceClassification.from_pretrained("facebook/wav2vec2-base", num_labels=2); opt = torch.optim.AdamW(m.parameters(), 2e-5)
    items = [(f, 0) for f in glob.glob(n.a + "/real/*.wav")] + [(f, 1) for f in glob.glob(n.a + "/fake/*.wav")]
    for e in range(n.epochs):
        for f, y in __import__("random").sample(items, len(items)):
            w, _ = librosa.load(f, sr=16000, duration=4); x = fe(w, sampling_rate=16000, return_tensors="pt")
            l = m(**x, labels=torch.tensor([y])).loss; opt.zero_grad(); l.backward(); opt.step()
        print("epoch", e, "loss", float(l))
    m.save_pretrained(WEIGHTS / "wav2vec2"); fe.save_pretrained(WEIGHTS / "wav2vec2")
