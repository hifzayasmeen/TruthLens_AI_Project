# TruthLens AI: Deepfake and Fake Media Detector

Checks whether an image, video, audio clip, document, web page or piece of source code is authentic or AI generated / manipulated.

## Run
    python -m venv venv && venv\Scripts\activate      (Linux/Mac: source venv/bin/activate)
    pip install -r requirements.txt
    uvicorn backend.main:app --reload          -> http://127.0.0.1:8000   (run from the repository root)

Easy start on Windows: double-click run.bat, then open http://127.0.0.1:8000

Works immediately with built-in forensic analysis. No internet is needed for the website itself (React is bundled in frontend/assets/vendor).

## Deploy on Vercel
The repository is ready for Vercel: `pyproject.toml` points Vercel to the app (`entrypoint = "backend.main:app"`) and lists a smaller set of dependencies.
- PyTorch, Transformers and librosa are left out because they do not fit in a Vercel function (500 MB). The forensic checks run without them, and audio uses `backend/audio_lite.py`, a numpy version of the librosa functions that gives the same scores.
- Vercel accepts request bodies up to 4.5 MB, so uploads are limited to 4 MB there (50 MB locally). Audio on Vercel can be WAV, FLAC, OGG or MP3.
- Results are kept in memory, so on Vercel a result link can expire sooner. The PDF report is then built from the result already shown in the browser.
- For accounts, set `SECRET_KEY`, `PUBLIC_URL` and the OAuth keys in the Vercel project's Environment Variables, and add `https://<your-domain>/auth/google/callback` and `/auth/github/callback` to the OAuth apps. Also add `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` there so accounts are kept in Supabase: without them they go to SQLite in `/tmp`, which Vercel wipes from time to time.

## Pages
| URL | Page |
| --- | --- |
| `/` | Home: what TruthLens is, supported content, the problem, how to use it, features, tech stack, target users, future scope, team |
| `/how-it-works` | Pipeline, checks per media type, score scale, live model status, supported formats, limits |
| `/analyze` | Analyze: upload a file, paste a link, or paste text / code. Results, heatmap, PDF report, recent checks |
| `/login` | Log in with Google, GitHub, or email and password |
| `/signup` | Create an account with Google, GitHub, or name, email and password |

The old `/about` address redirects to the Home page.

## Interface
- **Theme**: red and white colour scheme with a white sticky header, red hero bands, light blush sections and a maroon footer.
- **Layout**: header with the logo, centred navigation (Home, How it works, Analyze, each with an icon) and an Analyze now button. On phones the navigation folds into a menu button. Four column footer with page, check and project links that stacks on small screens. Cards in every section sit in centred grids of equal width.
- **Home page**: red hero with an illustration and quick stats, followed by sections on what TruthLens is, what you can check, why it matters, how to use it, what you get, technology, audience, future scope and the team.
- **Analyze page**: short red hero, then an input card with three tabs:
  - *Upload file*: drag and drop or browse, up to 50 MB. An image can also be pasted with Ctrl+V.
  - *Paste link*: search style bar with clear button for YouTube, Instagram, TikTok, X, Facebook, Vimeo, direct file links and news articles.
  - *Text or code*: text area with word count, automatic or manual type selection and Ctrl+Enter to submit.
- **Progress**: spinner with the current stage, elapsed time and a Cancel button.
- **Result view**:
  - score ring with a coloured verdict badge and a red / amber / green score scale
  - signal breakdown card with one bar per check
  - "Why this result" card with numbered findings
  - evidence card: error level heatmap (images), most suspicious frame and frame score timeline (video), spectrogram (audio), or annotated text / code with flagged lines highlighted
  - file details card with metadata and SHA-256 hash
  - Download PDF report, Copy result link (`/analyze?r=<id>`) and New check buttons
- **Content type cards**: Images, Video, Audio, Writing and Code cards that jump to the right input tab.
- **Recent checks**: the last 15 results are kept in the browser (localStorage) and can be reopened for 1 hour while the server runs.
- **Assets**: icons (`frontend/assets/icons.svg`) and illustrations (`frontend/assets/img/`) are local SVG files, so the site works offline.

- **Account**: the header shows *Log in* to visitors. Once logged in it shows the user's picture (or initials) and first name, with a menu that lists the email, how they signed in and a *Log out* button. The login and sign up pages have Google and GitHub buttons, a show password toggle, a password strength meter on sign up, and return the user to the page they came from (`?next=`).

After pulling UI changes, press Ctrl+F5 once so the browser loads the new styles.

## Project structure
    backend/     FastAPI app (main.py), accounts and OAuth (auth.py), analyzers, models, PDF report, training script
    frontend/    index.html (Home), how-it-works.html, analyze.html, login.html, signup.html
      assets/    site.css, site.js, analyze.js (React + htm), auth.js, icons.svg, img/, vendor/ (React)
    data/        SQLite user database (created on first use, not committed)
    weights/     trained model weights (created by train.py, not committed)
    run.bat      one click start on Windows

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
| GET | `/api/auth/me` | the logged in user (or `null`) and which OAuth providers are set up |
| POST | `/api/auth/signup` | JSON `name`, `email`, `password` (8+ characters) |
| POST | `/api/auth/login` | JSON `email`, `password` |
| POST | `/api/auth/logout` | ends the session |
| GET | `/auth/google`, `/auth/github` | start OAuth sign in (`?next=/page` to return there) |
| GET | `/auth/{provider}/callback` | OAuth redirect URI to register with Google / GitHub |

## Turn on the AI models
- Vision Transformer (images) and RoBERTa (text), pretrained:  set USE_HF=1
- EfficientNet / XceptionNet (train on FaceForensics++ / DFDC):
      python backend/train.py frames videos/real data/ff/real ; python backend/train.py frames videos/fake data/ff/fake
      python backend/train.py image data/ff --arch efficientnet_b0 ; python backend/train.py image data/ff --arch legacy_xception
- wav2vec2 voice-clone detector (ASVspoof):  python backend/train.py audio data/asv   (folders real/ and fake/)

Weights are saved in weights/ and loaded automatically on the next server start. The How it works page shows which models are active.

## Accounts and OAuth
Users can sign up with email and password, or sign in with Google or GitHub (OAuth 2.0 authorization code flow with `state` and PKCE). Checking files does not need an account.

1. Copy `.env.example` to `.env` (it is read automatically and ignored by git).
2. Set `SECRET_KEY` to a long random string: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
3. Supabase (recommended): set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` from *Project Settings -> API Keys*. In *Authentication -> URL Configuration* add `http://127.0.0.1:8000/**` and `https://<your-domain>/**` to *Redirect URLs*, so confirmation emails and Google / GitHub sign in come back to this site. To use Google or GitHub through Supabase, turn them on under *Authentication -> Sign In / Providers* (their callback URL is `https://<project>.supabase.co/auth/v1/callback`); then steps 4 and 5 are not needed.
4. Google: in [Google Cloud Console](https://console.cloud.google.com/apis/credentials) create an *OAuth client ID* of type *Web application* with the redirect URI `http://127.0.0.1:8000/auth/google/callback`. Put the id and secret in `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`.
5. GitHub: in [GitHub Developer settings](https://github.com/settings/developers) create an *OAuth App* with the callback URL `http://127.0.0.1:8000/auth/github/callback`. Put the id and secret in `GITHUB_CLIENT_ID` / `GITHUB_CLIENT_SECRET`.
6. Restart the server. A provider without keys shows a faded button that explains it is not set up, and email sign up keeps working.

Open the site at `http://127.0.0.1:8000` (not `localhost`) so the address matches the registered redirect URI.

How it works:
- With Supabase set up, accounts live in Supabase Auth. Supabase checks the password and, if *Confirm email* is on (the default), new users must open the link it emails before they can log in. Supabase's built in email service sends only a few emails an hour: for real use set up your own SMTP in *Authentication -> Emails*, or turn *Confirm email* off.
- Without Supabase, and for Google / GitHub logins that use the direct keys, accounts are stored in SQLite (`data/truthlens.db`). Passwords are salted scrypt hashes.
- The session is a signed, HttpOnly, SameSite=Lax cookie that lasts 30 days.
- A Google or GitHub login with a verified email joins the existing account with that email. If that account was made with the sign up form, where the email is never confirmed, its password is removed. Otherwise someone who signed up with another person's email could keep a way into their account.
- After 10 failed logins for one email or one IP address, logins are refused for 15 minutes.
- To make a route members only, add `user: dict = Depends(auth.require_user)` to it in `backend/main.py`.

## Settings
- `MAX_UPLOAD_MB` upload limit (default 50)
- `SECRET_KEY`, `PUBLIC_URL`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `DATABASE_PATH` accounts, see above and `.env.example`
- `DF_MODEL` / `TEXT_MODEL` Hugging Face model ids used when USE_HF=1

For demos, upload short clip files; YouTube links can be blocked by YouTube.
