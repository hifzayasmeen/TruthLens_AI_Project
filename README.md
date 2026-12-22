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
- Set `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` and `SECRET_KEY` in the Vercel project's Environment Variables (Production and Preview), then redeploy. Without Supabase, accounts fall back to SQLite in `/tmp`, which Vercel wipes from time to time, and profiles and history are not available.
- Deploy with `vercel --prod` from the repository root. The Vercel project is not connected to GitHub, so a push alone does not deploy.
- Uploads above 40 megapixels are refused before decoding, and the error level analysis works in compact number types, so a 24 megapixel photo needs about 260 MB of memory.

## Pages
| URL | Page |
| --- | --- |
| `/` | Home: what TruthLens is, supported content, the problem, how to use it, features, tech stack, target users, future scope, team |
| `/how-it-works` | Pipeline, checks per media type, score scale, live model status, supported formats, limits |
| `/analyze` | Analyze: upload a file, paste a link, or paste text / code. Results, heatmap, PDF report, recent checks |
| `/login` | Log in with Google, or email and password. Has a *Forgot password?* link |
| `/signup` | Create an account with Google, or name, email and password |
| `/reset-password` | Ask for a password reset email, then choose a new password from the link |
| `/profile` | Profile settings: name, photo, password, saved history and account options (logged in users) |
| `/auth/callback` | Where Supabase sends the browser back after Google sign in and after email links |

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
- **Recent checks**: for logged in users this is their saved account history, which only they can see. Visitors get the last 15 results in the browser (localStorage), which can be reopened for 1 hour while the server runs.
- **Errors**: a damaged, empty, silent, password protected or unsupported file gets a clear message (HTTP 400) instead of a server error.
- **Assets**: icons (`frontend/assets/icons.svg`) and illustrations (`frontend/assets/img/`) are local SVG files, so the site works offline.

- **Account**: the header shows *Log in* to visitors. Once logged in it shows the user's picture (or initials) and first name, with a menu that lists the email and how they signed in, links to *Profile settings*, *My history* and *Analyze a file*, and a *Log out* button. The login and sign up pages have a Google button, a show password toggle, a password strength meter on sign up, and return the user to the page they came from (`?next=`).
- **Profile settings** (`/profile`):
  - *Your details*: change the display name, upload a profile photo (cropped to a square) or remove it, and see the member since date.
  - *Password*: change it with the current password, which signs out other devices, or get a reset link by email. Google users can use the link to add a password.
  - *Your history*: totals for likely real, unclear and likely fake, and every saved check with Open and Delete, plus Delete all.
  - *Privacy and account*: download my data (JSON), sign out of all devices, and delete the account after typing DELETE.

After pulling UI changes, press Ctrl+F5 once so the browser loads the new styles.

## Project structure
    backend/     FastAPI app (main.py), accounts and sign in (auth.py), profile and history (profile.py),
                 analyzers, models, PDF report, training script
    frontend/    index.html (Home), how-it-works.html, analyze.html, login.html, signup.html,
                 reset-password.html, profile.html, auth-callback.html
      assets/    site.css, site.js, analyze.js (React + htm), auth.js, profile.js, supabase.js, icons.svg, img/,
                 vendor/ (React, supabase-js)
    supabase/    schema.sql: history table, photo bucket, account deletion and their security rules
    data/        SQLite user database when Supabase is not set up (created on first use, not committed)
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
| POST | `/api/report` | JSON result, returns its PDF (used when the server no longer holds the result) |
| GET | `/api/auth/me` | the logged in user (or `null`) and whether Google sign in is available |
| GET | `/api/auth/config` | public Supabase URL and publishable key for the browser |
| POST | `/api/auth/signup` | JSON `name`, `email`, `password` (8+ characters) |
| POST | `/api/auth/login` | JSON `email`, `password` |
| POST | `/api/auth/supabase` | JSON session from `/auth/callback` after Google sign in |
| POST | `/api/auth/forgot` | JSON `email`, sends a password reset link |
| POST | `/api/auth/reset` | JSON session from the reset link and the new `password` |
| POST | `/api/auth/logout` | ends the session here and at Supabase |
| GET | `/api/profile` | account details (member since, sign in method) and history totals |
| PATCH | `/api/profile` | JSON `name` |
| POST, DELETE | `/api/profile/avatar` | upload (multipart `file`) or remove the profile photo |
| POST | `/api/profile/password` | JSON `current_password`, `new_password` |
| GET | `/api/profile/export` | all account data and history as a JSON download |
| POST | `/api/profile/signout-all` | ends every session of the account |
| POST | `/api/profile/delete` | JSON `confirm` = `DELETE`, removes the account, photo and history |
| GET | `/api/history` | the user's saved checks, newest first |
| GET, DELETE | `/api/history/{id}` | open or delete one saved check |
| DELETE | `/api/history` | delete the whole history |

Errors always come back as JSON `{"detail": "..."}`: 400 for a problem with the input, 401 when a login is needed, 413 for files that are too large, 422 for a missing form field, 502 or 504 when a link cannot be downloaded, and 500 for a server fault (logged with its traceback).

## Turn on the AI models
- Vision Transformer (images) and RoBERTa (text), pretrained:  set USE_HF=1
- EfficientNet / XceptionNet (train on FaceForensics++ / DFDC):
      python backend/train.py frames videos/real data/ff/real ; python backend/train.py frames videos/fake data/ff/fake
      python backend/train.py image data/ff --arch efficientnet_b0 ; python backend/train.py image data/ff --arch legacy_xception
- wav2vec2 voice-clone detector (ASVspoof):  python backend/train.py audio data/asv   (folders real/ and fake/)

Weights are saved in weights/ and loaded automatically on the next server start. The How it works page shows which models are active.

## Accounts, Supabase and profiles
Checking files does not need an account. Logged in users also get profile settings and a saved history.

### Setup
1. Copy `.env.example` to `.env` (it is read automatically and ignored by git).
2. Set `SECRET_KEY` to a long random string: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
3. Set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` from *Project Settings > API Keys* in Supabase. The publishable key is meant to be public. Never put the secret key (`sb_secret_...`) in this project.
4. In the Supabase *SQL Editor*, paste and run [`supabase/schema.sql`](supabase/schema.sql). It creates the history table, the profile photo bucket and the account deletion function with their security rules. Running it again is safe, so run it again after updating TruthLens.
5. In *Authentication > URL Configuration*, set the *Site URL* to your site and add `http://127.0.0.1:8000/auth/callback` and `https://<your-domain>/auth/callback` to *Redirect URLs*. Google sign in, email confirmation and password reset links all come back through this address.
6. Google sign in: turn on Google under *Authentication > Sign In / Providers* and paste the client ID and secret from [Google Cloud Console](https://console.cloud.google.com/apis/credentials) there, not in `.env`. In Google Cloud, add `https://<project>.supabase.co/auth/v1/callback` as an authorized redirect URI.
7. Restart the server and open `http://127.0.0.1:8000`.

### How it works
- **Sign in**: email and password go through Supabase Auth. Google sign in runs in the browser with supabase-js (`signInWithOAuth`, PKCE flow), and `/auth/callback` hands the session to the server.
- **Session**: a signed, HttpOnly, SameSite=Lax cookie that lasts 30 days. It holds the user's Supabase tokens, which the server renews before they expire. Logout ends the session at Supabase too.
- **Private history**: every check a logged in user runs is saved to the `analyses` table. The server reads and writes it with the user's own token, and row level security only lets each user reach their own rows. The heatmap image is not stored, so a reopened result shows everything except the heatmap.
- **Profile photos**: resized to a 256 px JPEG and stored in the public `avatars` bucket, in a folder that only its owner can write to.
- **Passwords**: changing the password needs the current one and signs out other devices. A reset link works the same way and logs the user in afterwards. The reset request gives the same answer whether or not an email has an account.
- **Delete account**: removes the photo, then calls `delete_my_account()`, which deletes only the caller. Their history goes with it.
- **Email**: with *Confirm email* on (the default), new users must open the link Supabase emails before they can log in. Supabase's built in email service sends only a few emails an hour, so for real use set up your own SMTP in *Authentication > Emails*, or turn *Confirm email* off.
- **Limits**: after 10 failed logins or reset requests for one email or one IP address in 15 minutes, further attempts are refused.
- **Without Supabase**: accounts are stored in SQLite (`data/truthlens.db`) with salted scrypt password hashes, and Google sign in uses `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` directly (redirect URI `http://127.0.0.1:8000/auth/google/callback`). Profiles and history need Supabase.
- To make a route members only, add `user: dict = Depends(auth.require_user)` to it in `backend/main.py`.

## Settings
- `MAX_UPLOAD_MB` upload limit (default 50, 4 on Vercel)
- `MAX_IMAGE_PIXELS` largest image accepted (default 40000000, that is 40 megapixels)
- `SECRET_KEY`, `PUBLIC_URL`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` accounts, see above and `.env.example`
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `DATABASE_PATH` only used without Supabase
- `DF_MODEL` / `TEXT_MODEL` Hugging Face model ids used when USE_HF=1

For demos, upload short clip files; YouTube links can be blocked by YouTube.
