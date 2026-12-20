# TruthLens AI: Deepfake and Fake Media Detector

Checks whether an image, video, audio clip, document, web page or piece of source code is authentic or AI generated / manipulated.

## Run
    python -m venv venv && venv\Scripts\activate      (Linux/Mac: source venv/bin/activate)
    pip install -r requirements.txt
    uvicorn backend.main:app --reload          -> http://127.0.0.1:8000   (run from the repository root)

Easy start on Windows: double-click run.bat, then open http://127.0.0.1:8000

Works immediately with built-in forensic analysis. No internet is needed for the website itself (React is bundled in frontend/assets/vendor).

## Pages
| URL | Page |
| --- | --- |
| `/` | Analyze: upload a file, paste a link, or paste text / code. Results, heatmap, PDF report, recent checks |
| `/how-it-works` | Method, checks per media type, score scale, live model status, supported formats |
| `/about` | Project, features, tech stack, team |

## What is analysed
| Input | Formats | Checks |
| --- | --- | --- |
| Image | jpg, png, webp, gif, bmp, tiff, avif | Error level analysis, frequency spectrum, EXIF / generator tags / C2PA, AI output sizes, ViT, EfficientNet, XceptionNet |
| Video | mp4, mov, avi, mkv, webm, wmv, flv, 3gp, mpeg | Frame forensics, face boundary (face swap), temporal consistency, lip sync, CNN frame models |
| Audio | wav, mp3, flac, m4a, ogg, opus, aac, wma, aiff | Pitch flatness, loudness dynamics, high frequency detail, mel spectrogram, wav2vec2 |
| Writing | txt, md, pdf, docx, pasted text, web page links | Sentence burstiness, AI phrase markers, paragraph uniformity, chatbot formatting, human traces, RoBERTa |
| Code | py, ipynb, js, ts, java, c, cpp, cs, go, rs, php, html, css, sql and more | Comment density and style, boilerplate, naming, formatting uniformity, human traces (TODO, debug prints) |

Files with an unknown extension are identified from their content.

## API
| Method | Path | Body |
| --- | --- | --- |
| POST | `/api/analyze` | multipart `file` |
| POST | `/api/analyze-text` | form `text`, `mode` = auto / text / code |
| POST | `/api/analyze-url` | form `url` (direct file, YouTube / Instagram / TikTok / X, or a web page) |
| GET | `/api/result/{id}` | reopen a result (kept 1 hour) |
| GET | `/api/report/{id}` | PDF report |
| GET | `/api/status` | formats, upload limit, which models are loaded |

## Turn on the AI models
- Vision Transformer (images) and RoBERTa (text), pretrained:  set USE_HF=1
- EfficientNet / XceptionNet (train on FaceForensics++ / DFDC):
      python backend/train.py frames videos/real data/ff/real ; python backend/train.py frames videos/fake data/ff/fake
      python backend/train.py image data/ff --arch efficientnet_b0 ; python backend/train.py image data/ff --arch legacy_xception
- wav2vec2 voice-clone detector (ASVspoof):  python backend/train.py audio data/asv   (folders real/ and fake/)

Weights are saved in weights/ and loaded automatically on the next server start. The How it works page shows which models are active.

## Settings
- `MAX_UPLOAD_MB` upload limit (default 50)
- `DF_MODEL` / `TEXT_MODEL` Hugging Face model ids used when USE_HF=1

For demos, upload short clip files; YouTube links can be blocked by YouTube.
