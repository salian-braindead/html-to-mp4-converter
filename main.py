"""
HTML to MP4 Converter
A modern Windows desktop utility that renders local HTML files (including CSS
and JavaScript animations) in headless Chromium via Playwright and encodes them
into high-quality H.264 MP4 videos using FFmpeg.

Features:
- Auto-detects optimal HTML animation duration before converting.
- Scans the full animation timeline for captions/subtitles only (ignores titles/timers).
- Optional high-quality neural Hindi voiceover (Swara / Madhur via edge-tts).
- Optional mood-matched ambient background music (100% offline synthesis).
- Modern dark UI with a real-time Live Processing Log panel.
"""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import datetime
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from html.parser import HTMLParser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Optional
from urllib.parse import urlparse

from bgm_generator import MOOD_LABELS, detect_script_mood, generate_ambient_bgm


# ---------------------------------------------------------------------------
# Constants & Modern Dark Theme
# ---------------------------------------------------------------------------

APP_NAME = "HTML to MP4 Converter"
APP_SIZE = "1040x700"

COLORS = {
    "bg": "#090B0F",
    "surface": "#11151E",
    "surface_alt": "#161B26",
    "input_bg": "#181D29",
    "border": "#232B3B",
    "border_focus": "#3B82F6",
    "accent": "#3B82F6",
    "accent_hover": "#2563EB",
    "accent_soft": "#172554",
    "accent_light": "#60A5FA",
    "danger": "#F43F5E",
    "danger_hover": "#E11D48",
    "success": "#10B981",
    "success_soft": "#064E3B",
    "warning": "#F59E0B",
    "warning_soft": "#451A03",
    "text": "#F8FAFC",
    "text_soft": "#CBD5E1",
    "text_muted": "#7E8BA3",
    "disabled_bg": "#141821",
    "disabled_fg": "#475569",
    "log_bg": "#07090D",
}

FIXED_WIDTH = 1080
FIXED_HEIGHT = 1920
FIXED_RES_LABEL = "9:16 HD (1080×1920)"

RESOLUTIONS: dict[str, tuple[int, int]] = {
    FIXED_RES_LABEL: (FIXED_WIDTH, FIXED_HEIGHT),
    "720p 9:16 (720×1280)": (720, 1280),
    "1440p 9:16 (1440×2560)": (1440, 2560),
    "4K 9:16 (2160×3840)": (2160, 3840),
    "720p (1280×720)": (1280, 720),
    "1080p (1920×1080)": (1920, 1080),
}

FPS_OPTIONS = ["24", "30", "60"]

HINDI_VOICES: dict[str, str] = {
    "Swara (Hindi Female — Neural)": "hi-IN-SwaraNeural",
    "Madhur (Hindi Male — Neural)": "hi-IN-MadhurNeural",
}

BGM_VOLUMES: dict[str, float] = {
    "Low (12%)": 0.12,
    "Balanced (18%)": 0.18,
    "Medium (28%)": 0.28,
}

MOOD_LABEL_TO_KEY: dict[str, str] = {label: key for key, label in MOOD_LABELS.items()}

SUBPROCESS_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


# ---------------------------------------------------------------------------
# Path & Binary Helpers
# ---------------------------------------------------------------------------


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def configure_playwright_browsers_path() -> Optional[Path]:
    candidates: list[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        meipass = Path(sys._MEIPASS)
        candidates.append(meipass / "browsers")
        candidates.append(meipass / "ms-playwright")

    app_dir = get_app_dir()
    candidates.extend([app_dir / "browsers", app_dir / "ms-playwright"])

    for candidate in candidates:
        if candidate.is_dir():
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(candidate)
            return candidate
    return None


def _find_binary(name: str) -> Optional[str]:
    exe_name = f"{name}.exe" if sys.platform == "win32" else name
    candidates: list[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        meipass = Path(sys._MEIPASS)
        candidates.append(meipass / "ffmpeg" / exe_name)
        candidates.append(meipass / exe_name)

    app_dir = get_app_dir()
    candidates.extend(
        [
            app_dir / "ffmpeg" / exe_name,
            app_dir / "bin" / exe_name,
            app_dir / exe_name,
        ]
    )

    for path in candidates:
        if path.is_file():
            return str(path)
    return shutil.which(name)


def find_ffmpeg() -> Optional[str]:
    return _find_binary("ffmpeg")


def find_ffprobe() -> Optional[str]:
    return _find_binary("ffprobe")


def get_media_duration(media_path: Path) -> Optional[float]:
    ffprobe_exe = find_ffprobe()
    if not ffprobe_exe or not media_path.is_file():
        return None
    try:
        result = subprocess.run(
            [
                ffprobe_exe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(media_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=SUBPROCESS_FLAGS,
            timeout=15,
        )
        if result.returncode == 0 and result.stdout.strip():
            return float(result.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


# ---------------------------------------------------------------------------
# External Resource Detection
# ---------------------------------------------------------------------------

_EXTERNAL_URL_PATTERNS = [
    re.compile(r"""(?:src|href|poster|data)\s*=\s*["'](https?://[^"']+)["']""", re.IGNORECASE),
    re.compile(r"""url\(\s*["']?(https?://[^"')]+)["']?\s*\)""", re.IGNORECASE),
    re.compile(r"""@import\s+(?:url\(\s*)?["']?(https?://[^"');]+)["']?""", re.IGNORECASE),
]


def detect_external_resources(html_path: Path) -> list[str]:
    try:
        content = html_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []

    found: list[str] = []
    seen: set[str] = set()
    for pattern in _EXTERNAL_URL_PATTERNS:
        for match in pattern.finditer(content):
            url = match.group(1).strip()
            if url not in seen:
                seen.add(url)
                found.append(url)
    return found


def is_external_network_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme.lower() in {"http", "https", "ws", "wss"}


# ---------------------------------------------------------------------------
# Caption / Subtitle Scanner & Auto Duration Detection
# ---------------------------------------------------------------------------

class ConversionCancelled(Exception):
    """Raised when the user cancels an active operation."""


class _VisibleTextExtractor(HTMLParser):
    _SKIP_TAGS = {"script", "style", "noscript", "svg", "head", "template"}
    _BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
        elif tag in self._BLOCK_TAGS and self._skip_depth == 0:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag in self._BLOCK_TAGS and self._skip_depth == 0:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            cleaned = data.strip()
            if cleaned:
                self._chunks.append(cleaned + " ")

    def get_text(self) -> str:
        raw = "".join(self._chunks)
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.splitlines()]
        return ". ".join(line for line in lines if line)


def extract_visible_text_from_html(html_path: Path) -> str:
    content = html_path.read_text(encoding="utf-8", errors="ignore")
    parser = _VisibleTextExtractor()
    parser.feed(content)
    parser.close()
    text = parser.get_text()
    return re.sub(r"([.!?।])\s*\.", r"\1", text).strip()


_NOISE_TEXT_RE = re.compile(
    r"^[\s\d:.,/%+\-×÷*()\[\]{}|•·→←↑↓►▶▪▸✓✔★☆]+$"
    r"|^\d+(?:\.\d+)?\s*(?:s|sec|secs|ms|min|fps|px|%|deg)$",
    re.IGNORECASE,
)


def _normalize_caption_key(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _is_noise_text(text: str) -> bool:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if len(cleaned) < 2:
        return True
    return bool(_NOISE_TEXT_RE.match(cleaned))


def _merge_caption_sequence(cues: list[dict]) -> list[dict]:
    merged: list[dict] = []
    for cue in cues:
        text = re.sub(r"\s+", " ", cue["text"]).strip()
        if _is_noise_text(text):
            continue
        key = _normalize_caption_key(text)

        if not merged:
            merged.append({"start": cue["start"], "end": cue["end"], "text": text})
            continue

        prev = merged[-1]
        prev_key = _normalize_caption_key(prev["text"])

        if key == prev_key:
            prev["end"] = cue["end"]
            continue

        if key.startswith(prev_key) and (cue["start"] - prev["end"]) <= 1.2:
            prev["text"] = text
            prev["end"] = cue["end"]
            continue

        if prev_key.startswith(key) and (cue["start"] - prev["end"]) <= 0.6:
            continue

        if any(_normalize_caption_key(m["text"]) == key and (cue["start"] - m["end"]) < 2.0 for m in merged[-3:]):
            continue

        merged.append({"start": cue["start"], "end": cue["end"], "text": text})

    return merged


def _estimate_script_duration_hint(html_path: Path) -> Optional[float]:
    """Quick static scan for explicit durations or cue timestamps in inline JS."""
    try:
        raw = html_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None

    hints: list[float] = []

    # e.g., duration: 15, TOTAL_DURATION = 20, totalDuration = 12.5
    for m in re.finditer(
        r"""\b(?:total[_]?duration|video[_]?duration|DURATION|duration_sec|endTime|end_time)\s*[:=]\s*(\d+(?:\.\d+)?)""",
        raw,
        re.IGNORECASE,
    ):
        val = float(m.group(1))
        if 1.0 <= val <= 300.0:
            hints.append(val)
        elif 1000.0 <= val <= 300000.0:
            hints.append(val / 1000.0)

    # e.g., { t: 4.8, text: "..." } or start: 6.5, end: 9.0
    for m in re.finditer(r"""\b(?:t|time|start|end|at|delay)\s*:\s*(\d+(?:\.\d+)?)""", raw):
        val = float(m.group(1))
        if 0.5 <= val <= 180.0:
            hints.append(val + 1.5)
        elif 1000.0 <= val <= 180000.0:
            hints.append((val / 1000.0) + 1.5)

    # e.g., setTimeout(..., 8500)
    for m in re.finditer(r"""setTimeout\s*\([^,]+,\s*(\d+(?:\.\d+)?)\s*\)""", raw):
        val = float(m.group(1))
        if 1000.0 <= val <= 180000.0:
            hints.append((val / 1000.0) + 1.2)

    return max(hints) if hints else None


_SYNC_ANIMATIONS_JS = """(targetMs) => {
    try {
        const animations = document.getAnimations({ subtree: true });
        for (const anim of animations) {
            try {
                anim.pause();
                anim.currentTime = targetMs;
            } catch (_) {}
        }
    } catch (_) {}
}"""

_EXTRACT_VISIBLE_CAPTIONS_JS = """() => {
    const CAPTION_RE = /(?:^|[\\s_-])(caption|captions|subtitle|subtitles|sub|subs|cc|lyric|lyrics|narration|transcript|voiceover|teleprompter|cue|srt|vtt)(?:$|[\\s_-])/i;

    function effectiveOpacity(el) {
        let opacity = 1;
        let cur = el;
        while (cur && cur.nodeType === 1) {
            const style = window.getComputedStyle(cur);
            if (style.display === "none" || style.visibility === "hidden") return 0;
            const op = parseFloat(style.opacity);
            if (!Number.isNaN(op)) opacity *= op;
            if (opacity <= 0.15) return 0;
            cur = cur.parentElement;
        }
        return opacity;
    }

    function isVisible(el) {
        const rect = el.getBoundingClientRect();
        if (rect.width <= 1 || rect.height <= 1) return false;
        if (rect.bottom < 0 || rect.top > window.innerHeight) return false;
        if (rect.right < 0 || rect.left > window.innerWidth) return false;
        return effectiveOpacity(el) > 0.15;
    }

    function isCaptionElement(el) {
        const attrs = [
            el.id || "",
            typeof el.className === "string" ? el.className : "",
            el.getAttribute("role") || "",
            el.getAttribute("data-testid") || "",
            el.getAttribute("data-role") || "",
        ].join(" ");
        if (CAPTION_RE.test(attrs)) return true;
        if (el.hasAttribute("data-caption") || el.hasAttribute("data-subtitle")) return true;
        if (el.getAttribute("aria-live") === "polite" || el.getAttribute("aria-live") === "assertive") return true;
        return false;
    }

    function directVisibleText(el) {
        return (el.innerText || el.textContent || "").replace(/\\s+/g, " ").trim();
    }

    const explicitTexts = [];
    const candidates = document.querySelectorAll("[id],[class],[role],[data-caption],[data-subtitle],[aria-live]");
    const matched = [];
    for (const el of candidates) {
        if (["SCRIPT", "STYLE", "NOSCRIPT", "SVG", "HEAD"].includes(el.tagName)) continue;
        if (!isCaptionElement(el)) continue;
        if (!isVisible(el)) continue;
        matched.push(el);
    }

    for (const el of matched) {
        const hasMatchedChild = matched.some((other) => other !== el && el.contains(other));
        if (hasMatchedChild) continue;
        const txt = directVisibleText(el);
        if (txt) explicitTexts.push(txt);
    }

    const fallbackTexts = [];
    if (explicitTexts.length === 0) {
        const all = document.body ? document.body.querySelectorAll("*") : [];
        const leaves = [];
        for (const el of all) {
            if (["SCRIPT", "STYLE", "NOSCRIPT", "SVG", "PATH", "CANVAS", "IMG", "VIDEO", "AUDIO"].includes(el.tagName)) continue;
            if (!isVisible(el)) continue;
            const txt = directVisibleText(el);
            if (!txt) continue;
            const rect = el.getBoundingClientRect();
            leaves.push({ el, txt, bottom: rect.bottom });
        }
        const leafOnly = leaves.filter(
            (item) => !leaves.some((other) => other.el !== item.el && item.el.contains(other.el))
        );
        for (const item of leafOnly) {
            fallbackTexts.push({
                text: item.txt,
                inLowerBand: item.bottom >= window.innerHeight * 0.58,
            });
        }
    }

    return { explicitTexts, fallbackTexts };
}"""


def _extract_cues_from_snapshots(
    explicit_raw: list[dict],
    fallback_snapshots: list[tuple[float, list[dict]]],
) -> list[dict]:
    if explicit_raw:
        return _merge_caption_sequence(explicit_raw)

    if not fallback_snapshots:
        return []

    counts: dict[str, int] = {}
    for _, items in fallback_snapshots:
        seen_tick = set()
        for item in items:
            k = _normalize_caption_key(item["text"])
            if not _is_noise_text(item["text"]) and k not in seen_tick:
                seen_tick.add(k)
                counts[k] = counts.get(k, 0) + 1

    total_ticks = len(fallback_snapshots)
    dynamic_raw: list[dict] = []
    for t_sec, items in fallback_snapshots:
        chosen = [
            item["text"]
            for item in items
            if not _is_noise_text(item["text"])
            and counts.get(_normalize_caption_key(item["text"]), 0) < max(2, int(total_ticks * 0.85))
        ]
        if not chosen:
            chosen = [
                item["text"]
                for item in items
                if item.get("inLowerBand") and not _is_noise_text(item["text"])
            ]
        if chosen:
            dynamic_raw.append({"start": t_sec, "end": t_sec, "text": " ".join(chosen)})

    return _merge_caption_sequence(dynamic_raw)


def detect_html_duration_and_captions(
    html_path: Path,
    width: int = 1280,
    height: int = 720,
    max_duration: float = 180.0,
    sample_interval_ms: int = 350,
    progress_callback: Optional[Callable[[float, str, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[float, list[dict], str]:
    """
    Automatically probe an HTML animation timeline to determine:
      1) Ideal video duration (detects when the first frame/scene loops back,
         or when finite animations/scenes finish)
      2) All unique captions/subtitles appearing across the timeline (once each)
      3) Human-readable summary of what was detected
    """
    if not html_path.is_file():
        raise FileNotFoundError(f"HTML file not found: {html_path}")

    configure_playwright_browsers_path()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Run setup.bat to install dependencies."
        ) from exc

    def report(pct: float, stage: str, msg: str) -> None:
        if progress_callback:
            progress_callback(max(0.0, min(100.0, pct)), stage, msg)

    def check_cancelled() -> None:
        if cancel_event and cancel_event.is_set():
            raise ConversionCancelled("Auto-detection cancelled.")

    hint_sec = _estimate_script_duration_hint(html_path)
    # Scan up to 90s by default (or longer if script hints require it) so long animations
    # are never cut off early; loop detection stops the moment the first frame reappears.
    horizon_sec = min(max_duration, max(60.0, (hint_sec + 10.0) if hint_sec else 90.0))
    total_ms = int(round(horizon_sec * 1000))
    sample_interval_ms = max(150, sample_interval_ms)
    total_steps = max(1, (total_ms // sample_interval_ms) + 1)

    explicit_raw: list[dict] = []
    fallback_snapshots: list[tuple[float, list[dict]]] = []
    finite_anim_end_sec = 0.0
    last_change_sec = 0.0
    prev_sig = ""
    idle_since_sec = 0.0

    # Loop-return detection state (first frame reappearing = end of loop)
    first_active_sig: Optional[str] = None
    first_active_t = 0.0
    saw_different_scene = False
    loop_detected_at: Optional[float] = None
    seen_non_first_sigs: set[str] = set()

    report(5.0, "AUTO-DETECTING", f"Probing {html_path.name} timeline (watching for loop return)...")
    file_uri = html_path.resolve().as_uri()

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--disable-gpu-sandbox",
                "--disable-dev-shm-usage",
                "--allow-file-access-from-files",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--disable-background-networking",
                "--disable-extensions",
                "--disable-sync",
                "--mute-audio",
                "--no-first-run",
            ],
        )
        try:
            context = browser.new_context(
                viewport={"width": width, "height": height},
                device_scale_factor=1,
                reduced_motion="no-preference",
            )
            page = context.new_page()
            page.route(
                "**/*",
                lambda r: r.abort() if is_external_network_url(r.request.url) else r.continue_(),
            )
            page.clock.install(time=0)
            page.clock.pause_at(0)
            page.goto(file_uri, wait_until="load", timeout=30000)
            page.clock.run_for(16)

            # Check finite Web Animations durations
            finite_anim_end_sec = float(
                page.evaluate(
                    """() => {
                        let maxEndMs = 0;
                        try {
                            for (const anim of document.getAnimations({ subtree: true })) {
                                const timing = anim.effect && anim.effect.getTiming ? anim.effect.getTiming() : null;
                                if (!timing) continue;
                                if (timing.iterations === Infinity) continue;
                                const dur = Number(timing.duration) || 0;
                                const delay = Number(timing.delay) || 0;
                                const endDelay = Number(timing.endDelay) || 0;
                                const iters = Number(timing.iterations) || 1;
                                const total = delay + dur * iters + endDelay;
                                if (Number.isFinite(total) && total > maxEndMs) maxEndMs = total;
                            }
                        } catch (_) {}
                        return maxEndMs / 1000.0;
                    }"""
                )
            )

            for step_idx in range(total_steps):
                check_cancelled()
                target_ms = min(total_ms, step_idx * sample_interval_ms)
                t_sec = target_ms / 1000.0

                if step_idx > 0:
                    prev_ms = min(total_ms, (step_idx - 1) * sample_interval_ms)
                    delta = target_ms - prev_ms
                    if delta > 0:
                        page.clock.run_for(delta)

                page.evaluate(_SYNC_ANIMATIONS_JS, target_ms)
                result = page.evaluate(_EXTRACT_VISIBLE_CAPTIONS_JS)

                explicit_texts = result.get("explicitTexts") or []
                fb_texts = result.get("fallbackTexts") or []

                has_content = False
                if explicit_texts:
                    combined = " ".join(explicit_texts).strip()
                    sig = "EXP:" + _normalize_caption_key(combined)
                    has_content = bool(combined)
                else:
                    non_noise = [
                        _normalize_caption_key(item["text"])
                        for item in fb_texts
                        if not _is_noise_text(item["text"])
                    ]
                    sig = "FB:" + "|".join(non_noise)
                    has_content = bool(non_noise)

                # Capture first meaningful scene/frame signature
                if first_active_sig is None and has_content and t_sec <= 3.0:
                    first_active_sig = sig
                    first_active_t = t_sec
                elif first_active_sig is not None and has_content:
                    if sig != first_active_sig:
                        saw_different_scene = True
                        seen_non_first_sigs.add(sig)
                    elif saw_different_scene and (t_sec - first_active_t) >= 2.5:
                        # First frame/scene reappeared after showing other scenes -> LOOP COMPLETE!
                        loop_detected_at = t_sec - first_active_t if first_active_t > 0.4 else t_sec
                        report(
                            98.0,
                            "AUTO-DETECTING",
                            f"Loop detected! First frame reappeared at {t_sec:.2f}s (length {loop_detected_at:.2f}s).",
                        )
                        break

                # Record caption snapshots only before the loop closes
                if explicit_texts:
                    combined = " ".join(explicit_texts).strip()
                    if combined:
                        explicit_raw.append({"start": t_sec, "end": t_sec, "text": combined})
                elif fb_texts:
                    fallback_snapshots.append((t_sec, fb_texts))

                if step_idx == 0:
                    prev_sig = sig
                    idle_since_sec = 0.0
                elif sig != prev_sig:
                    prev_sig = sig
                    last_change_sec = t_sec
                    idle_since_sec = t_sec

                # Early stop only if no loop occurred and page has been completely idle for 8s
                min_wait = max(12.0, finite_anim_end_sec + 2.0, (hint_sec + 2.0) if hint_sec else 0.0)
                if t_sec >= min_wait and (t_sec - idle_since_sec) >= 8.0:
                    break

                if step_idx % 4 == 0 or step_idx == total_steps - 1:
                    pct = 10.0 + ((step_idx + 1) / total_steps) * 85.0
                    report(pct, "AUTO-DETECTING", f"Scanning timeline... {t_sec:.1f}s")
        finally:
            browser.close()

    cues = _extract_cues_from_snapshots(explicit_raw, fallback_snapshots)

    # Compute ideal duration: loop return takes highest priority (exact!)
    reasons: list[str] = []
    if loop_detected_at is not None and loop_detected_at >= 2.0:
        detected = round(max(2.0, min(max_duration, loop_detected_at)) * 2) / 2
        reasons.append(f"loop return at {loop_detected_at:.1f}s")
        if cues:
            reasons.append(f"{len(cues)} caption(s)")
    else:
        candidates: list[float] = []
        if cues:
            candidates.append(max(c["end"] for c in cues) + 1.4)
            reasons.append(f"{len(cues)} caption(s)")
        if last_change_sec > 0.5:
            candidates.append(last_change_sec + 1.4)
            reasons.append(f"last change at {last_change_sec:.1f}s")
        if finite_anim_end_sec >= 1.0:
            candidates.append(finite_anim_end_sec + 0.5)
            reasons.append(f"finite anim {finite_anim_end_sec:.1f}s")
        if hint_sec and hint_sec >= 1.0:
            candidates.append(hint_sec)
            reasons.append(f"script hint {hint_sec:.1f}s")

        detected = max(candidates) if candidates else 5.0
        detected = round(max(3.0, min(max_duration, detected)) * 2) / 2

    summary = (
        f"Auto-detected {detected:.1f}s ({', '.join(reasons)})"
        if reasons
        else f"Static page detected — defaulted to {detected:.1f}s"
    )
    report(100.0, "READY", summary)
    return detected, cues, summary


def scan_captions_from_html(
    html_path: Path,
    duration: float,
    width: int = 1280,
    height: int = 720,
    sample_interval_ms: int = 200,
    progress_callback: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> list[dict]:
    """Scan the full HTML animation timeline (0 -> duration) for captions/subtitles only."""
    if not html_path.is_file():
        raise FileNotFoundError(f"HTML file not found: {html_path}")
    if duration <= 0:
        raise ValueError("Duration must be greater than 0 seconds.")

    configure_playwright_browsers_path()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright is not installed. Run setup.bat first.") from exc

    def report(pct: float, msg: str) -> None:
        if progress_callback:
            progress_callback(max(0.0, min(100.0, pct)), msg)

    def check_cancelled() -> None:
        if cancel_event and cancel_event.is_set():
            raise ConversionCancelled("Caption scan cancelled.")

    sample_interval_ms = max(100, sample_interval_ms)
    total_ms = int(round(duration * 1000))
    total_steps = max(1, (total_ms // sample_interval_ms) + 1)

    explicit_raw: list[dict] = []
    fallback_snapshots: list[tuple[float, list[dict]]] = []

    report(2.0, "Scanning full HTML animation timeline for captions...")
    file_uri = html_path.resolve().as_uri()

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--disable-gpu-sandbox",
                "--disable-dev-shm-usage",
                "--allow-file-access-from-files",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--disable-background-networking",
                "--disable-extensions",
                "--disable-sync",
                "--mute-audio",
                "--no-first-run",
            ],
        )
        try:
            context = browser.new_context(
                viewport={"width": width, "height": height},
                device_scale_factor=1,
                reduced_motion="no-preference",
            )
            page = context.new_page()
            page.route(
                "**/*",
                lambda r: r.abort() if is_external_network_url(r.request.url) else r.continue_(),
            )
            page.clock.install(time=0)
            page.clock.pause_at(0)
            page.goto(file_uri, wait_until="load", timeout=30000)
            page.clock.run_for(16)

            for step_idx in range(total_steps):
                check_cancelled()
                target_ms = min(total_ms, step_idx * sample_interval_ms)
                t_sec = target_ms / 1000.0

                if step_idx > 0:
                    prev_ms = min(total_ms, (step_idx - 1) * sample_interval_ms)
                    delta = target_ms - prev_ms
                    if delta > 0:
                        page.clock.run_for(delta)

                page.evaluate(_SYNC_ANIMATIONS_JS, target_ms)
                result = page.evaluate(_EXTRACT_VISIBLE_CAPTIONS_JS)

                explicit_texts = result.get("explicitTexts") or []
                if explicit_texts:
                    combined = " ".join(explicit_texts).strip()
                    if combined:
                        explicit_raw.append({"start": t_sec, "end": t_sec, "text": combined})
                else:
                    fb = result.get("fallbackTexts") or []
                    if fb:
                        fallback_snapshots.append((t_sec, fb))

                if step_idx % 4 == 0 or step_idx == total_steps - 1:
                    pct = 5.0 + ((step_idx + 1) / total_steps) * 90.0
                    report(pct, f"Scanning captions... {t_sec:.1f}s / {duration:.1f}s")
        finally:
            browser.close()

    cues = _extract_cues_from_snapshots(explicit_raw, fallback_snapshots)
    report(100.0, f"Found {len(cues)} caption(s) across {duration:.1f}s.")
    return cues


# ---------------------------------------------------------------------------
# Hindi Text-to-Speech Engine (edge-tts neural voices)
# ---------------------------------------------------------------------------


_EMOTION_PROSODY: dict[str, tuple[int, int, int]] = {
    # Sweet-spot expressive prosody: clear neural voice with zero vocoder smearing
    "calm":      (-6, -3, 0),
    "emotional": (-15, -8, -5),
    "happy":     (12, 10, 8),
    "suspense":  (-14, -10, -4),
    "tech":      (5, 2, 4),
    "epic":      (6, 4, 14),
}

# Clean studio vocal tone shaping (NO echo, NO lowpass muffling — keeps consonants razor sharp)
_EMOTION_TONE_FILTERS: dict[str, str] = {
    "suspense":  "highpass=f=85,equalizer=f=180:width_type=o:w=1.5:g=2,equalizer=f=3000:width_type=o:w=1.5:g=2.5,alimiter=limit=0.95",
    "emotional": "highpass=f=85,equalizer=f=220:width_type=o:w=1.5:g=1.5,equalizer=f=3200:width_type=o:w=1.5:g=2,alimiter=limit=0.95",
    "happy":     "highpass=f=100,equalizer=f=3500:width_type=o:w=1.5:g=3,treble=g=2:f=6000,alimiter=limit=0.95",
    "epic":      "highpass=f=85,equalizer=f=150:width_type=o:w=1.5:g=2.5,equalizer=f=3200:width_type=o:w=1.5:g=3.5,acompressor=threshold=0.25:ratio=2.5:attack=12:release=140,alimiter=limit=0.95",
    "tech":      "highpass=f=95,equalizer=f=3400:width_type=o:w=1.5:g=3,alimiter=limit=0.95",
    "calm":      "highpass=f=85,equalizer=f=2800:width_type=o:w=1.5:g=1.5,alimiter=limit=0.95",
}


def detect_emotion_prosody(text: str, forced_mood: str = "auto") -> tuple[str, str, str, str]:
    """
    Choose clear, natural, expressive TTS prosody (rate, pitch, volume) matching
    the situation and punctuation of a caption/script line.
    Returns (mood, rate_str, pitch_str, volume_str).
    """
    mood = detect_script_mood(text) if forced_mood == "auto" else forced_mood
    rate_pct, pitch_hz, vol_pct = _EMOTION_PROSODY.get(mood, (0, 0, 0))

    # Subtle punctuation-driven expression
    if "!" in text:
        rate_pct += 4
        pitch_hz += 4
        vol_pct += 4
    elif "?" in text:
        pitch_hz += 4
    if "..." in text or "…" in text:
        rate_pct -= 5
        pitch_hz -= 3

    rate_pct = max(-22, min(22, rate_pct))
    pitch_hz = max(-16, min(16, pitch_hz))
    vol_pct = max(-12, min(20, vol_pct))

    return mood, f"{rate_pct:+d}%", f"{pitch_hz:+d}Hz", f"{vol_pct:+d}%"


def generate_hindi_tts(
    text: str,
    voice_id: str,
    output_mp3: Path,
    rate: str = "+0%",
    pitch: str = "+0Hz",
    volume: str = "+0%",
) -> Path:
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("Narration text is empty. Click 'Scan Captions' or type text first.")

    try:
        import edge_tts
    except ImportError as exc:
        raise RuntimeError("edge-tts is not installed. Run pip install edge-tts.") from exc

    async def _synthesize() -> None:
        communicate = edge_tts.Communicate(
            text=clean_text,
            voice=voice_id,
            rate=rate,
            pitch=pitch,
            volume=volume,
        )
        await communicate.save(str(output_mp3))

    try:
        asyncio.run(_synthesize())
    except Exception as exc:
        raise RuntimeError(
            "Failed to generate Hindi voiceover. Neural Hindi TTS requires an internet connection.\n\n"
            f"Details: {exc}"
        ) from exc

    if not output_mp3.is_file() or output_mp3.stat().st_size == 0:
        raise RuntimeError("TTS finished, but no audio file was generated.")

    return output_mp3


def generate_synced_hindi_tts(
    cues: list[dict],
    voice_id: str,
    total_duration: float,
    output_wav: Path,
    temp_dir: Path,
    progress_callback: Optional[Callable[[float, str, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Path:
    """
    Generate time-synced Hindi TTS where EACH caption's speech starts when that
    caption appears on screen and is fitted strictly within its on-screen window
    (using gentle FFmpeg atempo + fade-out if needed, never spilling past the text).
    """
    ffmpeg_exe = find_ffmpeg()
    if not ffmpeg_exe:
        raise FileNotFoundError("FFmpeg not found. Run setup.bat first.")

    valid_cues = [
        c for c in cues if c.get("text", "").strip() and float(c.get("start", 0.0)) < total_duration
    ]
    if not valid_cues:
        raise ValueError("No valid timed captions available for synced voiceover.")

    valid_cues.sort(key=lambda c: float(c["start"]))

    # Synthesize all caption TTS clips in parallel for 2-4x faster processing
    if progress_callback:
        progress_callback(
            2.5,
            "GENERATING VOICE",
            f"Synthesizing {len(valid_cues)} Hindi caption clip(s) in parallel...",
        )

    def _synth_one(item: tuple[int, dict]) -> tuple[int, Path]:
        idx, cue = item
        raw_mp3 = temp_dir / f"cue_raw_{idx:03d}.mp3"
        mood, rate_s, pitch_s, vol_s = detect_emotion_prosody(cue["text"])
        generate_hindi_tts(
            cue["text"],
            voice_id,
            raw_mp3,
            rate=rate_s,
            pitch=pitch_s,
            volume=vol_s,
        )
        return idx, raw_mp3

    raw_results: dict[int, Path] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(valid_cues))) as pool:
        futures = [pool.submit(_synth_one, (i, c)) for i, c in enumerate(valid_cues)]
        for fut in concurrent.futures.as_completed(futures):
            if cancel_event and cancel_event.is_set():
                raise ConversionCancelled("Voiceover generation cancelled.")
            idx, mp3_path = fut.result()
            raw_results[idx] = mp3_path

    cue_files: list[tuple[int, Path]] = []

    for idx, cue in enumerate(valid_cues):
        if cancel_event and cancel_event.is_set():
            raise ConversionCancelled("Voiceover generation cancelled.")

        start_s = max(0.0, float(cue["start"]))
        next_start = float(valid_cues[idx + 1]["start"]) if idx + 1 < len(valid_cues) else total_duration
        cue_end = float(cue.get("end", next_start))
        slot_end = min(total_duration, max(cue_end + 0.15, next_start))
        slot_sec = max(0.35, slot_end - start_s)

        mood, rate_s, pitch_s, vol_s = detect_emotion_prosody(cue["text"])
        if progress_callback:
            pct = 4.0 + ((idx + 1) / len(valid_cues)) * 3.0
            progress_callback(
                pct,
                "GENERATING VOICE",
                f"Caption {idx + 1}/{len(valid_cues)} ({start_s:.1f}s–{start_s + slot_sec:.1f}s) • tone: {mood.upper()} ({rate_s}, {pitch_s})",
            )

        raw_mp3 = raw_results[idx]

        clip_dur = get_media_duration(raw_mp3) or slot_sec
        fitted_wav = temp_dir / f"cue_fit_{idx:03d}.wav"

        filters: list[str] = []
        tone_chain = _EMOTION_TONE_FILTERS.get(mood)
        if tone_chain:
            filters.append(tone_chain)

        if clip_dur > slot_sec * 1.03:
            # Speed up gently (capped at 1.85x so speech stays clear) then trim + tiny fade
            speed = min(1.85, clip_dur / slot_sec)
            filters.append(f"atempo={speed:.3f}")
            fade_start = max(0.0, slot_sec - 0.08)
            filters.append(f"atrim=0:{slot_sec:.3f}")
            filters.append(f"afade=t=out:st={fade_start:.3f}:d=0.08")
        elif not filters:
            filters.append("anull")

        fit_cmd = [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-i",
            str(raw_mp3),
            "-af",
            ",".join(filters),
            "-ar",
            "44100",
            "-ac",
            "1",
            str(fitted_wav),
        ]
        proc = subprocess.run(
            fit_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=SUBPROCESS_FLAGS,
        )
        if proc.returncode != 0 or not fitted_wav.is_file():
            raise RuntimeError(f"FFmpeg cue fitting failed for caption {idx + 1}:\n{proc.stderr[-600:]}")

        delay_ms = int(round(start_s * 1000))
        cue_files.append((delay_ms, fitted_wav))

    # Mix all cue clips at their exact on-screen start times into one WAV track
    cmd = [ffmpeg_exe, "-y", "-hide_banner"]
    filter_parts: list[str] = []
    mix_labels: list[str] = []

    for i, (delay_ms, wav_path) in enumerate(cue_files):
        cmd.extend(["-i", str(wav_path)])
        lbl = f"a{i}"
        if delay_ms > 0:
            filter_parts.append(f"[{i}:a]adelay={delay_ms}|{delay_ms}[{lbl}]")
        else:
            filter_parts.append(f"[{i}:a]anull[{lbl}]")
        mix_labels.append(f"[{lbl}]")

    if len(mix_labels) == 1:
        filter_parts.append(f"{mix_labels[0]}apad,atrim=0:{total_duration:.3f}[out]")
    else:
        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:normalize=0:dropout_transition=0,"
            f"apad,atrim=0:{total_duration:.3f}[out]"
        )

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[out]",
            "-ar",
            "44100",
            "-ac",
            "1",
            str(output_wav),
        ]
    )
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=SUBPROCESS_FLAGS,
    )
    if proc.returncode != 0 or not output_wav.is_file():
        raise RuntimeError(f"FFmpeg timeline audio mix failed:\n{proc.stderr[-800:]}")

    return output_wav


_DETECT_9X16_STAGE_JS = """() => {
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const targetRatio = 9 / 16; // 0.5625
    const candidates = [];

    const all = document.body ? document.body.querySelectorAll("*") : [];
    for (const el of all) {
        if (["SCRIPT", "STYLE", "NOSCRIPT", "SVG", "PATH", "SOURCE"].includes(el.tagName)) continue;
        const style = window.getComputedStyle(el);
        if (style.display === "none" || style.visibility === "hidden" || parseFloat(style.opacity) <= 0.1) continue;

        const rect = el.getBoundingClientRect();
        if (rect.height < vh * 0.45 || rect.width < 180) continue;
        // Must be a framed container inside the page (not already the full desktop body)
        if (rect.width >= vw * 0.92 && rect.height >= vh * 0.92) continue;

        const ratio = rect.width / rect.height;
        const ratioDiff = Math.abs(ratio - targetRatio);
        if (ratioDiff > 0.12) continue; // Accept ~0.44 to 0.68 aspect ratio

        // Favor elements with visible background/border/shadow or reel/phone class names
        const tagInfo = ((el.id || "") + " " + (typeof el.className === "string" ? el.className : "")).toLowerCase();
        const isNamedStage = /(phone|reel|short|story|stage|frame|screen|video|player|canvas|card|container|wrapper|portrait|mobile|app)/.test(tagInfo);
        const hasBg = style.backgroundColor && style.backgroundColor !== "rgba(0, 0, 0, 0)" && style.backgroundColor !== "transparent";
        const hasBorder = parseFloat(style.borderWidth) > 0 || (style.boxShadow && style.boxShadow !== "none");
        const isCentered = Math.abs((rect.left + rect.width / 2) - (vw / 2)) < vw * 0.22;

        const score =
            (1 - ratioDiff) * 50 +
            (rect.height / vh) * 25 +
            (isNamedStage ? 18 : 0) +
            (hasBg || hasBorder ? 12 : 0) +
            (isCentered ? 10 : 0);

        candidates.push({
            score,
            x: Math.max(0, Math.round(rect.left)),
            y: Math.max(0, Math.round(rect.top)),
            width: Math.min(vw - Math.max(0, Math.round(rect.left)), Math.round(rect.width)),
            height: Math.min(vh - Math.max(0, Math.round(rect.top)), Math.round(rect.height)),
            id: el.id || "",
            cls: typeof el.className === "string" ? el.className : "",
        });
    }

    candidates.sort((a, b) => b.score - a.score);
    return candidates.length > 0 ? candidates[0] : null;
}"""


def _detect_9x16_stage_box(browser, file_uri: str) -> Optional[dict]:
    """
    Open the HTML page at 1920×1080 and check if there is a framed 9:16 portrait
    container inside the screen. Returns exact clip box dict or None.
    """
    ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
    try:
        pg = ctx.new_page()
        pg.route(
            "**/*",
            lambda r: r.abort() if is_external_network_url(r.request.url) else r.continue_(),
        )
        pg.goto(file_uri, wait_until="domcontentloaded", timeout=30000)
        pg.wait_for_timeout(80)
        box = pg.evaluate(_DETECT_9X16_STAGE_JS)
        if box and box.get("width", 0) >= 180 and box.get("height", 0) >= 320:
            return {
                "x": box["x"],
                "y": box["y"],
                "width": box["width"],
                "height": box["height"],
            }
        return None
    finally:
        ctx.close()


def _build_audio_filter(has_voice: bool, has_bgm: bool, bgm_volume: float) -> Optional[list[str]]:
    """Build FFmpeg audio mix arguments for voiceover and/or background music."""
    if has_voice and has_bgm:
        return [
            "-filter_complex",
            f"[1:a]volume=1.0[voice];[2:a]volume={bgm_volume:.3f}[music];"
            "[voice][music]amix=inputs=2:duration=first:dropout_transition=2[aout]",
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
            "-c:a",
            "aac",
            "-b:a",
            "256k",
            "-ar",
            "44100",
        ]
    if has_voice:
        return ["-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-ar", "44100"]
    if has_bgm:
        solo_vol = min(0.55, bgm_volume * 1.8)
        return [
            "-filter_complex",
            f"[1:a]volume={solo_vol:.3f}[aout]",
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
            "-c:a",
            "aac",
            "-b:a",
            "256k",
            "-ar",
            "44100",
        ]
    return None


def add_audio_to_existing_video(
    video_path: Path,
    output_path: Path,
    tts_text: Optional[str] = None,
    tts_voice: str = "hi-IN-SwaraNeural",
    bgm_enabled: bool = False,
    bgm_mood: str = "auto",
    bgm_volume: float = 0.18,
    progress_callback: Optional[Callable[[float, str, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    if not video_path.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    ffmpeg_exe = find_ffmpeg()
    if not ffmpeg_exe:
        raise FileNotFoundError("FFmpeg not found. Run setup.bat first.")

    def report(pct: float, stage: str, msg: str) -> None:
        if progress_callback:
            progress_callback(max(0.0, min(100.0, pct)), stage, msg)

    def check_cancelled() -> None:
        if cancel_event and cancel_event.is_set():
            raise ConversionCancelled("Operation cancelled by user.")

    has_voice = bool(tts_text and tts_text.strip())
    if not has_voice and not bgm_enabled:
        raise ValueError("Enable Hindi Voiceover or Background Music to add audio.")

    temp_dir = Path(tempfile.mkdtemp(prefix="html2mp4_audio_"))
    try:
        video_dur = get_media_duration(video_path) or 10.0
        voice_path: Optional[Path] = None
        bgm_path: Optional[Path] = None

        if has_voice:
            check_cancelled()
            mood, rate_s, pitch_s, vol_s = detect_emotion_prosody(tts_text or "", forced_mood=bgm_mood)
            report(15.0, "GENERATING VOICE", f"Synthesizing expressive Hindi voiceover ({mood})...")
            voice_path = temp_dir / "narration.mp3"
            generate_hindi_tts(
                tts_text or "",
                tts_voice,
                voice_path,
                rate=rate_s,
                pitch=pitch_s,
                volume=vol_s,
            )
            audio_dur = get_media_duration(voice_path) or video_dur
            bgm_dur = max(video_dur, audio_dur) + 0.2
            report(45.0, "GENERATING VOICE", f"Hindi voiceover ready ({audio_dur:.1f}s).")
        else:
            bgm_dur = video_dur

        if bgm_enabled:
            check_cancelled()
            resolved_mood = detect_script_mood(tts_text or "") if bgm_mood == "auto" else bgm_mood
            report(
                55.0,
                "CREATING MUSIC",
                f"Synthesizing '{MOOD_LABELS.get(resolved_mood, resolved_mood)}' background music ({bgm_dur:.1f}s)...",
            )
            bgm_path = temp_dir / "bgm.wav"
            generate_ambient_bgm(bgm_path, duration=bgm_dur, mood=resolved_mood)

        check_cancelled()
        report(78.0, "ENCODING MP4", "Merging audio streams into video...")
        output_path.parent.mkdir(parents=True, exist_ok=True)

        temp_out: Optional[Path] = None
        final_target = output_path
        if output_path.resolve() == video_path.resolve():
            temp_out = temp_dir / "muxed.mp4"
            final_target = temp_out

        cmd = [ffmpeg_exe, "-y", "-hide_banner", "-i", str(video_path)]
        if voice_path:
            cmd.extend(["-i", str(voice_path)])
        if bgm_path:
            cmd.extend(["-i", str(bgm_path)])

        cmd.extend(["-c:v", "copy"])
        audio_args = _build_audio_filter(has_voice=bool(voice_path), has_bgm=bool(bgm_path), bgm_volume=bgm_volume)
        if audio_args:
            cmd.extend(audio_args)
        cmd.extend(["-movflags", "+faststart", str(final_target)])

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=SUBPROCESS_FLAGS,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg audio mux failed:\n{proc.stderr[-1200:]}")

        if temp_out is not None:
            shutil.move(str(temp_out), str(output_path))

        report(100.0, "COMPLETE", f"Saved with audio: {output_path.name}")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def convert_html_to_mp4(
    html_path: Path,
    output_path: Path,
    duration: float,
    width: int,
    height: int,
    fps: int,
    progress_callback: Optional[Callable[[float, str, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    tts_text: Optional[str] = None,
    tts_cues: Optional[list[dict]] = None,
    tts_voice: str = "hi-IN-SwaraNeural",
    tts_match_duration: bool = True,
    bgm_enabled: bool = False,
    bgm_mood: str = "auto",
    bgm_volume: float = 0.18,
) -> list[str]:
    if not html_path.is_file():
        raise FileNotFoundError(f"HTML file not found: {html_path}")
    if duration <= 0:
        raise ValueError("Duration must be greater than 0 seconds.")
    if fps <= 0:
        raise ValueError("FPS must be greater than 0.")

    ffmpeg_exe = find_ffmpeg()
    if not ffmpeg_exe:
        raise FileNotFoundError("FFmpeg not found. Run setup.bat first.")

    configure_playwright_browsers_path()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright is not installed. Run setup.bat first.") from exc

    output_path.parent.mkdir(parents=True, exist_ok=True)
    blocked_external_urls: list[str] = []
    blocked_seen: set[str] = set()

    def report(pct: float, stage: str, message: str) -> None:
        if progress_callback:
            progress_callback(max(0.0, min(100.0, pct)), stage, message)

    def check_cancelled() -> None:
        if cancel_event and cancel_event.is_set():
            raise ConversionCancelled("Conversion cancelled by user.")

    temp_dir = Path(tempfile.mkdtemp(prefix="html2mp4_"))
    try:
        voice_path: Optional[Path] = None
        bgm_path: Optional[Path] = None
        effective_duration = duration

        # 1. Optional Hindi TTS voiceover
        if tts_cues:
            # Exact per-caption timing mode: each caption's speech fits strictly
            # inside its own on-screen appearance window!
            check_cancelled()
            report(2.0, "GENERATING VOICE", f"Creating time-synced voiceover for {len(tts_cues)} caption(s)...")
            voice_path = temp_dir / "narration_synced.wav"
            generate_synced_hindi_tts(
                cues=tts_cues,
                voice_id=tts_voice,
                total_duration=effective_duration,
                output_wav=voice_path,
                temp_dir=temp_dir,
                progress_callback=report,
                cancel_event=cancel_event,
            )
            report(7.0, "GENERATING VOICE", f"Time-synced voiceover ready (fitted to {effective_duration:.1f}s).")
        elif tts_text and tts_text.strip():
            check_cancelled()
            mood, rate_s, pitch_s, vol_s = detect_emotion_prosody(tts_text, forced_mood=bgm_mood)
            report(3.0, "GENERATING VOICE", f"Synthesizing expressive Hindi voiceover ({mood})...")
            voice_path = temp_dir / "narration.mp3"
            generate_hindi_tts(
                tts_text,
                tts_voice,
                voice_path,
                rate=rate_s,
                pitch=pitch_s,
                volume=vol_s,
            )
            audio_dur = get_media_duration(voice_path)
            if audio_dur:
                if tts_match_duration and audio_dur > effective_duration:
                    effective_duration = audio_dur + 0.4
                    report(
                        6.0,
                        "GENERATING VOICE",
                        f"Voiceover ready ({audio_dur:.1f}s) — extending video to {effective_duration:.1f}s",
                    )
                else:
                    report(6.0, "GENERATING VOICE", f"Voiceover ready ({audio_dur:.1f}s)")

        # 2. Optional mood-matched background music
        if bgm_enabled:
            check_cancelled()
            mood_source = tts_text or ""
            if not mood_source.strip():
                try:
                    mood_source = extract_visible_text_from_html(html_path)
                except Exception:
                    mood_source = ""
            resolved_mood = detect_script_mood(mood_source) if bgm_mood == "auto" else bgm_mood
            report(
                8.0,
                "CREATING MUSIC",
                f"Generating '{MOOD_LABELS.get(resolved_mood, resolved_mood)}' background music ({effective_duration:.1f}s)...",
            )
            bgm_path = temp_dir / "bgm.wav"
            generate_ambient_bgm(bgm_path, duration=effective_duration, mood=resolved_mood)
            report(10.0, "CREATING MUSIC", f"Background music ready ({resolved_mood}).")

        total_frames = max(1, round(effective_duration * fps))
        frame_interval_ms = 1000.0 / fps

        report(12.0, "LAUNCHING CHROMIUM", f"Launching Chromium ({width}×{height} @ {fps} fps, {total_frames} frames)...")
        check_cancelled()

        file_uri = html_path.resolve().as_uri()

        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=[
                    "--disable-gpu-sandbox",
                    "--enable-webgl",
                    "--ignore-gpu-blocklist",
                    "--disable-dev-shm-usage",
                    "--allow-file-access-from-files",
                    "--disable-background-timer-throttling",
                    "--disable-renderer-backgrounding",
                    "--disable-background-networking",
                    "--disable-extensions",
                    "--disable-sync",
                    "--mute-audio",
                    "--no-first-run",
                ],
            )
            ffmpeg_proc: Optional[subprocess.Popen] = None
            try:
                clip_box: Optional[dict] = None
                vp_width, vp_height = width, height
                dsf = 1.0

                # Smart 9:16 screen scan: detect framed 9:16 stage and crop at crisp native DPI
                if height > width:
                    report(13.0, "DETECTING 9:16 FRAME", "Scanning screen for 9:16 video region...")
                    found_box = _detect_9x16_stage_box(browser, file_uri)
                    if found_box:
                        clip_box = found_box
                        vp_width, vp_height = 1920, 1080
                        dsf = max(1.0, min(4.0, height / found_box["height"]))
                        report(
                            13.5,
                            "DETECTING 9:16 FRAME",
                            f"Found 9:16 frame ({found_box['width']}×{found_box['height']}) — cropping at {dsf:.2f}× DPI",
                        )
                    else:
                        report(
                            13.5,
                            "DETECTING 9:16 FRAME",
                            f"Full-viewport 9:16 HTML — rendering natively at {width}×{height}",
                        )

                context = browser.new_context(
                    viewport={"width": vp_width, "height": vp_height},
                    device_scale_factor=dsf,
                    reduced_motion="no-preference",
                )
                page = context.new_page()

                def _handle_route(route) -> None:
                    url = route.request.url
                    if is_external_network_url(url):
                        if url not in blocked_seen:
                            blocked_seen.add(url)
                            blocked_external_urls.append(url)
                        route.abort()
                    else:
                        route.continue_()

                page.route("**/*", _handle_route)
                page.clock.install(time=0)
                page.clock.pause_at(0)

                report(14.0, "LOADING HTML", f"Loading {html_path.name}...")
                page.goto(file_uri, wait_until="load", timeout=30000)
                page.clock.run_for(16)
                page.evaluate(
                    """async () => {
                        if (document.fonts && document.fonts.ready) {
                            await document.fonts.ready;
                        }
                    }"""
                )

                # Start FFmpeg BEFORE frame capture and pipe JPEG frames directly over stdin!
                # Encodes in parallel with Chromium and avoids all temp disk writes/reads.
                cmd = [
                    ffmpeg_exe,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "image2pipe",
                    "-c:v",
                    "mjpeg",
                    "-framerate",
                    str(fps),
                    "-i",
                    "-",
                ]
                if voice_path and voice_path.is_file():
                    cmd.extend(["-i", str(voice_path)])
                if bgm_path and bgm_path.is_file():
                    cmd.extend(["-i", str(bgm_path)])

                cmd.extend(
                    [
                        "-vf",
                        f"scale={width}:{height}:flags=lanczos,format=yuv420p",
                        "-color_range",
                        "tv",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-crf",
                        "16",
                        "-threads",
                        "0",
                    ]
                )

                audio_args = _build_audio_filter(
                    has_voice=bool(voice_path and voice_path.is_file()),
                    has_bgm=bool(bgm_path and bgm_path.is_file()),
                    bgm_volume=bgm_volume,
                )
                if audio_args:
                    cmd.extend(audio_args)
                    if voice_path:
                        cmd.append("-shortest")

                cmd.extend(["-movflags", "+faststart", str(output_path)])

                ffmpeg_proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    creationflags=SUBPROCESS_FLAGS,
                )
                assert ffmpeg_proc.stdin is not None

                for frame_idx in range(total_frames):
                    check_cancelled()
                    target_ms = frame_idx * frame_interval_ms

                    if frame_idx > 0:
                        prev_ms = (frame_idx - 1) * frame_interval_ms
                        step_ms = max(0, int(round(target_ms)) - int(round(prev_ms)))
                        if step_ms > 0:
                            page.clock.run_for(step_ms)

                    page.evaluate(_SYNC_ANIMATIONS_JS, target_ms)

                    shot_kwargs: dict = {
                        "type": "jpeg",
                        "quality": 92,
                        "animations": "allow",
                    }
                    if clip_box is not None:
                        shot_kwargs["clip"] = clip_box
                    frame_bytes = page.screenshot(**shot_kwargs)
                    ffmpeg_proc.stdin.write(frame_bytes)

                    pct = 15.0 + ((frame_idx + 1) / total_frames) * 80.0
                    report(
                        pct,
                        "CAPTURING & ENCODING",
                        f"Frame {frame_idx + 1} / {total_frames} ({int((frame_idx + 1) / total_frames * 100)}%)",
                    )

                report(96.0, "FINALIZING MP4", "Finalizing H.264 MP4 stream...")
                ffmpeg_proc.stdin.close()
                _, err_bytes = ffmpeg_proc.communicate()
                if ffmpeg_proc.returncode != 0:
                    err_text = (err_bytes or b"").decode("utf-8", errors="replace").strip()
                    raise RuntimeError(f"FFmpeg encoding failed (exit {ffmpeg_proc.returncode}):\n{err_text}")
                ffmpeg_proc = None
            except BaseException:
                if ffmpeg_proc is not None and ffmpeg_proc.poll() is None:
                    try:
                        if ffmpeg_proc.stdin:
                            ffmpeg_proc.stdin.close()
                    except OSError:
                        pass
                    ffmpeg_proc.terminate()
                    try:
                        ffmpeg_proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        ffmpeg_proc.kill()
                    if output_path.exists():
                        try:
                            output_path.unlink()
                        except OSError:
                            pass
                raise
            finally:
                browser.close()

        if not output_path.is_file() or output_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg finished, but output MP4 file is missing or empty.")

        size_mb = output_path.stat().st_size / (1024 * 1024)
        report(100.0, "COMPLETE", f"Saved {output_path.name} ({size_mb:.2f} MB, {effective_duration:.1f}s)")
        return blocked_external_urls

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Modern Dark Desktop GUI with Live Processing Panel
# ---------------------------------------------------------------------------


class ModernProgressBar(tk.Canvas):
    """Sleek rounded-pill progress bar rendered on a Tkinter Canvas."""

    def __init__(self, parent: tk.Widget, height: int = 12) -> None:
        super().__init__(
            parent,
            height=height,
            bg=COLORS["surface"],
            highlightthickness=0,
            bd=0,
        )
        self._value = 0.0
        self._bar_color = COLORS["accent"]
        self.bind("<Configure>", lambda _e: self._redraw())

    def set(self, value: float, color: Optional[str] = None) -> None:
        self._value = max(0.0, min(100.0, float(value)))
        if color is not None:
            self._bar_color = color
        self._redraw()

    def _round_rect(self, x1: float, y1: float, x2: float, y2: float, r: float, fill: str) -> None:
        if x2 <= x1:
            return
        r = min(r, (y2 - y1) / 2, (x2 - x1) / 2)
        pts = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]
        self.create_polygon(pts, smooth=True, fill=fill, outline="")

    def _redraw(self) -> None:
        self.delete("all")
        w = max(20, self.winfo_width())
        h = max(8, self.winfo_height())
        r = h / 2
        self._round_rect(0, 0, w, h, r, COLORS["input_bg"])
        if self._value > 0:
            fill_w = max(h, (self._value / 100.0) * w)
            self._round_rect(0, 0, min(w, fill_w), h, r, self._bar_color)


class HTMLToMP4App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()

        self.title(APP_NAME)
        self.geometry(APP_SIZE)
        self.minsize(900, 630)
        self.configure(bg=COLORS["bg"])

        # Form state
        self.html_path_var = tk.StringVar()
        self.duration_var = tk.StringVar(value="Auto")
        self.resolution_var = tk.StringVar(value=FIXED_RES_LABEL)
        self.fps_var = tk.StringVar(value="30")
        self.output_dir_var = tk.StringVar(value=str(self._default_output_dir()))
        self.warning_var = tk.StringVar(value="")

        # Voiceover state
        self.tts_enabled_var = tk.BooleanVar(value=False)
        self.tts_voice_var = tk.StringVar(value=list(HINDI_VOICES.keys())[0])
        self.tts_match_dur_var = tk.BooleanVar(value=True)

        # Background music state
        self.bgm_enabled_var = tk.BooleanVar(value=True)
        self.bgm_mood_var = tk.StringVar(value=MOOD_LABELS["auto"])
        self.bgm_vol_var = tk.StringVar(value="Balanced (18%)")

        # Live status & quick-stat chips
        self.stage_var = tk.StringVar(value="READY")
        self.pct_var = tk.StringVar(value="0%")
        self.status_var = tk.StringVar(value="Select an HTML file to auto-detect duration and captions.")
        self.chip_dur_var = tk.StringVar(value="Auto")
        self.chip_res_var = tk.StringVar(value="1080×1920")
        self.chip_fps_var = tk.StringVar(value="30 fps")
        self.chip_caps_var = tk.StringVar(value="0")

        self.is_busy = False
        self.cancel_event = threading.Event()
        self.last_output_path: Optional[Path] = None
        self.last_detected_cues: list[dict] = []
        self._last_logged_msg = ""

        # Sync summary chips dynamically
        self.duration_var.trace_add("write", lambda *_: self._refresh_chips())
        self.resolution_var.trace_add("write", lambda *_: self._refresh_chips())
        self.fps_var.trace_add("write", lambda *_: self._refresh_chips())

        self._configure_styles()
        self._build_ui()
        self._refresh_chips()
        self._toggle_tts_controls()
        self._toggle_bgm_controls()
        self._center_window()

        self._append_log("Studio ready. Video rendering & background music run 100% offline.")
        self._append_log("Neural Hindi voiceover uses edge-tts (internet required when enabled).")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _refresh_chips(self) -> None:
        dur = self.duration_var.get().strip() or "Auto"
        self.chip_dur_var.set(f"{dur}s" if dur.replace(".", "", 1).isdigit() else dur)
        res_key = self.resolution_var.get()
        if res_key in RESOLUTIONS:
            w, h = RESOLUTIONS[res_key]
            self.chip_res_var.set(f"{w}×{h}")
        self.chip_fps_var.set(f"{self.fps_var.get()} fps")
        self.chip_caps_var.set(str(len(self.last_detected_cues)))

    @staticmethod
    def _default_output_dir() -> Path:
        videos = Path.home() / "Videos"
        return videos if videos.is_dir() else get_app_dir()

    def _center_window(self) -> None:
        self.update_idletasks()
        w = self.winfo_width()
        h = self.winfo_height()
        x = (self.winfo_screenwidth() - w) // 2
        y = max(10, (self.winfo_screenheight() - h) // 2)
        self.geometry(f"+{x}+{y}")

    def _configure_styles(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")

        style.configure(
            "Dark.TCombobox",
            fieldbackground=COLORS["input_bg"],
            background=COLORS["surface_alt"],
            foreground=COLORS["text"],
            bordercolor=COLORS["border"],
            lightcolor=COLORS["border"],
            darkcolor=COLORS["border"],
            arrowcolor=COLORS["text"],
            padding=5,
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", COLORS["input_bg"])],
            foreground=[("readonly", COLORS["text"])],
            selectbackground=[("readonly", COLORS["accent"])],
            selectforeground=[("readonly", "#FFFFFF")],
        )

        self.option_add("*TCombobox*Listbox.background", COLORS["input_bg"])
        self.option_add("*TCombobox*Listbox.foreground", COLORS["text"])
        self.option_add("*TCombobox*Listbox.selectBackground", COLORS["accent"])
        self.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")
        self.option_add("*TCombobox*Listbox.font", ("Segoe UI", 9))

        style.configure(
            "Dark.Vertical.TScrollbar",
            background=COLORS["border"],
            troughcolor=COLORS["log_bg"],
            bordercolor=COLORS["log_bg"],
            arrowcolor=COLORS["text_muted"],
            relief="flat",
        )

    def _set_badge_color(self, fg: str, bg: str, dot: str) -> None:
        self.header_badge_wrap.configure(bg=bg, highlightbackground=dot)
        self.header_dot.configure(fg=dot, bg=bg)
        self.header_badge.configure(fg=fg, bg=bg)
        self.stage_label.configure(fg=fg)

    def _make_button(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        bg: str = COLORS["input_bg"],
        hover_bg: str = COLORS["border"],
        fg: str = COLORS["text"],
        font: tuple = ("Segoe UI", 9),
        pady: int = 6,
        padx: int = 12,
        border: bool = True,
    ) -> tk.Button:
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=hover_bg,
            activeforeground=fg,
            disabledforeground=COLORS["disabled_fg"],
            relief="flat",
            bd=0,
            cursor="hand2",
            font=font,
            padx=padx,
            pady=pady,
            highlightthickness=1 if border else 0,
            highlightbackground=COLORS["border"],
        )
        btn.bind("<Enter>", lambda _e: btn.configure(bg=hover_bg) if btn["state"] != "disabled" else None)
        btn.bind("<Leave>", lambda _e: btn.configure(bg=bg) if btn["state"] != "disabled" else None)
        return btn

    def _make_card(self, parent: tk.Widget, title: str, accent: str = COLORS["accent"]) -> tk.Frame:
        outer = tk.Frame(
            parent,
            bg=COLORS["surface"],
            padx=16,
            pady=12,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        hdr = tk.Frame(outer, bg=COLORS["surface"])
        hdr.pack(fill="x", pady=(0, 8))
        tk.Frame(hdr, bg=accent, width=3, height=13).pack(side="left", padx=(0, 7))
        tk.Label(
            hdr,
            text=title.upper(),
            font=("Segoe UI", 8, "bold"),
            fg=COLORS["text_soft"],
            bg=COLORS["surface"],
        ).pack(side="left")
        return outer

    def _make_stat_chip(self, parent: tk.Widget, label: str, var: tk.StringVar) -> tk.Frame:
        chip = tk.Frame(
            parent,
            bg=COLORS["surface_alt"],
            padx=10,
            pady=6,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        tk.Label(
            chip,
            text=label.upper(),
            font=("Segoe UI", 7, "bold"),
            fg=COLORS["text_muted"],
            bg=COLORS["surface_alt"],
        ).pack(anchor="w")
        tk.Label(
            chip,
            textvariable=var,
            font=("Segoe UI", 9, "bold"),
            fg=COLORS["text"],
            bg=COLORS["surface_alt"],
        ).pack(anchor="w")
        return chip

    def _build_ui(self) -> None:
        # Top Accent Strip
        tk.Frame(self, bg=COLORS["accent"], height=2).pack(fill="x")

        # Top Header Bar
        header = tk.Frame(
            self,
            bg=COLORS["surface"],
            padx=24,
            pady=13,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        header.pack(fill="x")

        left_h = tk.Frame(header, bg=COLORS["surface"])
        left_h.pack(side="left")

        title_row = tk.Frame(left_h, bg=COLORS["surface"])
        title_row.pack(anchor="w")
        tk.Label(
            title_row,
            text="◆",
            font=("Segoe UI", 14, "bold"),
            fg=COLORS["accent_light"],
            bg=COLORS["surface"],
        ).pack(side="left", padx=(0, 8))
        tk.Label(
            title_row,
            text="HTML to MP4 Converter",
            font=("Segoe UI", 16, "bold"),
            fg=COLORS["text"],
            bg=COLORS["surface"],
        ).pack(side="left")

        tk.Label(
            left_h,
            text="Auto-duration • Smart 9:16 crop • Caption sync • Emotional Hindi TTS • Offline music",
            font=("Segoe UI", 8),
            fg=COLORS["text_muted"],
            bg=COLORS["surface"],
        ).pack(anchor="w", pady=(2, 0))

        # Status Pill Badge with live dot
        self.header_badge_wrap = tk.Frame(
            header,
            bg=COLORS["accent_soft"],
            padx=11,
            pady=5,
            highlightthickness=1,
            highlightbackground=COLORS["accent"],
        )
        self.header_badge_wrap.pack(side="right")
        self.header_dot = tk.Label(
            self.header_badge_wrap,
            text="●",
            font=("Segoe UI", 8),
            fg=COLORS["accent_light"],
            bg=COLORS["accent_soft"],
        )
        self.header_dot.pack(side="left", padx=(0, 6))
        self.header_badge = tk.Label(
            self.header_badge_wrap,
            textvariable=self.stage_var,
            font=("Segoe UI", 8, "bold"),
            fg=COLORS["accent_light"],
            bg=COLORS["accent_soft"],
        )
        self.header_badge.pack(side="left")

        # Body 2-column grid
        body = tk.Frame(self, bg=COLORS["bg"], padx=20, pady=16)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=58)
        body.columnconfigure(1, weight=42)
        body.rowconfigure(0, weight=1)

        left_col = tk.Frame(body, bg=COLORS["bg"])
        left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 14))

        right_col = tk.Frame(body, bg=COLORS["bg"])
        right_col.grid(row=0, column=1, sticky="nsew")

        # --- LEFT: Card 1 - Source & Output ---
        src_card = self._make_card(left_col, "Source & Video Settings")
        src_card.pack(fill="x", pady=(0, 12))

        tk.Label(src_card, text="HTML File", font=("Segoe UI", 9, "bold"), fg=COLORS["text"], bg=COLORS["surface"]).pack(anchor="w")
        html_row = tk.Frame(src_card, bg=COLORS["surface"])
        html_row.pack(fill="x", pady=(4, 2))

        self.html_entry = tk.Entry(
            html_row,
            textvariable=self.html_path_var,
            font=("Segoe UI", 9),
            bg=COLORS["input_bg"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
        )
        self.html_entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))

        self.select_html_btn = self._make_button(
            html_row, text="Select HTML", command=self._select_html_file, font=("Segoe UI", 9, "bold"), pady=5
        )
        self.select_html_btn.pack(side="right")

        self.warning_label = tk.Label(
            src_card,
            textvariable=self.warning_var,
            font=("Segoe UI", 8),
            fg=COLORS["warning"],
            bg=COLORS["surface"],
            wraplength=490,
            justify="left",
            anchor="w",
        )
        self.warning_label.pack(fill="x", pady=(2, 8))

        # Duration | Auto-Detect | Resolution | FPS
        grid = tk.Frame(src_card, bg=COLORS["surface"])
        grid.pack(fill="x", pady=(0, 10))
        grid.columnconfigure(0, weight=2)
        grid.columnconfigure(1, weight=3)
        grid.columnconfigure(2, weight=1)

        dur_col = tk.Frame(grid, bg=COLORS["surface"])
        dur_col.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        tk.Label(dur_col, text="Duration (sec)", font=("Segoe UI", 8, "bold"), fg=COLORS["text_muted"], bg=COLORS["surface"]).pack(anchor="w", pady=(0, 3))
        dur_row = tk.Frame(dur_col, bg=COLORS["surface"])
        dur_row.pack(fill="x")
        self.duration_entry = tk.Entry(
            dur_row,
            textvariable=self.duration_var,
            font=("Segoe UI", 9),
            bg=COLORS["input_bg"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            width=7,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
        )
        self.duration_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 5))
        self.autodetect_btn = self._make_button(
            dur_row, text="Auto", command=self._auto_detect_now, font=("Segoe UI", 8, "bold"), pady=4, padx=8
        )
        self.autodetect_btn.pack(side="right")

        res_col = tk.Frame(grid, bg=COLORS["surface"])
        res_col.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        tk.Label(res_col, text="Output Ratio (Fixed)", font=("Segoe UI", 8, "bold"), fg=COLORS["text_muted"], bg=COLORS["surface"]).pack(anchor="w", pady=(0, 3))
        self.resolution_badge = tk.Label(
            res_col,
            text=f"▮  {FIXED_RES_LABEL}",
            font=("Segoe UI", 9, "bold"),
            fg=COLORS["accent_light"],
            bg=COLORS["accent_soft"],
            padx=10,
            pady=5,
            highlightthickness=1,
            highlightbackground=COLORS["accent"],
        )
        self.resolution_badge.pack(fill="x")

        fps_col = tk.Frame(grid, bg=COLORS["surface"])
        fps_col.grid(row=0, column=2, sticky="ew")
        tk.Label(fps_col, text="FPS", font=("Segoe UI", 8, "bold"), fg=COLORS["text_muted"], bg=COLORS["surface"]).pack(anchor="w", pady=(0, 3))
        self.fps_combo = ttk.Combobox(
            fps_col, textvariable=self.fps_var, values=FPS_OPTIONS, state="readonly", style="Dark.TCombobox", font=("Segoe UI", 9)
        )
        self.fps_combo.pack(fill="x")

        # Output folder
        tk.Label(src_card, text="Output Folder", font=("Segoe UI", 9, "bold"), fg=COLORS["text"], bg=COLORS["surface"]).pack(anchor="w")
        out_row = tk.Frame(src_card, bg=COLORS["surface"])
        out_row.pack(fill="x", pady=(4, 0))
        self.output_entry = tk.Entry(
            out_row,
            textvariable=self.output_dir_var,
            font=("Segoe UI", 9),
            bg=COLORS["input_bg"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
        )
        self.output_entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
        self.select_out_btn = self._make_button(
            out_row, text="Select Folder", command=self._select_output_folder, font=("Segoe UI", 9, "bold"), pady=5
        )
        self.select_out_btn.pack(side="right")

        # --- LEFT: Primary Actions (packed BOTTOM first so it is ALWAYS visible!) ---
        action_row = tk.Frame(left_col, bg=COLORS["bg"])
        action_row.pack(side="bottom", fill="x", pady=(10, 0))
        self.convert_btn = self._make_button(
            action_row,
            text="▶  CONVERT TO MP4",
            command=self._on_convert_click,
            bg=COLORS["accent"],
            hover_bg=COLORS["accent_hover"],
            fg="#FFFFFF",
            font=("Segoe UI", 11, "bold"),
            pady=12,
            border=False,
        )
        self.convert_btn.pack(side="left", fill="x", expand=True, padx=(0, 10))

        self.open_video_btn = self._make_button(
            action_row,
            text="↗  Open Video",
            command=self._open_video,
            bg=COLORS["surface"],
            hover_bg=COLORS["border"],
            fg=COLORS["text"],
            font=("Segoe UI", 10, "bold"),
            pady=12,
            padx=18,
        )
        self.open_video_btn.configure(state="disabled")
        self.open_video_btn.pack(side="right")

        # --- LEFT: Card 2 - Audio (Hindi TTS + Background Music) ---
        audio_card = self._make_card(left_col, "Hindi Voiceover & Background Music")
        audio_card.pack(fill="both", expand=True)

        tts_top = tk.Frame(audio_card, bg=COLORS["surface"])
        tts_top.pack(fill="x")
        self.tts_check = tk.Checkbutton(
            tts_top,
            text="Add Hindi Voiceover (Captions Only)",
            variable=self.tts_enabled_var,
            command=self._toggle_tts_controls,
            bg=COLORS["surface"],
            fg=COLORS["text"],
            activebackground=COLORS["surface"],
            activeforeground=COLORS["text"],
            selectcolor=COLORS["input_bg"],
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        self.tts_check.pack(side="left")

        self.tts_match_check = tk.Checkbutton(
            tts_top,
            text="Match length to voice",
            variable=self.tts_match_dur_var,
            bg=COLORS["surface"],
            fg=COLORS["text_muted"],
            activebackground=COLORS["surface"],
            activeforeground=COLORS["text"],
            selectcolor=COLORS["input_bg"],
            font=("Segoe UI", 8),
            cursor="hand2",
        )
        self.tts_match_check.pack(side="right")

        voice_row = tk.Frame(audio_card, bg=COLORS["surface"])
        voice_row.pack(fill="x", pady=(6, 6))
        tk.Label(voice_row, text="Voice:", font=("Segoe UI", 8), fg=COLORS["text_muted"], bg=COLORS["surface"]).pack(side="left", padx=(0, 6))
        self.tts_voice_combo = ttk.Combobox(
            voice_row,
            textvariable=self.tts_voice_var,
            values=list(HINDI_VOICES.keys()),
            state="readonly",
            style="Dark.TCombobox",
            width=28,
            font=("Segoe UI", 9),
        )
        self.tts_voice_combo.pack(side="left", fill="x", expand=True)

        self.tts_text_box = tk.Text(
            audio_card,
            height=3,
            font=("Segoe UI", 9),
            bg=COLORS["input_bg"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            wrap="word",
            padx=8,
            pady=6,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            highlightcolor=COLORS["accent"],
        )
        self.tts_text_box.pack(fill="both", expand=True, pady=(0, 7))

        tts_btns = tk.Frame(audio_card, bg=COLORS["surface"])
        tts_btns.pack(fill="x", pady=(0, 10))
        self.scan_captions_btn = self._make_button(
            tts_btns, text="Scan Captions (Full Timeline)", command=self._scan_captions_only, font=("Segoe UI", 8, "bold"), pady=5
        )
        self.scan_captions_btn.pack(side="left")
        self.dub_video_btn = self._make_button(
            tts_btns, text="Add Audio to Existing Video...", command=self._on_dub_video_click, font=("Segoe UI", 8), pady=5
        )
        self.dub_video_btn.pack(side="right")

        # Divider
        tk.Frame(audio_card, bg=COLORS["border"], height=1).pack(fill="x", pady=(0, 9))

        # Background music controls
        bgm_row1 = tk.Frame(audio_card, bg=COLORS["surface"])
        bgm_row1.pack(fill="x")
        self.bgm_check = tk.Checkbutton(
            bgm_row1,
            text="Add Suitable Background Music (Offline)",
            variable=self.bgm_enabled_var,
            command=self._toggle_bgm_controls,
            bg=COLORS["surface"],
            fg=COLORS["text"],
            activebackground=COLORS["surface"],
            activeforeground=COLORS["text"],
            selectcolor=COLORS["input_bg"],
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        self.bgm_check.pack(side="left")

        bgm_row2 = tk.Frame(audio_card, bg=COLORS["surface"])
        bgm_row2.pack(fill="x", pady=(6, 0))
        tk.Label(bgm_row2, text="Mood:", font=("Segoe UI", 8), fg=COLORS["text_muted"], bg=COLORS["surface"]).pack(side="left", padx=(0, 6))
        self.bgm_mood_combo = ttk.Combobox(
            bgm_row2,
            textvariable=self.bgm_mood_var,
            values=list(MOOD_LABELS.values()),
            state="readonly",
            style="Dark.TCombobox",
            width=22,
            font=("Segoe UI", 9),
        )
        self.bgm_mood_combo.pack(side="left", fill="x", expand=True, padx=(0, 10))
        tk.Label(bgm_row2, text="Vol:", font=("Segoe UI", 8), fg=COLORS["text_muted"], bg=COLORS["surface"]).pack(side="left", padx=(0, 5))
        self.bgm_vol_combo = ttk.Combobox(
            bgm_row2,
            textvariable=self.bgm_vol_var,
            values=list(BGM_VOLUMES.keys()),
            state="readonly",
            style="Dark.TCombobox",
            width=14,
            font=("Segoe UI", 9),
        )
        self.bgm_vol_combo.pack(side="right")


        # --- RIGHT: Live Processing Panel ---
        proc_card = self._make_card(right_col, "Live Processing", accent=COLORS["success"])
        proc_card.pack(fill="both", expand=True)

        # Quick Spec Stat Chips
        chips_grid = tk.Frame(proc_card, bg=COLORS["surface"])
        chips_grid.pack(fill="x", pady=(0, 10))
        for i in range(4):
            chips_grid.columnconfigure(i, weight=1)
        self._make_stat_chip(chips_grid, "Duration", self.chip_dur_var).grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self._make_stat_chip(chips_grid, "Output", self.chip_res_var).grid(row=0, column=1, sticky="ew", padx=(0, 5))
        self._make_stat_chip(chips_grid, "Rate", self.chip_fps_var).grid(row=0, column=2, sticky="ew", padx=(0, 5))
        self._make_stat_chip(chips_grid, "Captions", self.chip_caps_var).grid(row=0, column=3, sticky="ew")

        pct_row = tk.Frame(proc_card, bg=COLORS["surface"])
        pct_row.pack(fill="x", pady=(0, 6))
        tk.Label(
            pct_row,
            textvariable=self.pct_var,
            font=("Segoe UI", 28, "bold"),
            fg=COLORS["text"],
            bg=COLORS["surface"],
        ).pack(side="left")

        self.stage_label = tk.Label(
            pct_row,
            textvariable=self.stage_var,
            font=("Segoe UI", 9, "bold"),
            fg=COLORS["accent_light"],
            bg=COLORS["surface"],
            anchor="e",
        )
        self.stage_label.pack(side="right", anchor="s", pady=(0, 8))

        self.progress = ModernProgressBar(proc_card, height=11)
        self.progress.pack(fill="x", pady=(0, 8))

        self.status_label = tk.Label(
            proc_card,
            textvariable=self.status_var,
            font=("Segoe UI", 9),
            fg=COLORS["text_muted"],
            bg=COLORS["surface"],
            wraplength=360,
            justify="left",
            anchor="w",
        )
        self.status_label.pack(fill="x", pady=(0, 10))

        log_hdr = tk.Frame(proc_card, bg=COLORS["surface"])
        log_hdr.pack(fill="x", pady=(0, 5))
        tk.Label(
            log_hdr,
            text="ACTIVITY LOG",
            font=("Segoe UI", 8, "bold"),
            fg=COLORS["text_muted"],
            bg=COLORS["surface"],
        ).pack(side="left")
        self._make_button(
            log_hdr,
            text="Clear",
            command=self._clear_log,
            bg=COLORS["surface_alt"],
            hover_bg=COLORS["border"],
            font=("Segoe UI", 7),
            pady=2,
            padx=8,
        ).pack(side="right")

        log_wrap = tk.Frame(
            proc_card,
            bg=COLORS["log_bg"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        log_wrap.pack(fill="both", expand=True)

        self.log_text = tk.Text(
            log_wrap,
            font=("Consolas", 8),
            bg=COLORS["log_bg"],
            fg="#CBD5E1",
            relief="flat",
            wrap="word",
            padx=9,
            pady=8,
            state="disabled",
        )
        scrollbar = ttk.Scrollbar(
            log_wrap, orient="vertical", command=self.log_text.yview, style="Dark.Vertical.TScrollbar"
        )
        self.log_text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)

    # ------------------------------------------------------------------
    # Logging & State Helpers
    # ------------------------------------------------------------------

    def _append_log(self, message: str) -> None:
        if not message or message == self._last_logged_msg:
            return
        self._last_logged_msg = message
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{stamp}] {message}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self) -> None:
        self._last_logged_msg = ""
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _update_progress(self, pct: float, stage: str, message: str) -> None:
        pct_clamped = max(0.0, min(100.0, pct))
        self.progress.set(pct_clamped, COLORS["accent"])
        self.pct_var.set(f"{int(round(pct_clamped))}%")
        self.stage_var.set(stage)
        self.status_var.set(message)

        is_frame_tick = message.startswith("Frame ") or message.startswith("Capturing frame ") or message.startswith("Encoding frame ")
        if is_frame_tick:
            if "1 /" in message or "25%)" in message or "50%)" in message or "75%)" in message or "100%)" in message:
                self._append_log(message)
        else:
            self._append_log(message)

    def _toggle_tts_controls(self) -> None:
        enabled = self.tts_enabled_var.get()
        state = "normal" if enabled else "disabled"
        self.tts_voice_combo.configure(state="readonly" if enabled else "disabled")
        self.tts_match_check.configure(state=state)
        self.tts_text_box.configure(
            state=state,
            bg=COLORS["input_bg"] if enabled else COLORS["disabled_bg"],
            fg=COLORS["text"] if enabled else COLORS["disabled_fg"],
        )

    def _toggle_bgm_controls(self) -> None:
        enabled = self.bgm_enabled_var.get()
        self.bgm_mood_combo.configure(state="readonly" if enabled else "disabled")
        self.bgm_vol_combo.configure(state="readonly" if enabled else "disabled")

    def _set_controls_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self.html_entry.configure(state=state)
        self.select_html_btn.configure(state=state)
        self.duration_entry.configure(state=state)
        self.autodetect_btn.configure(state=state)
        self.fps_combo.configure(state="readonly" if enabled else "disabled")
        self.output_entry.configure(state=state)
        self.select_out_btn.configure(state=state)
        self.tts_check.configure(state=state)
        self.scan_captions_btn.configure(state=state)
        self.dub_video_btn.configure(state=state)
        self.bgm_check.configure(state=state)
        if enabled:
            self._toggle_tts_controls()
            self._toggle_bgm_controls()
        else:
            self.tts_voice_combo.configure(state="disabled")
            self.tts_match_check.configure(state="disabled")
            self.tts_text_box.configure(state="disabled")
            self.bgm_mood_combo.configure(state="disabled")
            self.bgm_vol_combo.configure(state="disabled")

    def _begin_busy(self, cancel_text: str = "CANCEL") -> None:
        self.is_busy = True
        self.cancel_event.clear()
        self.progress.set(0, COLORS["accent"])
        self.pct_var.set("0%")
        self.open_video_btn.configure(state="disabled")
        self._set_controls_enabled(False)
        self.status_label.configure(fg=COLORS["text_muted"])
        self._set_badge_color(COLORS["accent_light"], COLORS["accent_soft"], COLORS["accent"])
        self.convert_btn.configure(
            state="normal",
            text=f"■  {cancel_text}",
            bg=COLORS["danger"],
            activebackground=COLORS["danger_hover"],
        )

    def _end_busy(self) -> None:
        self.is_busy = False
        self._set_controls_enabled(True)
        self.convert_btn.configure(
            state="normal",
            text="▶  CONVERT TO MP4",
            bg=COLORS["accent"],
            activebackground=COLORS["accent_hover"],
        )

    def _get_tts_text(self) -> str:
        return self.tts_text_box.get("1.0", "end").strip()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _select_html_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Select HTML File",
            filetypes=[("HTML Files", "*.html *.htm"), ("All Files", "*.*")],
        )
        if not path:
            return
        html_path = Path(path)
        self.html_path_var.set(str(html_path))
        self._append_log(f"Selected HTML: {html_path.name}")

        if not self.output_dir_var.get().strip():
            self.output_dir_var.set(str(html_path.parent))

        external = detect_external_resources(html_path)
        if external:
            sample = external[0][:52] + "..." if len(external[0]) > 55 else external[0]
            msg = f"Warning: {len(external)} external resource(s) detected (e.g. {sample}). Blocked during render."
            self.warning_var.set(msg)
            self._append_log(msg)
        else:
            self.warning_var.set("")

        # Automatically scan duration & captions on upload!
        self._start_auto_detect(html_path)

    def _auto_detect_now(self) -> None:
        html_raw = self.html_path_var.get().strip()
        if not html_raw or not Path(html_raw).is_file():
            messagebox.showwarning(APP_NAME, "Please select an HTML file first.")
            return
        self._start_auto_detect(Path(html_raw))

    def _start_auto_detect(self, html_path: Path) -> None:
        if self.is_busy:
            return
        width, height = RESOLUTIONS.get(self.resolution_var.get(), (1280, 720))
        self._begin_busy("CANCEL SCAN")
        self._update_progress(2.0, "AUTO-DETECTING", f"Auto-detecting duration & captions for {html_path.name}...")

        def worker() -> None:
            def on_prog(pct: float, stage: str, msg: str) -> None:
                self.after(0, self._update_progress, pct, stage, msg)

            try:
                detected_dur, cues, summary = detect_html_duration_and_captions(
                    html_path=html_path,
                    width=width,
                    height=height,
                    progress_callback=on_prog,
                    cancel_event=self.cancel_event,
                )
                self.after(0, self._on_auto_detect_done, detected_dur, cues, summary)
            except ConversionCancelled:
                self.after(0, self._on_cancelled)
            except Exception as exc:
                self.after(0, self._on_error, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_auto_detect_done(self, detected_dur: float, cues: list[dict], summary: str) -> None:
        self._end_busy()
        self.duration_var.set(f"{detected_dur:.1f}")
        self.progress.set(100, COLORS["success"])
        self.pct_var.set("100%")
        self.stage_var.set("READY")
        self._set_badge_color(COLORS["success"], COLORS["success_soft"], COLORS["success"])
        self.status_label.configure(fg=COLORS["success"])
        self.status_var.set(summary)
        self._append_log(f"Timer set automatically to {detected_dur:.1f}s.")

        if cues:
            self.last_detected_cues = cues
            self._refresh_chips()
            self.tts_text_box.configure(state="normal")
            self.tts_text_box.delete("1.0", "end")
            self.tts_text_box.insert("1.0", "\n".join(c["text"] for c in cues))
            self._toggle_tts_controls()
            mood = detect_script_mood("\n".join(c["text"] for c in cues))
            self._append_log(f"Loaded {len(cues)} timed caption(s). Suggested music mood: {MOOD_LABELS[mood]}.")
        else:
            self.last_detected_cues = []
            self._refresh_chips()
            self._append_log("No caption/subtitle elements detected automatically.")

    def _scan_captions_only(self) -> None:
        if self.is_busy:
            return
        html_raw = self.html_path_var.get().strip()
        if not html_raw or not Path(html_raw).is_file():
            messagebox.showwarning(APP_NAME, "Please select an HTML file first.")
            return
        try:
            duration = float(self.duration_var.get().strip())
            if duration <= 0:
                raise ValueError
        except ValueError:
            self._start_auto_detect(Path(html_raw))
            return

        width, height = RESOLUTIONS.get(self.resolution_var.get(), (1280, 720))
        html_path = Path(html_raw)
        self._begin_busy("CANCEL SCAN")
        self._update_progress(2.0, "SCANNING CAPTIONS", f"Scanning {duration:.1f}s timeline for captions...")

        def worker() -> None:
            def on_prog(pct: float, msg: str) -> None:
                self.after(0, self._update_progress, pct, "SCANNING CAPTIONS", msg)

            try:
                cues = scan_captions_from_html(
                    html_path=html_path,
                    duration=duration,
                    width=width,
                    height=height,
                    sample_interval_ms=200,
                    progress_callback=on_prog,
                    cancel_event=self.cancel_event,
                )
                self.after(0, self._on_caption_scan_done, cues, duration)
            except ConversionCancelled:
                self.after(0, self._on_cancelled)
            except Exception as exc:
                self.after(0, self._on_error, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_caption_scan_done(self, cues: list[dict], duration: float) -> None:
        self._end_busy()
        self.progress.set(100, COLORS["success"] if cues else COLORS["warning"])
        self.pct_var.set("100%")
        if not cues:
            self.stage_var.set("READY")
            self._set_badge_color(COLORS["warning"], COLORS["warning_soft"], COLORS["warning"])
            self.status_label.configure(fg=COLORS["warning"])
            self.status_var.set(f"No captions found across {duration:.1f}s timeline.")
            return

        self.last_detected_cues = cues
        self._refresh_chips()
        self.tts_enabled_var.set(True)
        self._toggle_tts_controls()
        self.tts_text_box.delete("1.0", "end")
        self.tts_text_box.insert("1.0", "\n".join(c["text"] for c in cues))
        mood = detect_script_mood("\n".join(c["text"] for c in cues))
        self.stage_var.set("READY")
        self._set_badge_color(COLORS["success"], COLORS["success_soft"], COLORS["success"])
        self.status_label.configure(fg=COLORS["success"])
        self.status_var.set(f"Found {len(cues)} caption(s) across {duration:.1f}s. Mood: {MOOD_LABELS[mood]}.")
        self._append_log(f"Loaded {len(cues)} timed caption(s) into script box.")

    def _select_output_folder(self) -> None:
        folder = filedialog.askdirectory(title="Select Output Folder")
        if folder:
            self.output_dir_var.set(folder)
            self._append_log(f"Output folder: {folder}")

    def _on_dub_video_click(self) -> None:
        if self.is_busy:
            return
        tts_text = self._get_tts_text() if self.tts_enabled_var.get() else ""
        bgm_on = self.bgm_enabled_var.get()
        if not tts_text and not bgm_on:
            messagebox.showwarning(
                APP_NAME, "Enable Hindi Voiceover (with text) or Background Music first."
            )
            return

        video_file = filedialog.askopenfilename(
            title="Select Existing Video File",
            filetypes=[("MP4 Videos", "*.mp4"), ("All Video Files", "*.mp4 *.mkv *.mov *.avi")],
        )
        if not video_file:
            return

        video_path = Path(video_file)
        out_dir = Path(self.output_dir_var.get().strip() or str(video_path.parent))
        output_path = out_dir / f"{video_path.stem}_audio.mp4"
        if output_path.exists():
            if not messagebox.askyesno(
                "Overwrite Existing Video?",
                f"The file already exists:\n{output_path}\n\nDo you want to overwrite it?",
            ):
                return

        voice_id = HINDI_VOICES[self.tts_voice_var.get()]
        bgm_mood = MOOD_LABEL_TO_KEY[self.bgm_mood_var.get()]
        bgm_vol = BGM_VOLUMES[self.bgm_vol_var.get()]

        self._begin_busy("CANCEL")
        self._update_progress(2.0, "PREPARING", f"Adding audio to {video_path.name}...")

        def worker() -> None:
            def on_prog(pct: float, stage: str, msg: str) -> None:
                self.after(0, self._update_progress, pct, stage, msg)

            try:
                add_audio_to_existing_video(
                    video_path=video_path,
                    output_path=output_path,
                    tts_text=tts_text or None,
                    tts_voice=voice_id,
                    bgm_enabled=bgm_on,
                    bgm_mood=bgm_mood,
                    bgm_volume=bgm_vol,
                    progress_callback=on_prog,
                    cancel_event=self.cancel_event,
                )
                self.after(0, self._on_success, output_path, [])
            except ConversionCancelled:
                self.after(0, self._on_cancelled)
            except Exception as exc:
                self.after(0, self._on_error, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_convert_click(self) -> None:
        if self.is_busy:
            self.cancel_event.set()
            self.stage_var.set("CANCELLING")
            self.status_var.set("Cancelling operation...")
            self._append_log("Cancel requested by user...")
            self.convert_btn.configure(state="disabled")
            return

        html_raw = self.html_path_var.get().strip()
        if not html_raw:
            messagebox.showwarning(APP_NAME, "Please select an HTML file first.")
            return
        html_path = Path(html_raw)
        if not html_path.is_file() or html_path.suffix.lower() not in {".html", ".htm"}:
            messagebox.showerror(APP_NAME, "Please select a valid .html or .htm file.")
            return

        dur_raw = self.duration_var.get().strip().lower()
        auto_dur_needed = dur_raw in {"", "auto"}
        duration = 0.0
        if not auto_dur_needed:
            try:
                duration = float(dur_raw)
                if duration <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror(APP_NAME, "Duration must be a positive number (or 'Auto').")
                return

        res_key = FIXED_RES_LABEL
        width, height = FIXED_WIDTH, FIXED_HEIGHT
        fps = int(self.fps_var.get())

        out_raw = self.output_dir_var.get().strip()
        if not out_raw:
            messagebox.showwarning(APP_NAME, "Please select an output folder.")
            return
        output_path = Path(out_raw) / f"{html_path.stem}.mp4"

        if output_path.exists():
            if not messagebox.askyesno(
                "Overwrite Existing Video?",
                f"The file already exists:\n{output_path}\n\nDo you want to overwrite it?",
            ):
                return

        tts_enabled = self.tts_enabled_var.get()
        tts_text = self._get_tts_text() if tts_enabled else None
        tts_voice = HINDI_VOICES[self.tts_voice_var.get()]
        tts_match_dur = self.tts_match_dur_var.get()

        bgm_enabled = self.bgm_enabled_var.get()
        bgm_mood = MOOD_LABEL_TO_KEY[self.bgm_mood_var.get()]
        bgm_vol = BGM_VOLUMES[self.bgm_vol_var.get()]

        self._begin_busy("CANCEL CONVERSION")
        self._append_log(f"--- Starting conversion: {html_path.name} ({res_key}, {fps} fps) ---")

        def worker() -> None:
            def on_prog(pct: float, stage: str, msg: str) -> None:
                self.after(0, self._update_progress, pct, stage, msg)

            try:
                final_dur = duration
                final_tts_text = tts_text
                final_tts_cues: Optional[list[dict]] = None

                # Reuse exact timed cues when they still match the script box text
                if tts_enabled and self.last_detected_cues:
                    joined_cues = "\n".join(c["text"] for c in self.last_detected_cues).strip()
                    if (final_tts_text or "").strip() == joined_cues:
                        final_tts_cues = self.last_detected_cues

                if auto_dur_needed or (tts_enabled and not (final_tts_text or "").strip()):
                    on_prog(1.0, "AUTO-DETECTING", "Scanning HTML timeline for duration & captions...")
                    det_dur, cues, summary = detect_html_duration_and_captions(
                        html_path=html_path,
                        width=width,
                        height=height,
                        progress_callback=lambda p, s, m: on_prog(p * 0.1, s, m),
                        cancel_event=self.cancel_event,
                    )
                    if auto_dur_needed:
                        final_dur = det_dur
                        self.after(0, lambda d=det_dur: self.duration_var.set(f"{d:.1f}"))
                    on_prog(10.0, "AUTO-DETECTING", summary)
                    if tts_enabled and not (final_tts_text or "").strip():
                        if cues:
                            final_tts_cues = cues
                            final_tts_text = "\n".join(c["text"] for c in cues)
                        else:
                            raise ValueError("No captions found for Hindi voiceover. Paste text manually.")

                blocked_urls = convert_html_to_mp4(
                    html_path=html_path,
                    output_path=output_path,
                    duration=final_dur,
                    width=width,
                    height=height,
                    fps=fps,
                    progress_callback=on_prog,
                    cancel_event=self.cancel_event,
                    tts_text=final_tts_text,
                    tts_cues=final_tts_cues,
                    tts_voice=tts_voice,
                    tts_match_duration=tts_match_dur,
                    bgm_enabled=bgm_enabled,
                    bgm_mood=bgm_mood,
                    bgm_volume=bgm_vol,
                )
                self.after(0, self._on_success, output_path, blocked_urls)
            except ConversionCancelled:
                self.after(0, self._on_cancelled)
            except Exception as exc:
                self.after(0, self._on_error, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_success(self, output_path: Path, blocked_urls: list[str]) -> None:
        self._end_busy()
        self.progress.set(100, COLORS["success"])
        self.pct_var.set("100%")
        self.stage_var.set("COMPLETE")
        self._set_badge_color(COLORS["success"], COLORS["success_soft"], COLORS["success"])
        self.last_output_path = output_path
        self.open_video_btn.configure(state="normal", bg=COLORS["success"], fg="#FFFFFF")
        self.status_label.configure(fg=COLORS["success"])
        self.status_var.set(f"Complete! Saved: {output_path}")
        self._append_log(f"SUCCESS: {output_path}")

        msg = f"Video created successfully!\n\n{output_path}"
        if blocked_urls:
            msg += f"\n\nNote: {len(blocked_urls)} external resource(s) were blocked during render."
        messagebox.showinfo(APP_NAME, msg)

    def _on_cancelled(self) -> None:
        self._end_busy()
        self.progress.set(0, COLORS["warning"])
        self.pct_var.set("0%")
        self.stage_var.set("CANCELLED")
        self._set_badge_color(COLORS["warning"], COLORS["warning_soft"], COLORS["warning"])
        self.status_label.configure(fg=COLORS["warning"])
        self.status_var.set("Cancelled by user.")
        self._append_log("Operation cancelled.")

    def _on_error(self, error_message: str) -> None:
        self._end_busy()
        self.progress.set(100, COLORS["danger"])
        self.stage_var.set("ERROR")
        self._set_badge_color(COLORS["danger"], "#4C0519", COLORS["danger"])
        self.status_label.configure(fg=COLORS["danger"])
        self.status_var.set(f"Error: {error_message.splitlines()[0]}")
        self._append_log(f"ERROR: {error_message.splitlines()[0]}")
        messagebox.showerror(APP_NAME, f"Operation failed:\n\n{error_message}")

    def _open_video(self) -> None:
        if self.last_output_path and self.last_output_path.is_file():
            try:
                if sys.platform == "win32":
                    os.startfile(str(self.last_output_path))
                else:
                    subprocess.Popen(["xdg-open", str(self.last_output_path)])
            except OSError as exc:
                messagebox.showerror(APP_NAME, f"Could not open video:\n{exc}")
        else:
            messagebox.showwarning(APP_NAME, "Output video file not found.")

    def _on_close(self) -> None:
        if self.is_busy:
            if not messagebox.askyesno(APP_NAME, "An operation is running. Cancel it and exit?"):
                return
            self.cancel_event.set()
        self.destroy()


# ---------------------------------------------------------------------------
# Entry Point (GUI or optional --cli)
# ---------------------------------------------------------------------------


def _run_cli(args: argparse.Namespace) -> int:
    def cb(pct: float, stage: str, msg: str) -> None:
        print(f"[{pct:5.1f}%] [{stage}] {msg}", flush=True)

    if args.detect_duration:
        html_path = Path(args.input).resolve()
        dur, cues, summary = detect_html_duration_and_captions(
            html_path=html_path,
            progress_callback=cb,
        )
        print(f"Detected Duration: {dur:.1f}s")
        print(f"Summary: {summary}")
        print(f"Captions ({len(cues)}):")
        for i, c in enumerate(cues, 1):
            print(f"  {i}. [{c['start']:.2f}s - {c['end']:.2f}s] {c['text']}")
        return 0

    if args.scan_captions:
        html_path = Path(args.input).resolve()
        cues = scan_captions_from_html(
            html_path=html_path,
            duration=args.duration,
            progress_callback=lambda p, m: cb(p, "SCAN", m),
        )
        print(f"Found {len(cues)} caption(s):")
        for i, c in enumerate(cues, 1):
            print(f"  {i}. [{c['start']:.2f}s - {c['end']:.2f}s] {c['text']}")
        return 0

    if args.mux_video:
        video_path = Path(args.mux_video).resolve()
        output_path = Path(args.output).resolve()
        add_audio_to_existing_video(
            video_path=video_path,
            output_path=output_path,
            tts_text=args.tts_text,
            tts_voice=args.tts_voice,
            bgm_enabled=args.bgm,
            bgm_mood=args.bgm_mood,
            bgm_volume=args.bgm_volume,
            progress_callback=cb,
        )
        print(f"Saved: {output_path}")
        return 0

    html_path = Path(args.input).resolve()
    output_path = Path(args.output).resolve()
    res_map = {
        "720p": (1280, 720),
        "1080p": (1920, 1080),
        "1440p": (2560, 1440),
        "4k": (3840, 2160),
        "720p-9x16": (720, 1280),
        "1080p-9x16": (1080, 1920),
        "1440p-9x16": (1440, 2560),
        "4k-9x16": (2160, 3840),
        "9:16": (1080, 1920),
    }
    width, height = res_map[args.resolution.lower()]

    final_dur = args.duration
    final_tts: Optional[str] = args.tts_text if args.tts else None
    final_cues: Optional[list[dict]] = None

    if final_dur is None or (args.tts and not final_tts):
        det_dur, cues, summary = detect_html_duration_and_captions(html_path=html_path, width=width, height=height, progress_callback=cb)
        if final_dur is None:
            final_dur = det_dur
        if args.tts and not final_tts:
            final_cues = cues
            final_tts = "\n".join(c["text"] for c in cues)

    blocked = convert_html_to_mp4(
        html_path=html_path,
        output_path=output_path,
        duration=final_dur,
        width=width,
        height=height,
        fps=args.fps,
        progress_callback=cb,
        tts_text=final_tts,
        tts_cues=final_cues,
        tts_voice=args.tts_voice,
        tts_match_duration=not args.tts_no_match,
        bgm_enabled=args.bgm,
        bgm_mood=args.bgm_mood,
        bgm_volume=args.bgm_volume,
    )
    if blocked:
        print(f"Blocked {len(blocked)} external resource(s): {blocked}")
    print(f"Saved: {output_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--cli", action="store_true")
    parser.add_argument("--input", help="Input HTML file")
    parser.add_argument("--output", help="Output MP4 file")
    parser.add_argument("--duration", type=float, default=None, help="Duration in seconds (auto-detected if omitted)")
    parser.add_argument(
        "--resolution",
        choices=["720p", "1080p", "1440p", "4k", "4K", "720p-9x16", "1080p-9x16", "1440p-9x16", "4k-9x16", "9:16"],
        default="1080p-9x16",
    )
    parser.add_argument("--fps", type=int, choices=[24, 30, 60], default=30)
    parser.add_argument("--detect-duration", action="store_true")
    parser.add_argument("--scan-captions", action="store_true")
    parser.add_argument("--tts", action="store_true")
    parser.add_argument("--tts-text", default=None)
    parser.add_argument("--tts-voice", default="hi-IN-SwaraNeural")
    parser.add_argument("--tts-no-match", action="store_true")
    parser.add_argument("--bgm", action="store_true", help="Add mood-matched background music")
    parser.add_argument("--bgm-mood", default="auto", choices=list(MOOD_LABELS.keys()))
    parser.add_argument("--bgm-volume", type=float, default=0.18)
    parser.add_argument("--mux-video", help="Add audio to existing MP4")
    args = parser.parse_args()

    if args.cli:
        if args.detect_duration or args.scan_captions:
            if not args.input:
                parser.error("--detect-duration/--scan-captions requires --input")
            return _run_cli(args)
        if not args.output or (not args.input and not args.mux_video):
            parser.error("--cli requires --output and either --input or --mux-video")
        return _run_cli(args)

    configure_playwright_browsers_path()
    app = HTMLToMP4App()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
