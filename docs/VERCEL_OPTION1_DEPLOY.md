# Creator Studio AI — Option 1 Production Deployment Guide (Vercel Web UI + Local PC Engine)

Is architecture me **lakho-crore users** bina kisi heavy cloud GPU/video server bill ke app chala sakte hain:
- **Online (Vercel):** React Studio UI + 1-Click **"Continue with Google"** OAuth Relay (`api/oauth/google/*`)
- **Har User ke PC par (Local Engine):** `CreatorStudioAI.exe` (`http://127.0.0.1:3000`) — FFmpeg video rendering, GPU acceleration, Faster-Whisper, specific folder exports (`Documents\AI Video Editor` ya custom folder), OBS Studio (`127.0.0.1:4455`), aur direct YouTube upload.
- **Per-User Privacy (BYOK):** Har user apni free Gemini API key browser me dalta hai aur apna khud ka Google/YouTube account & channel connect karta hai.

---

## Step 1: Google Cloud Console Setup (Owner sirf 1 baar karega)

1. [Google Cloud Console](https://console.cloud.google.com/) me ek project banayein.
2. **APIs & Services -> Library** me jaakar **YouTube Data API v3** enable karein.
3. **OAuth Consent Screen** configure karein:
   - User Type: **External**
   - Required Scopes add karein:
     - `https://www.googleapis.com/auth/youtube.upload`
     - `https://www.googleapis.com/auth/youtube.readonly`
     - `https://www.googleapis.com/auth/youtube.force-ssl`
   - Testing ke dauran apne test Gmail IDs add karein.
   - **Lakho public users ke liye:** Publishing status ko **"Testing"** se **"In Production"** par publish karein aur Google App Verification complete karein (tabhi koi bhi public user bina 100-user limit ke login kar sakega).
4. **Credentials -> Create Credentials -> OAuth Client ID (Web Application)** banayein:
   - **Authorized Redirect URI:**
     `https://<aapka-vercel-domain>/api/oauth/google/callback`
   - Yahan se `Client ID` aur `Client Secret` copy kar lein.

---

## Step 2: Desktop PC Engine ZIP Banayein aur Host Karein

1. Apne Windows PC par release build aur ZIP archive banayein:
   ```powershell
   .\.venv\Scripts\python.exe desktop\build_exe.py --zip
   ```
   Output file banegi: `dist_windows\CreatorStudioAI-Windows-x64.zip`
2. Is ZIP ko **GitHub Releases** (free up to 2 GB/file) ya **Cloudflare R2 / CDN** par upload karein aur direct `.zip` download URL copy karein.
   *(Engine chalane ke liye user sirf `CreatorStudioAI.exe` double-click karega — ya bina extra window khole background me chalane ke liye `CreatorStudioAI.exe --engine-only` use kar sakta hai.)*

---

## Step 3: Vercel Par Deploy Karein

1. GitHub repository ko Vercel se import karein (`vercel.json` root par already configured hai).
2. Vercel Project Settings -> **Environment Variables** me add karein:
   - `GOOGLE_CLIENT_ID` = `<aapka Google OAuth Client ID>`
   - `GOOGLE_CLIENT_SECRET` = `<aapka Google OAuth Client Secret>` *(Vercel server-side only; kabhi `VITE_` prefix na lagayein)*
   - `OAUTH_STATE_SECRET` = `<koi bhi 32+ char random secret string>`
   - `VITE_ENGINE_DOWNLOAD_URL` = `<Step 2 wala CreatorStudioAI-Windows-x64.zip direct URL>`
3. **Deploy** click karein!

---

## End-User Experience (Har Naye User ke Liye)

1. User aapki Vercel website kholta hai -> Modal me **"Download Windows PC Engine (.zip / .exe)"** par click karta hai aur `CreatorStudioAI.exe` run karta hai.
2. Website har 2.5 seconds me `http://127.0.0.1:3000` check karke **apne aap connect** ho jati hai.
3. User apni free **Gemini API Key** dalta hai (`Save My Gemini Key`).
4. User **"Continue with Google"** par click karta hai (bina koi Client ID/Secret dale!) -> apna Google account & YouTube channel select karta hai.
5. Saari video editing, 9:16 shorts, cuts/transitions/SFX, particular folder export, OBS live capture, aur YouTube upload & schedule user ke apne PC par seamlessly chalte hain!
