"""
Offline Mood-Matched Background Music Generator
Synthesizes warm, smooth ambient stereo WAV music tailored to the mood of
a script or story (English, Hindi Devanagari, and Hinglish keyword detection).
Uses only Python standard library modules — 100% offline.
"""

from __future__ import annotations

import math
import re
import struct
import wave
from pathlib import Path
from typing import Tuple


MOOD_LABELS: dict[str, str] = {
    "auto": "Auto-Detect from Script",
    "calm": "Calm / Inspiring",
    "emotional": "Emotional / Sad",
    "happy": "Happy / Upbeat",
    "suspense": "Suspense / Thriller",
    "tech": "Tech / Modern",
    "epic": "Epic / Motivational",
}

_MOOD_KEYWORDS: dict[str, list[str]] = {
    "suspense": [
        "dark", "mystery", "horror", "secret", "danger", "thriller", "ghost", "shadow",
        "night", "fear", "scary", "crime", "kill", "blood", "haunted",
        "raaz", "darr", "bhoot", "khatra", "raat", "andhera", "khoon", "rahasya",
        "रहस्य", "डर", "खतरा", "भूत", "रात", "अंधेरा", "खून", "डरावना", "साया", "अपराध",
    ],
    "emotional": [
        "sad", "heart", "tear", "miss", "alone", "memory", "lost", "pain", "cry", "goodbye",
        "love", "sorry", "emotional", "broken",
        "dard", "yaad", "judai", "akela", "aansu", "dukh", "dil", "pyaar", "alvida", "rona",
        "दुख", "दर्द", "याद", "दिल", "अकेला", "आँसू", "प्यार", "जुदाई", "अलविदा", "भावना",
    ],
    "epic": [
        "power", "win", "hero", "victory", "war", "battle", "dream", "success", "fight",
        "champion", "rise", "strong", "unstoppable", "goal", "achieve", "legend",
        "jeet", "jung", "shakti", "safalta", "junoon", "mehnat", "sangharsh", "taqat",
        "शक्ति", "जीत", "सफलता", "संघर्ष", "जुनून", "युद्ध", "विजय", "मेहनत", "सपना", "हीरो",
    ],
    "happy": [
        "happy", "fun", "joy", "celebrate", "party", "smile", "laugh", "excited", "awesome",
        "great", "wonderful", "music", "dance", "friend", "gift", "festival",
        "khushi", "maza", "muskan", "dost", "tyohar", "utsaav", "jashn", "badhai",
        "खुशी", "मज़ा", "मुस्कान", "दोस्त", "त्योहार", "उत्सव", "जश्न", "बधाई", "आनंद", "हंसी",
    ],
    "tech": [
        "ai", "tech", "code", "future", "html", "video", "app", "digital", "robot", "software",
        "computer", "internet", "automation", "automatic", "python", "data", "converter", "web",
        "mp4", "animation", "feature", "system", "smart",
        "takneek", "bhavishya", "computer", "video", "automatic",
        "तकनीक", "भविष्य", "कंप्यूटर", "एआई", "ऑटोमैटिक", "वीडियो", "कोड", "ऐप", "सिस्टम",
    ],
    "calm": [
        "peace", "story", "life", "learn", "guide", "calm", "nature", "morning", "relax",
        "mind", "focus", "breathe", "simple", "welcome", "thanks", "hello",
        "shanti", "kahani", "zindagi", "namaste", "dhanyawad", "seekh", "subah",
        "शांत", "शांति", "कहानी", "जिंदगी", "नमस्ते", "धन्यवाद", "सीख", "सुबह", "प्रकृति",
    ],
}

# Chord progressions in Hz (root + warm triad/7th voicings)
_PROGRESSIONS: dict[str, list[Tuple[float, ...]]] = {
    "calm": [
        (130.81, 196.00, 246.94, 329.63),  # Cmaj7
        (98.00, 146.83, 196.00, 246.94),   # G
        (110.00, 164.81, 196.00, 261.63),  # Am7
        (87.31, 130.81, 174.61, 220.00),   # Fmaj7
    ],
    "emotional": [
        (110.00, 164.81, 220.00, 261.63),  # Am
        (87.31, 130.81, 174.61, 220.00),   # F
        (130.81, 196.00, 261.63, 329.63),  # C
        (98.00, 146.83, 196.00, 246.94),   # G
    ],
    "happy": [
        (130.81, 196.00, 261.63, 329.63),  # C
        (146.83, 220.00, 293.66, 369.99),  # D
        (164.81, 246.94, 329.63, 392.00),  # Em
        (196.00, 246.94, 293.66, 392.00),  # G
    ],
    "suspense": [
        (73.42, 110.00, 155.56, 220.00),   # Dm(b5) tense drone
        (69.30, 103.83, 146.83, 207.65),   # C# dark tension
        (73.42, 110.00, 130.81, 220.00),   # Dm7 low
        (65.41, 98.00, 146.83, 196.00),    # Csus
    ],
    "tech": [
        (110.00, 164.81, 246.94, 329.63),  # Asus2
        (130.81, 196.00, 246.94, 293.66),  # Cmaj9
        (146.83, 220.00, 293.66, 329.63),  # Dsus2
        (98.00, 146.83, 220.00, 293.66),   # Gsus2
    ],
    "epic": [
        (82.41, 123.47, 164.81, 246.94),   # E5
        (65.41, 98.00, 130.81, 196.00),    # C5
        (98.00, 146.83, 196.00, 293.66),   # G5
        (73.42, 110.00, 146.83, 220.00),   # D5
    ],
}

# Character of each mood: chord length (s), pulse speed (Hz), pulse depth, brightness
_MOOD_STYLE: dict[str, dict[str, float]] = {
    "calm":      {"chord_sec": 4.0, "pulse_hz": 0.0,  "pulse_depth": 0.0,  "shimmer": 0.14},
    "emotional": {"chord_sec": 5.0, "pulse_hz": 0.0,  "pulse_depth": 0.0,  "shimmer": 0.08},
    "happy":     {"chord_sec": 2.5, "pulse_hz": 2.0,  "pulse_depth": 0.22, "shimmer": 0.22},
    "suspense":  {"chord_sec": 4.5, "pulse_hz": 1.1,  "pulse_depth": 0.30, "shimmer": 0.05},
    "tech":      {"chord_sec": 3.2, "pulse_hz": 1.8,  "pulse_depth": 0.18, "shimmer": 0.20},
    "epic":      {"chord_sec": 3.0, "pulse_hz": 1.5,  "pulse_depth": 0.26, "shimmer": 0.18},
}


def detect_script_mood(text: str) -> str:
    """Choose the best matching background music mood from script/captions."""
    if not text or not text.strip():
        return "calm"

    lowered = text.lower()
    scores: dict[str, int] = {m: 0 for m in _MOOD_KEYWORDS}

    for mood, words in _MOOD_KEYWORDS.items():
        for w in words:
            if w.isascii():
                if re.search(rf"\b{re.escape(w)}\b", lowered):
                    scores[mood] += 2
            else:
                if w in text:
                    scores[mood] += 3

    best_mood = max(scores, key=lambda m: scores[m])
    if scores[best_mood] <= 0:
        return "calm"
    return best_mood


def generate_ambient_bgm(
    output_wav: Path,
    duration: float,
    mood: str = "calm",
    sample_rate: int = 22050,
) -> Path:
    """
    Generate a warm, smooth stereo ambient background music WAV file
    of the exact requested duration. Uses 22.05 kHz for fast generation
    and warm analog-like tone (FFmpeg resamples cleanly to 44.1 kHz AAC).
    """
    if mood not in _PROGRESSIONS:
        mood = "calm"

    duration = max(1.0, float(duration))
    total_samples = int(duration * sample_rate)
    progression = _PROGRESSIONS[mood]
    style = _MOOD_STYLE[mood]
    chord_sec = style["chord_sec"]
    pulse_hz = style["pulse_hz"]
    pulse_depth = style["pulse_depth"]
    shimmer = style["shimmer"]

    fade_in = min(1.2, duration * 0.2)
    fade_out = min(2.0, duration * 0.25)
    xfade = min(1.0, chord_sec * 0.35)

    two_pi = 2.0 * math.pi
    buf = bytearray(total_samples * 4)  # stereo 16-bit PCM

    # Soft one-pole low-pass state for warm analog pad feel
    lp_l = 0.0
    lp_r = 0.0
    alpha = 0.14

    for i in range(total_samples):
        t = i / sample_rate

        # Current chord + smooth crossfade into next chord
        chord_pos = t / chord_sec
        chord_idx = int(chord_pos) % len(progression)
        next_idx = (chord_idx + 1) % len(progression)
        in_chord_t = t % chord_sec

        blend = 0.0
        if in_chord_t > (chord_sec - xfade):
            blend = (in_chord_t - (chord_sec - xfade)) / xfade

        cur_chord = progression[chord_idx]
        nxt_chord = progression[next_idx]

        # Compute stereo detuned pad sample
        sig_l = 0.0
        sig_r = 0.0
        for v_idx, (f1, f2) in enumerate(zip(cur_chord, nxt_chord)):
            freq = f1 * (1.0 - blend) + f2 * blend if blend > 0 else f1
            # Gentle stereo detune for width
            detune = 0.0025 * (v_idx - 1.5)
            p_l = two_pi * freq * (1.0 - detune) * t
            p_r = two_pi * freq * (1.0 + detune) * t
            weight = 0.42 if v_idx == 0 else 0.22
            sig_l += weight * (math.sin(p_l) + shimmer * math.sin(2.0 * p_l))
            sig_r += weight * (math.sin(p_r) + shimmer * math.sin(2.0 * p_r))

        # Subtle rhythmic pulse for upbeat/tech/epic/suspense moods
        if pulse_hz > 0.0:
            pulse = 1.0 - pulse_depth * (0.5 - 0.5 * math.cos(two_pi * pulse_hz * t))
            sig_l *= pulse
            sig_r *= pulse

        # Smooth fade-in and fade-out
        env = 1.0
        if t < fade_in:
            env *= t / fade_in
        elif t > duration - fade_out:
            env *= max(0.0, (duration - t) / fade_out)

        # Low-pass filter for warm non-fatiguing sound
        lp_l += alpha * (sig_l * env - lp_l)
        lp_r += alpha * (sig_r * env - lp_r)

        # Normalize to comfortable headroom
        out_l = max(-0.92, min(0.92, lp_l * 0.55))
        out_r = max(-0.92, min(0.92, lp_r * 0.55))

        struct.pack_into("<hh", buf, i * 4, int(out_l * 32767), int(out_r * 32767))

    output_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(buf)

    return output_wav
