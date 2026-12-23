# HTML to MP4 Converter

A modern Windows desktop utility that automatically converts local HTML animations (CSS `@keyframes`, Web Animations API, JavaScript `requestAnimationFrame` / Canvas / timers) into crisp **H.264 MP4** videos — with **auto-duration detection**, **smart 9:16 portrait cropping**, **full-timeline caption scanning**, **expressive neural Hindi voiceover**, and **offline mood-matched background music**.

---

## Key Features & Specifications

### Video Rendering & Encoding
- **Rendering Engine:** Headless Chromium via Playwright with deterministic virtual clock stepping (`page.clock`) and Web Animations API syncing (`document.getAnimations()`).
- **Encoding:** High-quality **H.264 MP4** (`libx264`, `-crf 16`, `-preset medium`, `yuv420p`, `color_range=tv`, `+faststart`, Lanczos scaling).
- **Supported Resolutions:**
  - **16:9 Landscape:** `720p (1280×720)`, `1080p (1920×1080)`, `1440p (2560×1440)`, `4K (3840×2160)`
  - **9:16 Vertical (Reels / Shorts):** `720p 9:16 (720×1280)`, `1080p 9:16 (1080×1920)`, `1440p 9:16 (1440×2560)`, `4K 9:16 (2160×3840)`
- **Smart 9:16 Frame Auto-Crop:** When a 9:16 preset is chosen, the app scans a `1920×1080` viewport for a framed portrait/reel stage container and crops it **at native high DPI** (`device_scale_factor = target_height / box_height`) — removing sidebars and outer text without losing sharpness. Responsive full-viewport 9:16 HTML files render natively at the target resolution.
- **Frame Rates (FPS):** `24`, `30`, `60`.
- **Frame Capture Quality:** JPEG quality `97` saved incrementally to a temporary folder and automatically cleaned up after conversion.
- **Local Assets Supported:** Local `.html` / `.htm`, CSS, JavaScript, images, and local fonts. Original HTML files are never modified.

### Automatic Duration & Caption Scanning
- **Auto-Duration Detection (with Loop Return):**
  - Automatically scans the HTML file when you select it (or click **Auto**).
  - Watches for **first-frame/scene loop return** — as soon as the first frame reappears after playing other scenes, that exact timestamp is used as the video length.
  - Also considers finite Web Animations durations, inline script hints (`duration`, `setTimeout`, cue arrays), and last visual/caption change.
- **Captions / Subtitles Only:**
  - Loops through the **entire animation timeline** (`0s` → full duration) to capture captions that appear later via CSS or JavaScript.
  - Filters out page headings, static UI labels, and timers/counters (`0.20 s`, `%`, symbols).
  - Deduplicates repeated frames and merges progressive/typewriter updates so each caption is spoken once in order.

### Hindi Voiceover (Text-to-Speech)
- **Voices (via `edge-tts` neural voices):**
  - **Swara** — Hindi Female (`hi-IN-SwaraNeural`)
  - **Madhur** — Hindi Male (`hi-IN-MadhurNeural`)
- **Per-Caption Time Sync:** Synthesizes each detected caption individually, places it at the exact timestamp it appears on screen (`adelay`), and gently time-fits speech (`atempo`, capped at `1.85×` with smooth fade-out) so it finishes within its own on-screen window.
- **Emotion-Aware Prosody:** Automatically adjusts speaking `rate`, `pitch`, and `volume` per caption based on mood keywords (English, Hindi Devanagari, and Hinglish) and punctuation (`!`, `?`, `...`):
  - `happy`, `epic`, `suspense`, `emotional`, `tech`, `calm`
- **Existing Video Support:** Use **Add Audio to Existing Video...** to merge Hindi voiceover and/or background music directly onto any existing `.mp4` (`-c:v copy`, AAC `192 kbps`, `44.1 kHz`).

### Mood-Matched Background Music (100% Offline)
- Synthesizes warm stereo ambient background music locally using pure Python (`bgm_generator.py`, standard library only — no APIs, downloads, or copyright issues).
- **6 Built-in Moods:** `Calm / Inspiring`, `Emotional / Sad`, `Happy / Upbeat`, `Suspense / Thriller`, `Tech / Modern`, `Epic / Motivational` (plus **Auto-Detect from Script**).
- **Volume Presets:** `Low (12%)`, `Balanced (18%)`, `Medium (28%)`.

### Modern Dark UI & Safety
- Two-column dark slate Tkinter interface with no sidebars, accounts, or analytics.
- **Live Processing Panel:** Real-time percentage, stage badge (`AUTO-DETECTING`, `SCANNING CAPTIONS`, `GENERATING VOICE`, `CREATING MUSIC`, `CAPTURING FRAMES`, `ENCODING MP4`, `COMPLETE`), progress bar, and timestamped **Activity Log**.
- Responsive background threads with **Cancel** support.
- Prompts before overwriting an existing MP4 file.
- **Offline Requirement:**
  - Video rendering, auto-duration detection, caption scanning, and background music work **100% offline** after initial setup.
  - External `http://` / `https://` requests inside HTML are warned about and blocked during rendering.
  - Only the optional **neural Hindi voiceover** (`edge-tts`) requires an internet connection when enabled.

---

## System Requirements
- **OS:** Windows 10 / 11 (64-bit)
- **Python:** 3.10+ (with Tkinter)
- **RAM:** 8 GB minimum (16 GB recommended for 1440p / 4K)
- **Disk Space:** ~1.5 GB for `.venv`, local Chromium browser, and FFmpeg/FFprobe binaries

---

## Project Structure

```text
HTML2VideoConverter/
├── main.py                  # Modern dark GUI, conversion engine, 9:16 crop, TTS & CLI
├── bgm_generator.py         # Offline mood detector & ambient WAV music synthesizer
├── requirements.txt         # Python dependencies (playwright, pyinstaller, edge-tts)
├── setup.bat                # Creates .venv, installs packages, local Chromium & FFmpeg
├── run.bat                  # Launches the desktop app
├── build.bat                # Builds standalone Windows executable via PyInstaller
├── sample_animation.html    # Offline test file (CSS + JS animation)
├── .gitignore
└── README.md
```

---

## Setup & Installation

1. Clone this repository:
   ```bat
   git clone <your-repo-url>
   cd HTML2VideoConverter
   ```
2. Run first-time setup (downloads Python packages, local Chromium into `browsers\`, and FFmpeg/FFprobe into `ffmpeg\`):
   ```bat
   setup.bat
   ```
   *(After setup finishes, video conversion and background music work completely offline.)*

---

## How to Use

### Desktop App (Recommended)
1. Double-click **`run.bat`**.
2. Click **Select HTML** and choose an `.html` or `.htm` file.
   - The app automatically probes the timeline, detects the ideal duration (including loop return), and loads any captions/subtitles.
3. Adjust settings if needed:
   - **Duration (sec)** — auto-filled (or click **Auto** to re-scan, or enter manually).
   - **Resolution** — choose `16:9` or `9:16` (portrait).
   - **FPS** — `24`, `30`, or `60`.
   - **Output Folder** — where the MP4 will be saved.
4. *(Optional)* **Hindi Voiceover & Background Music:**
   - Check **Add Hindi Voiceover (Captions Only)**, pick **Swara (Female)** or **Madhur (Male)**, and review/edit the scanned captions (or click **Scan Captions (Full Timeline)**).
   - Check **Add Suitable Background Music (Offline)** and pick **Auto-Detect from Script** (or a specific mood) and volume.
5. Click **`CONVERT TO MP4`**.
6. Watch real-time progress in the **Live Processing** panel on the right.
7. When complete, click **Open Video**.

### Optional: Add Audio to an Existing Video
1. Enable **Add Hindi Voiceover** (with script text) and/or **Add Suitable Background Music**.
2. Click **Add Audio to Existing Video...** and select any existing `.mp4`.
3. Output is saved as `<name>_audio.mp4` without re-encoding the video stream.

### Optional: Build Standalone Windows Executable
Double-click **`build.bat`** to package the app, Playwright, local Chromium runtime, and FFmpeg into:
```text
dist\HTML2MP4Converter\HTML2MP4Converter.exe
```

### Optional: CLI Mode

Auto-detect duration and captions:
```bat
.venv\Scripts\python.exe main.py --cli --detect-duration --input reel.html
```

Convert 9:16 HTML with auto-duration, time-synced emotional Hindi TTS, and mood-matched BGM:
```bat
.venv\Scripts\python.exe main.py --cli --input reel.html --output out.mp4 --resolution 1080p-9x16 --fps 30 --tts --bgm --bgm-mood auto
```

Convert 16:9 HTML offline (video only):
```bat
.venv\Scripts\python.exe main.py --cli --input sample_animation.html --output out.mp4 --duration 5 --resolution 1080p --fps 30
```

Add Hindi voiceover + background music to an existing MP4:
```bat
.venv\Scripts\python.exe main.py --cli --mux-video input.mp4 --output output_audio.mp4 --tts-text "नमस्ते दोस्तों!" --bgm --bgm-mood auto
```

---

## Dependencies
- [Playwright](https://playwright.dev/python/) (`>=1.49.0`) — headless Chromium animation rendering & DOM/caption scanning
- [FFmpeg / FFprobe](https://ffmpeg.org/) — H.264 video encoding, Lanczos scaling, audio mixing & duration inspection
- [edge-tts](https://github.com/rany2/edge-tts) (`>=7.0.0`) — optional neural Hindi voices with emotion prosody
- [PyInstaller](https://pyinstaller.org/) (`>=6.10.0`) — standalone Windows executable packaging

---

## Notes
- Large runtime folders (`.venv/`, `browsers/`, `ffmpeg/`, `dist/`, `build/`) and generated `*.mp4` files are excluded via `.gitignore`; run `setup.bat` to populate them locally.
- Video-only conversion and ambient background music are 100% offline. Neural Hindi voiceover uses `edge-tts` and requires an internet connection when enabled.
