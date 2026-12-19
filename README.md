# TruthLens AI - Deepfake & Fake Media Detector
## Run
    python -m venv venv && venv\Scripts\activate      (Linux/Mac: source venv/bin/activate)
    pip install -r requirements.txt
    uvicorn main:app --reload          -> http://127.0.0.1:8000
Works immediately with built-in forensic analysis (ELA, FFT, metadata, face/lip-sync checks).
## Turn on the AI models
- Vision Transformer (pretrained, images):  set USE_HF=1
- EfficientNet / XceptionNet (train on FaceForensics++ / DFDC):
      python train.py frames videos/real data/ff/real ; python train.py frames videos/fake data/ff/fake
      python train.py image data/ff --arch efficientnet_b0 ; python train.py image data/ff --arch legacy_xception
- wav2vec2 voice-clone detector (ASVspoof):  python train.py audio data/asv   (folders real/ and fake/)
Weights are saved in weights/ and loaded automatically on the next server start.
## Easy start (Windows)
Double-click run.bat, then open http://127.0.0.1:8000
For demos, upload short clip files; YouTube links can be blocked by YouTube.
