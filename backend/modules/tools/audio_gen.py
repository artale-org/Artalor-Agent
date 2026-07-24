# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

# modules/tools/audio_gen.py
from langchain_core.tools import BaseTool
# from kokoro_onnx import Kokoro
# import soundfile as sf
import uuid
# import torch
# from diffusers.pipelines.audioldm2.pipeline_audioldm2 import AudioLDM2Pipeline
from typing import List, Union, Literal
from pydantic import BaseModel, Field
import os
import replicate
import requests
from datetime import datetime
import numpy as np
from modules.infra import CircuitOpenError
from modules.tools.reliability import run_replicate_prediction


def _download_to_file(url: str, out_path: str, *, connect_timeout: float = 10.0,
                      read_timeout: float = 120.0, retries: int = 3) -> str:
    """Download a remote asset (e.g. Replicate output URL) to ``out_path`` with a
    bounded HTTP timeout + retry.

    A bare ``requests.get(url)`` has no timeout, so a hung upstream connection
    blocks the whole workflow forever (observed as a narrative render stalling
    after a TTS prediction succeeded but before the next segment started). The
    finite timeout turns a hang into a retryable error.
    """
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(url, timeout=(connect_timeout, read_timeout))
            resp.raise_for_status()
            with open(out_path, "wb") as f:
                f.write(resp.content)
            return out_path
        except Exception as e:  # noqa: BLE001 - retry on any transport error
            last_err = e
            print(f"⚠️ [download] attempt {attempt}/{retries} failed for {url[:60]}...: {e}")
    raise RuntimeError(f"Failed to download asset after {retries} attempts: {last_err}")
from moviepy import VideoFileClip, AudioFileClip, CompositeAudioClip, concatenate_videoclips, concatenate_audioclips
from moviepy.audio.AudioClip import AudioArrayClip

# NOTE: moviepy 2.x API. Video effects (crossfade/fade) live under
# ``moviepy.video.fx`` as effect CLASSES applied via ``clip.with_effects([...])``.
# ``TextClip``/``CompositeVideoClip`` are used for burned-in subtitles. All of
# these are imported lazily inside helpers so a missing/altered moviepy build
# degrades gracefully instead of breaking module import.


# Define structured output data model
class Narration(BaseModel):
    type: Literal["narration"] = Field(default="narration")
    voice_actor: str = Field(..., description="Voice actor/persona, e.g., Morgan Freeman")
    emotion: str = Field(..., description="Vocal emotion, e.g., calm, excited, sad")
    content: str = Field(..., description="Narration content")
    start_time: float = Field(..., description="Start time in seconds")
    end_time: float = Field(..., description="End time in seconds")


class AmbientSound(BaseModel):
    type: Literal["ambient_sound"] = Field(default="ambient_sound")
    description: str = Field(..., description="Detailed description of ambient sound")
    start_time: float = Field(..., description="Start time in seconds")
    end_time: float = Field(..., description="End time in seconds")


AudioSegment = Union[Narration, AmbientSound]


class AudioScript(BaseModel):
    segments: List[AudioSegment]


def replicate_tts(
    text: str,
    voice: str = None,
    model: str = "lucataco/xtts",
    output_dir: str = "audios",
    speed: float = None,
    *,
    max_retries=None,
    should_abort=None,
    **kwargs,
) -> str:
    """Generate TTS via Replicate model and return local file path.

    Bounded polling + retry/breaker via
    :func:`modules.tools.reliability.run_replicate_prediction`; on timeout,
    provider failure, cooperative abort, or an open circuit this raises
    ``RuntimeError`` (matching the previous failure contract) so the caller can
    degrade a single audio segment gracefully.
    """
    inputs = {"text": text}

    # Prefer explicit voice_id when available; fall back to generic voice for other models.
    if kwargs.get("voice_id"):
        inputs["voice_id"] = kwargs["voice_id"]
    elif voice:
        inputs["voice"] = voice

    if speed is not None:
        inputs["speed"] = speed

    # Pass through model-specific TTS parameters when provided.
    passthrough_keys = {
        "audio_format",
        "bitrate",
        "channel",
        "emotion",
        "english_normalization",
        "language_boost",
        "pitch",
        "sample_rate",
        "subtitle_enable",
        "voice_id",
        "volume",
    }
    for key in passthrough_keys:
        if key in kwargs and kwargs[key] is not None:
            inputs[key] = kwargs[key]

    try:
        # W4: route through the provider registry (resolves to ReplicateProvider
        # for these models). The provider reuses W1's run_replicate_prediction, so
        # polling/retry/breaker behaviour is unchanged. We keep the RuntimeError
        # failure contract here so a single audio segment degrades as before.
        from modules.providers import get_registry, GenerationRequest

        request = GenerationRequest(
            model=model, kind="tts", prompt=text, params=inputs,
            max_retries=max_retries, should_abort=should_abort,
        )
        output = get_registry().generate(request)
    except CircuitOpenError as e:
        raise RuntimeError(f"Replicate TTS circuit open: {e}")
    if output is None:
        # Bounded poll timed out, provider failed, or cooperative abort.
        raise RuntimeError("Replicate TTS failed: no output (timeout/failed/aborted)")
    url = output if isinstance(output, str) else output[0]
    os.makedirs(output_dir, exist_ok=True)
    ts = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    out_path = os.path.join(output_dir, f"tts_{ts}.mp3")
    _download_to_file(url, out_path)
    return out_path

def replicate_bgm(prompt: str, duration_s: float = 20.0, model: str = "stability-ai/stable-audio-open-1.0", output_dir: str = "audios", *, max_retries=None, should_abort=None) -> str:
    """Generate background music via Replicate model and return local file path.

    Uses bounded polling + retry/breaker; raises ``RuntimeError`` on
    timeout/failure/abort/open-circuit so a single BGM segment degrades cleanly.
    """
    inputs = { "prompt": prompt, "duration": int(duration_s + 0.99) }  # input for duration is int
    try:
        # W4: route through the provider registry (ReplicateProvider). Reuses
        # W1's run_replicate_prediction under the hood; RuntimeError contract kept.
        from modules.providers import get_registry, GenerationRequest

        request = GenerationRequest(
            model=model, kind="bgm", prompt=prompt, params=inputs,
            max_retries=max_retries, should_abort=should_abort,
        )
        output = get_registry().generate(request)
    except CircuitOpenError as e:
        raise RuntimeError(f"Replicate BGM circuit open: {e}")
    if output is None:
        raise RuntimeError("Replicate BGM failed: no output (timeout/failed/aborted)")
    url = output if isinstance(output, str) else output[0]
    os.makedirs(output_dir, exist_ok=True)
    ts = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    out_path = os.path.join(output_dir, f"bgm_{ts}.mp3")
    _download_to_file(url, out_path)
    return out_path

# --- Added: Simple editing utility to mux video + narration + bgm ---

def _compute_rms(audio_array: np.ndarray) -> float:
    if audio_array.size == 0:
        return 0.0
    # ensure float
    arr = audio_array.astype(np.float32, copy=False)
    return float(np.sqrt(np.mean(np.square(arr))))

def _normalize_audio_clip(clip: AudioFileClip, target_rms: float) -> AudioArrayClip:
    """Return a new AudioArrayClip whose RMS matches target_rms (simple RMS normalization)."""
    try:
        fps = getattr(clip, 'fps', 44100)
        arr = clip.to_soundarray(fps=fps)
        rms = _compute_rms(arr)
        if rms <= 0.0:
            # silent or invalid, return silent clip of same duration
            num_samples = int(max(clip.duration, 0) * fps)
            channels = arr.shape[1] if arr.ndim == 2 else 1
            silent = np.zeros((num_samples, channels), dtype=np.float32)
            return AudioArrayClip(silent, fps=fps).with_duration(clip.duration)
        scale = target_rms / rms
        arr2 = np.clip(arr * scale, -1.0, 1.0).astype(np.float32)
        return AudioArrayClip(arr2, fps=fps).with_duration(clip.duration)
    except Exception:
        # On failure, fall back to original
        return clip

def _scale_audio_clip(clip: AudioFileClip, factor: float) -> AudioArrayClip:
    """Return a new AudioArrayClip scaled by factor."""
    try:
        fps = getattr(clip, 'fps', 44100)
        arr = clip.to_soundarray(fps=fps)
        arr2 = np.clip(arr * factor, -1.0, 1.0).astype(np.float32)
        return AudioArrayClip(arr2, fps=fps).with_duration(clip.duration)
    except Exception:
        return clip

def _make_silence(duration_s: float, fps: int = 44100, channels: int = 2) -> AudioArrayClip:
    """Create a silent AudioArrayClip of given duration, fps, and channels."""
    if duration_s <= 0:
        duration_s = 0.0001
    num_samples = int(duration_s * fps)
    arr = np.zeros((num_samples, max(1, channels)), dtype=np.float32)
    return AudioArrayClip(arr, fps=fps).with_duration(duration_s)


# --- Added (V3 editor): transition + subtitle helpers -----------------------
# Candidate font paths for subtitle rendering. moviepy 2.x renders text via
# Pillow (no ImageMagick), but still needs a resolvable TrueType font file.
_SUBTITLE_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/Library/Fonts/Arial.ttf",
    "C:\\Windows\\Fonts\\arialbd.ttf",
    "C:\\Windows\\Fonts\\arial.ttf",
)


def _resolve_subtitle_font(preferred: str = None) -> Union[str, None]:
    """Return a usable TrueType font path for subtitles, or ``None`` if none found.

    Prefers a **CJK-capable** face (so Chinese narration renders real glyphs
    instead of "tofu" boxes) by reusing the exact same font resolution the
    infocard renderer uses (``modules.tools.infocard.resolve_cjk_font`` — it
    verifies actual CJK glyph coverage and locates the bundled Noto Sans SC at
    ``~/.fonts``). Falls back to an explicit ``preferred`` path, then a list of
    common Latin system fonts. Returning ``None`` lets the caller skip captions
    gracefully rather than crash when no font is available.
    """
    # 1) CJK-capable font (Noto Sans SC etc.) so Chinese subtitles render.
    #    Best-effort: any import/resolve failure just falls through to Latin.
    try:
        from modules.tools.infocard import resolve_cjk_font

        cjk = resolve_cjk_font(preferred)
        if cjk and os.path.exists(cjk):
            return cjk
    except Exception:
        pass

    candidates = ([preferred] if preferred else []) + list(_SUBTITLE_FONT_CANDIDATES)
    for path in candidates:
        try:
            if path and os.path.exists(path):
                return path
        except Exception:
            continue
    # Last resort: probe fontconfig for any TrueType face.
    try:
        import subprocess

        out = subprocess.run(
            ["fc-match", "-f", "%{file}", "sans"],
            capture_output=True, text=True, timeout=5,
        )
        cand = (out.stdout or "").strip()
        if cand and os.path.exists(cand):
            return cand
    except Exception:
        pass
    return None


# --- Subtitle sizing / positioning defaults (env + param overridable) -------
# Historically captions used font_size = height * 0.055 with a bottom margin of
# height * 0.08. That was both too large (long CJK narration lines overflowed
# the frame and got clipped at the bottom edge) and sat too high. We now render
# captions at ~0.5x that size and drop them closer to the bottom so the FULL
# text wraps and fits. All three knobs are env/param overridable for tuning
# without code edits.
DEFAULT_SUBTITLE_SCALE = 0.5          # multiplier applied to the auto-derived base size
DEFAULT_SUBTITLE_BOTTOM_MARGIN = 0.03  # bottom margin as a fraction of frame height
DEFAULT_SUBTITLE_MODE = "static"      # 'static' | 'scroll'
_SUBTITLE_BASE_HEIGHT_FRACTION = 0.055  # base auto font size before scaling


def _resolve_subtitle_scale(preferred=None) -> float:
    """Resolve the subtitle font scale multiplier (env > param > default)."""
    env = os.environ.get("ARTALOR_SUBTITLE_SCALE")
    if env is not None and str(env).strip() != "":
        try:
            return max(0.1, min(4.0, float(env)))
        except Exception:
            print(f"⚠️ [VideoMux] Invalid ARTALOR_SUBTITLE_SCALE={env!r}, ignoring")
    if preferred is not None:
        try:
            return max(0.1, min(4.0, float(preferred)))
        except Exception:
            print(f"⚠️ [VideoMux] Invalid subtitle_scale={preferred!r}, ignoring")
    return DEFAULT_SUBTITLE_SCALE


def _resolve_subtitle_bottom_margin(preferred=None) -> float:
    """Resolve the caption bottom margin as a fraction of frame height."""
    env = os.environ.get("ARTALOR_SUBTITLE_BOTTOM_MARGIN")
    if env is not None and str(env).strip() != "":
        try:
            return max(0.0, min(0.45, float(env)))
        except Exception:
            print(f"⚠️ [VideoMux] Invalid ARTALOR_SUBTITLE_BOTTOM_MARGIN={env!r}, ignoring")
    if preferred is not None:
        try:
            return max(0.0, min(0.45, float(preferred)))
        except Exception:
            print(f"⚠️ [VideoMux] Invalid subtitle_bottom_margin={preferred!r}, ignoring")
    return DEFAULT_SUBTITLE_BOTTOM_MARGIN


def _resolve_subtitle_mode(preferred=None) -> str:
    """Resolve caption mode ('static' | 'scroll'); env > param > default."""
    val = os.environ.get("ARTALOR_SUBTITLE_MODE")
    if not val or str(val).strip() == "":
        val = preferred
    val = str(val).strip().lower() if val else DEFAULT_SUBTITLE_MODE
    return val if val in ("static", "scroll") else DEFAULT_SUBTITLE_MODE


# Sensible, short default for inter-clip cross-dissolves (seconds). Kept small so
# transitions feel snappy rather than lingering; overridable via config
# (``transition_duration``) or the ``ARTALOR_TRANSITION_DURATION`` env var.
DEFAULT_TRANSITION_DURATION = 0.4


def resolve_transition_duration(preferred=None, fallback=DEFAULT_TRANSITION_DURATION) -> float:
    """Resolve the effective inter-clip crossfade length (seconds).

    Single source of truth so the mux crossfade and any workflow-side per-segment
    duration compensation (e.g. narrative's ``dur += fade``) always agree — a
    mismatch would clip the last segment's narration tail. Precedence:

    1. ``ARTALOR_TRANSITION_DURATION`` env override (operator knob),
    2. the ``preferred`` value (e.g. config ``transition_duration``),
    3. ``fallback`` (the sensible short default).

    The result is clamped to a non-negative float; 0 disables transitions.
    """
    env_td = os.environ.get('ARTALOR_TRANSITION_DURATION')
    if env_td is not None and str(env_td).strip() != '':
        try:
            return max(0.0, float(env_td))
        except Exception:
            print(f"⚠️ [VideoMux] Invalid ARTALOR_TRANSITION_DURATION={env_td!r}, ignoring")
    val = preferred if preferred is not None else fallback
    try:
        val = float(val)
    except Exception:
        val = float(fallback)
    return max(0.0, val)


def _apply_crossfade_transitions(video_segments: list, fade_duration: float):
    """Concatenate ``video_segments`` with a crossfade transition between clips.

    Uses moviepy 2.x ``CrossFadeIn`` effect + ``concatenate_videoclips(method="compose",
    padding=-fade)`` so consecutive clips overlap and dissolve into each other.
    On any failure this returns ``None`` so the caller can fall back to plain
    chained concatenation (fail-safe).

    Args:
        video_segments: ordered list of ``VideoFileClip`` (already muxed audio).
        fade_duration: crossfade length in seconds (clamped to a safe range).

    Returns:
        The composed clip, or ``None`` if the transition could not be built.
    """
    if not video_segments or len(video_segments) < 2 or fade_duration <= 0:
        return None
    try:
        import moviepy.video.fx as vfx

        # Clamp fade so it can never exceed the shortest clip (avoids negative
        # durations / empty overlaps that would corrupt the timeline).
        min_dur = min(float(getattr(c, "duration", 0) or 0) for c in video_segments)
        safe_fade = float(max(0.05, min(fade_duration, max(0.05, min_dur * 0.5))))

        processed = []
        for idx, clip in enumerate(video_segments):
            if idx > 0:
                # Fade the incoming clip in; overlap is created by negative padding.
                processed.append(clip.with_effects([vfx.CrossFadeIn(safe_fade)]))
            else:
                processed.append(clip)

        composed = concatenate_videoclips(
            processed, method="compose", padding=-safe_fade,
        )
        print(f"🎞️ [VideoMux] Applied {safe_fade:.2f}s crossfade between {len(video_segments)} clips")
        return composed
    except Exception as e:
        print(f"⚠️ [VideoMux] Crossfade transition failed, falling back to plain concat: {e}")
        return None


# --- Added (E1 editor): Ken Burns, transition styles, intro/outro cards -------

# Supported inter-clip transition styles (professional-ad grade). ``dissolve`` is
# the V3 crossfade; ``cut`` disables transitions; the rest are moviepy 2.x fx.
_TRANSITION_STYLES = ("dissolve", "slide", "zoom", "fadeblack", "cut")


def map_transition_style(transition_text: str, default: str = "dissolve") -> str:
    """Map a free-text storyboard ``transition`` string to a known style key.

    Storyboard frames carry human-readable transitions like ``"Fade into the next
    scene"`` / ``"Cut to detail shot"`` / ``"Dissolve to ending scene"`` /
    ``"Fade out to black"``. This maps those (case-insensitive substring match)
    onto one of :data:`_TRANSITION_STYLES`, falling back to ``default``.

    Args:
        transition_text: the per-frame ``transition`` description (may be None).
        default: style to use when nothing matches (kept ``dissolve`` for parity).

    Returns:
        One of ``dissolve`` / ``slide`` / ``zoom`` / ``fadeblack`` / ``cut``.
    """
    if not transition_text or not str(transition_text).strip():
        return default
    t = str(transition_text).strip().lower()
    # Exact style name wins (allows a global override to pass a raw style key).
    if t in _TRANSITION_STYLES:
        return t
    # Ordered heuristics: most specific phrases first.
    if "black" in t:
        return "fadeblack"
    if "dissolve" in t:
        return "dissolve"
    if "fade" in t:
        # "fade into"/"fade in" -> soft dissolve; "fade to/out black" handled above.
        return "dissolve"
    if "slide" in t or "wipe" in t or "push" in t or "swipe" in t:
        return "slide"
    if "zoom" in t or "punch" in t:
        return "zoom"
    if "cut" in t or "hard" in t or "jump" in t:
        return "cut"
    return default


def _blurred_cover_background(image_path: str, TW: int, TH: int, *, blur_radius: int = 40,
                              zoom_fill: float = 1.08):
    """Build a blurred, cover-fit fill of ``image_path`` sized to ``(TW, TH)``.

    Returns a ``numpy.ndarray`` (H, W, 3) RGB frame suitable for
    ``moviepy.ImageClip(...)`` — a heavily-blurred, slightly over-scaled copy of
    the source image cropped to exactly fill the 16:9 canvas. This is the classic
    "blurred background" used behind a fully-visible (contain-fit) foreground so
    the frame is filled with pleasant colour instead of black bars.

    Raises on failure so the caller can decide on a fallback (black background).
    """
    from PIL import Image, ImageFilter
    import numpy as _np

    img = Image.open(image_path).convert("RGB")
    iw, ih = img.size
    # Cover-fit scale (fill the canvas), plus a little extra so blur edges don't
    # reveal transparent/void borders after the Gaussian bleed.
    scale = max(TW / iw, TH / ih) * max(1.0, float(zoom_fill))
    bw, bh = max(1, int(iw * scale)), max(1, int(ih * scale))
    resized = img.resize((bw, bh), Image.LANCZOS)
    # Center-crop to exact canvas dims.
    left = max(0, (bw - TW) // 2)
    top = max(0, (bh - TH) // 2)
    cropped = resized.crop((left, top, left + TW, top + TH))
    if cropped.size != (TW, TH):
        cropped = cropped.resize((TW, TH), Image.LANCZOS)
    blurred = cropped.filter(ImageFilter.GaussianBlur(radius=max(1, int(blur_radius))))
    return _np.asarray(blurred)


def ken_burns_clip(
    image_path: str,
    duration: float,
    *,
    target_size: tuple = None,
    zoom: float = 0.12,
    direction: str = "auto",
    seed: int = 0,
    fps: int = 24,
):
    """Synthesize a slow pan/zoom ("Ken Burns") video clip from a still image.

    Default fit is **contain** (``ARTALOR_KENBURNS_FIT=contain``): the ENTIRE
    source image is always visible — scaled aspect-preserving with ``min()`` so it
    fits inside the ``target_size`` canvas, then composited over a BLURRED,
    cover-fit copy of the *same* image (the classic "blurred background" look) so
    the 16:9 frame is completely filled with no ugly black bars. The sharp
    foreground stays fully in-frame for the whole clip; cinematic motion comes from
    a gentle Ken Burns zoom/pan on the *blurred background*, plus an optional tiny
    (<=2%) breathing zoom on the foreground that can never crop it. This makes
    mixed aspect ratios (e.g. 1024x1024 gpt-image-2 squares mixed with 1280x720
    cards) all render fully and fill the frame.

    Set ``ARTALOR_KENBURNS_FIT=cover`` to restore the previous behaviour: cover-fit
    the image (scale with ``max()`` + headroom) and animate a zoom/pan that crops
    the overflow.

    Built with moviepy 2.x: ``ImageClip.resized(...)``, ``with_effects([Resize(
    size_fn)])`` for time-varying zoom, ``with_position(pos_fn)`` for the pan, all
    composited onto a fixed-size ``CompositeVideoClip(size=(TW, TH))``.

    This is primarily a **fallback**: when a segment's rendered ``video_v1.mp4`` is
    missing/failed but its first/last frame image exists, the node can synthesize
    a Ken Burns clip so the timeline keeps motion instead of freezing.

    Args:
        image_path: path to a still image (png/jpg).
        duration: clip length in seconds (clamped to a small positive minimum).
        target_size: ``(w, h)`` output canvas; defaults to the image's own size.
        zoom: fractional zoom applied across the clip (e.g. 0.12 = 12%).
        direction: ``"in"``/``"out"`` zoom, or ``"auto"`` to vary per ``seed``.
        seed: index used to vary auto direction / pan so consecutive clips differ.
        fps: frame rate for the synthesized clip.

    Returns:
        A moviepy clip (``CompositeVideoClip``) with ``duration`` and audio=None,
        or ``None`` if the image cannot be turned into a clip.

    Fail-safe: on any error building the animated version, falls back to a plain
    static :class:`ImageClip` (still valid, just no motion); returns ``None`` only
    if even the static clip cannot be created.
    """
    try:
        dur = float(duration)
    except Exception:
        dur = 3.0
    if dur <= 0.05:
        dur = 3.0
    if not image_path or not os.path.exists(image_path):
        print(f"⚠️ [KenBurns] Image not found: {image_path}")
        return None

    from moviepy import ImageClip, CompositeVideoClip
    from moviepy.video.fx import Resize

    # Load once to learn native size; decide target canvas.
    try:
        probe = ImageClip(image_path)
        iw, ih = int(probe.size[0]), int(probe.size[1])
        try:
            probe.close()
        except Exception:
            pass
    except Exception as e:
        print(f"⚠️ [KenBurns] Could not open image {image_path}: {e}")
        return None

    if target_size and len(target_size) == 2:
        TW, TH = int(target_size[0]), int(target_size[1])
    else:
        TW, TH = iw, ih
    TW = max(2, TW - (TW % 2))  # even dims keep libx264/yuv420p happy
    TH = max(2, TH - (TH % 2))

    try:
        zoom = float(zoom)
    except Exception:
        zoom = 0.12
    zoom = max(0.02, min(zoom, 0.4))

    # Resolve direction (auto varies deterministically by seed).
    if direction not in ("in", "out"):
        direction = "in" if (int(seed) % 2 == 0) else "out"

    # Fit mode: "contain" (default) keeps the FULL image visible over a blurred
    # background; "cover" restores the legacy crop-to-fill behaviour.
    fit_mode = (os.environ.get("ARTALOR_KENBURNS_FIT", "contain") or "contain").strip().lower()
    if fit_mode not in ("contain", "cover"):
        fit_mode = "contain"

    def _build_cover():
        # Legacy cover-fit with headroom so the pan never exposes canvas edges.
        headroom = 1.0 + zoom + 0.05
        scale = max(TW / iw, TH / ih) * headroom
        bw, bh = int(iw * scale), int(ih * scale)
        base = ImageClip(image_path).resized((bw, bh)).with_duration(dur)

        if direction == "in":
            z0, z1 = 1.0, 1.0 + zoom
        else:
            z0, z1 = 1.0 + zoom, 1.0

        def size_fn(t: float):
            p = min(1.0, max(0.0, t / dur))
            f = z0 + (z1 - z0) * p
            return (max(2, int(bw * f)), max(2, int(bh * f)))

        pan_bias = 0.15 if (int(seed) % 2 == 0) else -0.15

        def pos_fn(t: float):
            p = min(1.0, max(0.0, t / dur))
            f = z0 + (z1 - z0) * p
            cw, ch = bw * f, bh * f
            x = -(cw - TW) * (0.5 + pan_bias * (p - 0.5))
            y = -(ch - TH) * 0.5
            return (x, y)

        moving = base.with_effects([Resize(size_fn)]).with_position(pos_fn)
        return CompositeVideoClip([moving], size=(TW, TH)).with_duration(dur).with_fps(fps)

    def _build_contain():
        # --- Blurred, cover-fit background (same image), gently animated -------
        bg_frame = _blurred_cover_background(image_path, TW, TH)
        import numpy as _np
        bgh, bgw = int(bg_frame.shape[0]), int(bg_frame.shape[1])
        # Over-scale the background so its Ken Burns zoom/pan never exposes edges.
        bg_zoom = min(zoom, 0.10)
        bg_head = 1.0 + bg_zoom + 0.02
        bbw, bbh = max(2, int(bgw * bg_head)), max(2, int(bgh * bg_head))
        bg_base = ImageClip(bg_frame).resized((bbw, bbh)).with_duration(dur)

        if direction == "in":
            bz0, bz1 = 1.0, 1.0 + bg_zoom
        else:
            bz0, bz1 = 1.0 + bg_zoom, 1.0

        def bg_size_fn(t: float):
            p = min(1.0, max(0.0, t / dur))
            f = bz0 + (bz1 - bz0) * p
            return (max(2, int(bbw * f)), max(2, int(bbh * f)))

        pan_bias = 0.15 if (int(seed) % 2 == 0) else -0.15

        def bg_pos_fn(t: float):
            p = min(1.0, max(0.0, t / dur))
            f = bz0 + (bz1 - bz0) * p
            cw, ch = bbw * f, bbh * f
            x = -(cw - TW) * (0.5 + pan_bias * (p - 0.5))
            y = -(ch - TH) * 0.5
            return (x, y)

        bg = bg_base.with_effects([Resize(bg_size_fn)]).with_position(bg_pos_fn)

        # --- Sharp, FULLY-VISIBLE contain-fit foreground ----------------------
        fit_scale = min(TW / iw, TH / ih)
        fw, fh = max(2, int(iw * fit_scale)), max(2, int(ih * fit_scale))
        fg_base = ImageClip(image_path).resized((fw, fh)).with_duration(dur)

        # Optional tiny "breathing" zoom that can NEVER crop the foreground:
        # it scales the whole image up and keeps it centered. To guarantee the
        # foreground stays fully in-frame we (a) only breathe when there is spare
        # room on BOTH axes, and (b) cap the zoom by the smallest available margin
        # so even the fully-zoomed frame fits inside the canvas.
        margin_x = (TW - fw) / float(fw) if fw > 0 else 0.0
        margin_y = (TH - fh) / float(fh) if fh > 0 else 0.0
        safe_margin = max(0.0, min(margin_x, margin_y))
        fg_zoom = min(0.02, safe_margin) if safe_margin > 0.0 else 0.0

        if fg_zoom > 0.0:
            if direction == "in":
                fz0, fz1 = 1.0, 1.0 + fg_zoom
            else:
                fz0, fz1 = 1.0 + fg_zoom, 1.0

            def fg_size_fn(t: float):
                p = min(1.0, max(0.0, t / dur))
                f = fz0 + (fz1 - fz0) * p
                return (max(2, int(fw * f)), max(2, int(fh * f)))

            def fg_pos_fn(t: float):
                p = min(1.0, max(0.0, t / dur))
                f = fz0 + (fz1 - fz0) * p
                cw, ch = fw * f, fh * f
                return ((TW - cw) / 2.0, (TH - ch) / 2.0)

            fg = fg_base.with_effects([Resize(fg_size_fn)]).with_position(fg_pos_fn)
        else:
            fg = fg_base.with_position("center")

        return CompositeVideoClip([bg, fg], size=(TW, TH)).with_duration(dur).with_fps(fps)

    try:
        if fit_mode == "cover":
            clip = _build_cover()
            print(f"🎥 [KenBurns] Synthesized {dur:.2f}s cover pan/zoom ({direction}) "
                  f"from {os.path.basename(image_path)}")
            return clip
        # Default: contain-fit foreground over blurred background.
        try:
            clip = _build_contain()
            print(f"🎥 [KenBurns] Synthesized {dur:.2f}s contain+blurred-bg ({direction}) "
                  f"from {os.path.basename(image_path)}")
            return clip
        except Exception as e_contain:
            # Blurred bg needs PIL; if that (or anything) fails, drop to a static
            # contain-fit image over a solid background — still no cropping.
            print(f"⚠️ [KenBurns] Contain+blur build failed ({e_contain}); "
                  f"falling back to static contain-fit over solid bg")
            from moviepy import ColorClip
            fit_scale = min(TW / iw, TH / ih)
            fw, fh = max(2, int(iw * fit_scale)), max(2, int(ih * fit_scale))
            bg = ColorClip(size=(TW, TH), color=(16, 16, 16)).with_duration(dur)
            fg = ImageClip(image_path).resized((fw, fh)).with_duration(dur).with_position("center")
            return (CompositeVideoClip([bg, fg], size=(TW, TH))
                    .with_duration(dur).with_fps(fps))
    except Exception as e:
        print(f"⚠️ [KenBurns] Build failed ({e}); falling back to static image clip")
        try:
            still = ImageClip(image_path).resized((TW, TH)).with_duration(dur).with_fps(fps)
            return still
        except Exception as e2:
            print(f"⚠️ [KenBurns] Static fallback also failed: {e2}")
            return None


def _apply_transitions(video_segments: list, fade_duration: float, styles: list):
    """Concatenate ``video_segments`` applying a per-boundary transition ``style``.

    Extends the V3 crossfade into selectable, professional-ad transition styles:

    * ``dissolve``  – crossfade (the V3 behaviour), overlapping clips.
    * ``slide``     – incoming clip slides in from a side (``SlideIn``), overlap.
    * ``zoom``      – incoming clip crossfades while zooming in (``CrossFadeIn`` + ``Resize``).
    * ``fadeblack`` – outgoing clip fades to black, incoming fades in (no overlap).
    * ``cut``       – hard cut (no effect, end-to-end).

    ``styles[i]`` is the transition applied at the boundary *entering* clip ``i``
    (``styles[0]`` is ignored – nothing precedes the first clip). All fades are
    clamped so they never exceed the shortest clip. On any failure this returns
    ``None`` so the caller falls back to plain chained concatenation (fail-safe).

    Args:
        video_segments: ordered list of clips (already muxed audio).
        fade_duration: base transition length (seconds); clamped per clip.
        styles: per-clip style keys aligned with ``video_segments``.

    Returns:
        A composed clip, or ``None`` if the transition timeline could not be built.
    """
    if not video_segments or len(video_segments) < 2 or fade_duration <= 0:
        return None
    try:
        from moviepy.video.fx import CrossFadeIn, SlideIn, FadeIn, FadeOut, Resize

        min_dur = min(float(getattr(c, "duration", 0) or 0) for c in video_segments)
        safe_fade = float(max(0.05, min(fade_duration, max(0.05, min_dur * 0.5))))

        # Normalize styles list to one entry per clip.
        norm = []
        for i in range(len(video_segments)):
            s = styles[i] if styles and i < len(styles) and styles[i] else "dissolve"
            s = s if s in _TRANSITION_STYLES else "dissolve"
            norm.append(s)

        # If every boundary is a plain crossfade, reuse the proven V3 path.
        if all(s == "dissolve" for s in norm[1:]):
            return _apply_crossfade_transitions(video_segments, fade_duration)

        # ``fadeblack`` uses no negative padding (dip to black between clips), so
        # it is incompatible with a single global ``padding`` on compose. We build
        # the timeline manually by placing each clip with an explicit start time,
        # subtracting overlap only for the overlapping styles.
        from moviepy import CompositeVideoClip

        placed = []
        cursor = 0.0
        for idx, clip in enumerate(video_segments):
            style = norm[idx]
            c = clip
            if idx == 0:
                c = c.with_start(0.0)
                placed.append(c)
                cursor = float(getattr(clip, "duration", 0) or 0)
                continue
            if style == "cut":
                c = c.with_start(cursor)
                cursor += float(getattr(clip, "duration", 0) or 0)
            elif style == "fadeblack":
                # Outgoing already placed; fade it out, fade this one in, no overlap.
                prev = placed[-1]
                placed[-1] = prev.with_effects([FadeOut(safe_fade)])
                c = c.with_effects([FadeIn(safe_fade)]).with_start(cursor)
                cursor += float(getattr(clip, "duration", 0) or 0)
            elif style == "slide":
                c = c.with_effects([SlideIn(safe_fade, "left")]).with_start(cursor - safe_fade)
                cursor = (cursor - safe_fade) + float(getattr(clip, "duration", 0) or 0)
            elif style == "zoom":
                def _zoom_fn(t, f=safe_fade):
                    if t >= f:
                        return 1.0
                    return 1.08 - 0.08 * (t / f)
                c = c.with_effects([CrossFadeIn(safe_fade), Resize(_zoom_fn)]).with_start(cursor - safe_fade)
                cursor = (cursor - safe_fade) + float(getattr(clip, "duration", 0) or 0)
            else:  # dissolve
                c = c.with_effects([CrossFadeIn(safe_fade)]).with_start(cursor - safe_fade)
                cursor = (cursor - safe_fade) + float(getattr(clip, "duration", 0) or 0)
            placed.append(c)

        size = video_segments[0].size
        composed = CompositeVideoClip(placed, size=size).with_duration(cursor)
        print(f"🎞️ [VideoMux] Applied styled transitions {norm[1:]} ({safe_fade:.2f}s) across {len(video_segments)} clips")
        return composed
    except Exception as e:
        print(f"⚠️ [VideoMux] Styled transitions failed, falling back to plain concat: {e}")
        return None


def build_card_clip(
    spec: dict,
    video_size: tuple,
    *,
    duration: float = 2.0,
    font: str = None,
    fade: float = 0.4,
    fps: int = 24,
):
    """Build a short intro/outro title/CTA card clip on a dark, on-brand canvas.

    Renders a clean, centered composition: an optional (larger) title/hook line,
    a subtitle/CTA line, and an optional hero/logo image, over a solid dark
    background, with a fade in/out. Reuses :func:`_resolve_subtitle_font` for
    typography so it matches burned-in captions.

    Args:
        spec: dict with any of ``title`` (str), ``subtitle`` (str),
            ``logo_path`` (str image path), ``bg_color`` ((r,g,b) tuple),
            ``accent_color`` ((r,g,b) for the subtitle/CTA text).
        video_size: ``(w, h)`` of the main video (card matches it).
        duration: card length in seconds.
        font: optional explicit TrueType font path.
        fade: fade in/out length (seconds).
        fps: card frame rate.

    Returns:
        A composited card clip (audio=None), or ``None`` if it cannot be rendered
        (caller must treat ``None`` as "skip this card" — never fatal).
    """
    if not isinstance(spec, dict):
        return None
    title = str(spec.get("title") or "").strip()
    subtitle = str(spec.get("subtitle") or "").strip()
    logo_path = spec.get("logo_path")
    if not title and not subtitle and not (logo_path and os.path.exists(str(logo_path))):
        return None  # nothing to show

    try:
        dur = float(duration)
    except Exception:
        dur = 2.0
    dur = max(0.6, min(dur, 6.0))

    try:
        TW, TH = int(video_size[0]), int(video_size[1])
    except Exception:
        return None
    TW = max(2, TW - (TW % 2))
    TH = max(2, TH - (TH % 2))

    bg_color = spec.get("bg_color") or (12, 18, 28)
    accent_color = spec.get("accent_color") or (180, 210, 255)

    try:
        from moviepy import ColorClip, CompositeVideoClip
        from moviepy.video.fx import FadeIn, FadeOut
    except Exception as e:
        print(f"⚠️ [Card] moviepy classes unavailable; skipping card: {e}")
        return None

    font_path = _resolve_subtitle_font(font)

    layers = []
    try:
        bg = ColorClip(size=(TW, TH), color=tuple(int(c) for c in bg_color)).with_duration(dur)
        layers.append(bg)
    except Exception as e:
        print(f"⚠️ [Card] Could not build background; skipping card: {e}")
        return None

    # Optional hero/logo image (bottom third), aspect-preserved.
    if logo_path and os.path.exists(str(logo_path)):
        try:
            from moviepy import ImageClip

            hero_h = int(TH * 0.24)
            hero = (
                ImageClip(str(logo_path))
                .resized(height=hero_h)
                .with_duration(dur)
                .with_position(("center", int(TH * 0.66)))
            )
            layers.append(hero)
        except Exception as e:
            print(f"⚠️ [Card] Logo/hero render failed (continuing without it): {e}")

    # Text layers (need a font; without one we still return the bg+logo card).
    if font_path and (title or subtitle):
        try:
            from moviepy import TextClip

            box_w = int(TW * 0.86)
            if title:
                tsize = max(24, int(TH * 0.13))
                tclip = TextClip(
                    text=title, font=font_path, font_size=tsize,
                    color="white", stroke_color="black", stroke_width=max(1, tsize // 24),
                    method="caption", text_align="center", size=(box_w, None),
                )
                tclip = tclip.with_duration(dur).with_position(("center", int(TH * 0.28)))
                layers.append(tclip)
            if subtitle:
                ssize = max(18, int(TH * 0.072))
                sclip = TextClip(
                    text=subtitle, font=font_path, font_size=ssize,
                    color=tuple(int(c) for c in accent_color),
                    stroke_color="black", stroke_width=max(1, ssize // 28),
                    method="caption", text_align="center", size=(box_w, None),
                )
                sclip = sclip.with_duration(dur).with_position(("center", int(TH * 0.50)))
                layers.append(sclip)
        except Exception as e:
            print(f"⚠️ [Card] Text render failed (continuing with visuals only): {e}")

    if len(layers) <= 1 and not (logo_path and os.path.exists(str(logo_path))):
        # Only a bare background and no meaningful content -> not worth a card.
        return None

    try:
        card = CompositeVideoClip(layers, size=(TW, TH)).with_duration(dur).with_fps(fps)
        if fade and fade > 0:
            f = float(min(fade, dur / 2.0))
            card = card.with_effects([FadeIn(f), FadeOut(f)])
        print(f"🪧 [Card] Built {dur:.2f}s card (title={bool(title)}, subtitle={bool(subtitle)}, logo={bool(logo_path)})")
        return card
    except Exception as e:
        print(f"⚠️ [Card] Card composite failed; skipping card: {e}")
        return None


def _is_cjk_char(ch: str) -> bool:
    """True for characters that may be broken between (CJK ideographs, kana,
    Hangul, and CJK punctuation). These have no spaces, so wrapping must be
    allowed *between any two* of them — treating a whole CJK run as one atomic
    "word" (as a naive space-split does for mixed CJK+Latin lines) makes long
    runs overflow ``max_width`` and get clipped at the frame edges.
    """
    o = ord(ch)
    return (
        0x1100 <= o <= 0x11FF          # Hangul Jamo
        or 0x2E80 <= o <= 0x2EFF       # CJK Radicals Supplement
        or 0x3000 <= o <= 0x303F       # CJK Symbols & Punctuation
        or 0x3040 <= o <= 0x30FF       # Hiragana + Katakana
        or 0x3400 <= o <= 0x4DBF       # CJK Ext A
        or 0x4E00 <= o <= 0x9FFF       # CJK Unified Ideographs
        or 0xAC00 <= o <= 0xD7AF       # Hangul Syllables
        or 0xF900 <= o <= 0xFAFF       # CJK Compatibility Ideographs
        or 0xFF00 <= o <= 0xFFEF       # Fullwidth forms
    )


def _tokenize_caption(raw_line: str) -> list:
    """Split ``raw_line`` into wrap "atoms": each CJK char (and its trailing
    space, if any) is its own atom, while consecutive Latin/other characters are
    grouped into whitespace-delimited words. This lets a mixed CJK+Latin line
    (e.g. narration with occasional English terms) break *between CJK chars* even
    though the line also contains spaces — the previous naive space-split turned
    a long spaceless CJK run into a single unbreakable token that overflowed the
    box and was clipped left/right.
    """
    atoms = []
    buf = ""  # accumulates a run of non-CJK, non-space characters (a Latin word)
    for ch in raw_line:
        if ch == " ":
            if buf:
                atoms.append(buf)
                buf = ""
            # a standalone space just separates words; represented implicitly
            # by re-joining with a single space when packing Latin runs.
            atoms.append(" ")
        elif _is_cjk_char(ch):
            if buf:
                atoms.append(buf)
                buf = ""
            atoms.append(ch)
        else:
            buf += ch
    if buf:
        atoms.append(buf)
    return atoms


def _wrap_caption_text(text: str, font, max_width: int, stroke_width: int = 0) -> str:
    """Word/character wrap ``text`` so each rendered line fits within ``max_width``.

    Uses the actual PIL font metrics so CJK (no spaces) and Latin (spaces) both
    wrap correctly — moviepy's own ``method='caption'`` wrapping can under-wrap
    long CJK runs, leaving text overflowing the frame width. We tokenize into
    CJK-aware atoms (see :func:`_tokenize_caption`) and greedily pack them up to
    ``max_width`` px; any single atom that still exceeds ``max_width`` (e.g. a
    very long unbreakable Latin token) is hard-broken character-by-character so
    no line can ever be wider than the box. ``stroke_width`` MUST match what the
    renderer draws with — otherwise the measured width under-counts the stroke's
    outline and a line can end up a few px wider than the box (clipped at the
    edges). Best-effort: on any error we return the original text unchanged
    (caller still renders something).
    """
    try:
        from PIL import ImageDraw, Image as _PILImage

        probe = ImageDraw.Draw(_PILImage.new("RGB", (8, 8)))
        sw = max(0, int(stroke_width or 0))

        def _w(s: str) -> int:
            try:
                bb = probe.textbbox((0, 0), s, font=font, stroke_width=sw)
                return bb[2] - bb[0]
            except Exception:
                return len(s) * (getattr(font, "size", 12))

        max_width = max(1, int(max_width))

        def _hard_break(token: str, prefix: str) -> list:
            """Char-by-char break an over-wide ``token`` (appending to any text
            already on the current line, ``prefix``). Returns the list of
            completed lines; the last element is the still-open remainder."""
            out = []
            cur = prefix
            for ch in token:
                candidate = cur + ch
                if cur and _w(candidate) > max_width:
                    out.append(cur)
                    cur = ch
                else:
                    cur = candidate
            out.append(cur)
            return out

        lines = []
        for raw_line in str(text).replace("\r", "").split("\n"):
            if raw_line.strip() == "":
                lines.append("")
                continue
            cur = ""
            for atom in _tokenize_caption(raw_line):
                if atom == " ":
                    # Collapse leading spaces; otherwise keep a single space when
                    # it still fits (trailing spaces are trimmed at line breaks).
                    if cur and _w(cur + " ") <= max_width:
                        cur = cur + " "
                    continue
                candidate = cur + atom
                if cur and _w(candidate) > max_width:
                    lines.append(cur.rstrip())
                    cur = ""
                    candidate = atom
                if _w(candidate) > max_width:
                    # A single atom wider than the box (long Latin run / huge
                    # glyph): hard-break it so nothing overflows the frame.
                    broken = _hard_break(atom, cur)
                    lines.extend(b.rstrip() for b in broken[:-1])
                    cur = broken[-1]
                else:
                    cur = candidate
            if cur.strip() != "":
                lines.append(cur.rstrip())
        return "\n".join(lines) if lines else str(text)
    except Exception:
        return str(text)


def _render_caption_image(
    text: str,
    font_path: str,
    font_size: int,
    box_width: int,
    *,
    max_height: int = None,
    stroke_width: int = None,
    bg_alpha: int = 140,
    pad: int = None,
):
    """Render a wrapped, centered caption to an RGBA numpy array (PIL-based).

    Produces a semi-transparent rounded-ish background box with white,
    black-stroked text. Wraps to fit ``box_width`` and, if ``max_height`` is
    given, drops trailing lines that would overflow (so the caption never runs
    off the top/bottom of the frame). Returns ``(numpy_rgba, (w, h))`` or
    ``None`` on any failure.
    """
    try:
        import numpy as _np
        from PIL import Image, ImageDraw, ImageFont

        font = ImageFont.truetype(font_path, int(font_size))
        if stroke_width is None:
            stroke_width = max(1, int(font_size) // 18)
        if pad is None:
            pad = max(6, int(font_size) * 0.35)
        pad = int(pad)

        inner_w = max(10, int(box_width) - 2 * pad)
        wrapped = _wrap_caption_text(text, font, inner_w, stroke_width=stroke_width)
        lines = wrapped.split("\n")

        probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
        ascent, descent = font.getmetrics()
        line_h = ascent + descent + max(2, int(font_size) * 0.18)
        line_h = int(line_h)

        # Clamp number of lines so the box fits above the bottom edge.
        if max_height:
            max_lines = max(1, int((int(max_height) - 2 * pad) // line_h))
            if len(lines) > max_lines:
                lines = lines[:max_lines]

        # Measure widest line for a snug box.
        widest = 0
        for ln in lines:
            try:
                bb = probe.textbbox((0, 0), ln, font=font, stroke_width=stroke_width)
                widest = max(widest, bb[2] - bb[0])
            except Exception:
                widest = max(widest, len(ln) * int(font_size))
        box_w = min(int(box_width), widest + 2 * pad)
        box_w = max(box_w, 2 * pad + 1)
        box_h = len(lines) * line_h + 2 * pad

        img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, box_w - 1, box_h - 1], fill=(0, 0, 0, int(bg_alpha)))

        y = pad
        for ln in lines:
            try:
                bb = probe.textbbox((0, 0), ln, font=font, stroke_width=stroke_width)
                lw = bb[2] - bb[0]
            except Exception:
                lw = len(ln) * int(font_size)
            x = max(0, (box_w - lw) // 2)
            draw.text(
                (x, y), ln, font=font, fill=(255, 255, 255, 255),
                stroke_width=stroke_width, stroke_fill=(0, 0, 0, 255),
            )
            y += line_h
        return _np.array(img), (box_w, box_h)
    except Exception as e:
        print(f"⚠️ [VideoMux] Caption image render failed: {e}")
        return None


def _build_subtitle_clips(
    subtitle_texts: list,
    segment_windows: list,
    video_size: tuple,
    font: str = None,
    font_size: int = None,
    *,
    scale: float = None,
    bottom_margin: float = None,
    mode: str = None,
) -> list:
    """Build timed caption overlays for each segment (static or scrolling).

    Captions are rendered as PIL images (wrapped to the frame width so the FULL
    narration line is visible — no truncation/overflow) with a readable stroke +
    semi-transparent background box, then placed as :class:`ImageClip` overlays.

    Two modes:

    * ``static`` (default): bottom-anchored, multi-line, positioned close to the
      bottom edge (``bottom_margin`` fraction of height). The number of lines is
      clamped so the box always fits above the bottom edge.
    * ``scroll``: a bottom "news ticker" — the caption image scrolls right→left
      across the segment's duration via ``with_position`` as a function of ``t``.

    Sizing: the base font size is ``height * 0.055`` (unless ``font_size`` is set
    explicitly), multiplied by ``scale`` (default 0.5 → ~half the old size).

    Any individual caption that fails to render is skipped; a missing font makes
    the whole feature a no-op. Captions never crash the render.
    """
    if not subtitle_texts or not segment_windows:
        return []
    font_path = _resolve_subtitle_font(font)
    if not font_path:
        print("⚠️ [VideoMux] No usable subtitle font found; skipping captions")
        return []

    try:
        from moviepy import ImageClip
    except Exception as e:
        print(f"⚠️ [VideoMux] ImageClip unavailable; skipping captions: {e}")
        return []

    width, height = int(video_size[0]), int(video_size[1])
    eff_scale = _resolve_subtitle_scale(scale)
    eff_margin_frac = _resolve_subtitle_bottom_margin(bottom_margin)
    eff_mode = _resolve_subtitle_mode(mode)

    if font_size:
        fsize = max(10, int(int(font_size) * eff_scale))
    else:
        fsize = max(12, int(height * _SUBTITLE_BASE_HEIGHT_FRACTION * eff_scale))

    box_width = int(width * 0.9)
    bottom_margin_px = int(height * eff_margin_frac)
    # Cap the caption band so multi-line text always fits above the bottom edge.
    max_band_h = max(fsize * 2, int(height * 0.45))
    stroke_width = max(1, fsize // 18)

    print(
        f"📝 [VideoMux] Subtitles: mode={eff_mode} scale={eff_scale} "
        f"font_size={fsize}px bottom_margin={bottom_margin_px}px (h={height})"
    )

    overlays = []
    for text, window in zip(subtitle_texts, segment_windows):
        if not text or not str(text).strip():
            continue
        try:
            start, end = float(window[0]), float(window[1])
        except Exception:
            continue
        dur = max(0.0, end - start)
        if dur <= 0.05:
            continue
        caption = str(text).strip()

        try:
            if eff_mode == "scroll":
                # Single-line image (very wide box so it never wraps) that
                # scrolls right->left across the frame during the segment.
                one_line = caption.replace("\n", "  ")
                rendered = _render_caption_image(
                    one_line, font_path, fsize,
                    box_width=max(width * 8, len(one_line) * fsize * 2),
                    stroke_width=stroke_width,
                )
                if not rendered:
                    continue
                arr, (bw, bh) = rendered
                y_pos = height - bh - bottom_margin_px
                clip = ImageClip(arr, transparent=True).with_start(start).with_duration(dur)

                travel = float(width + bw)
                speed = travel / max(0.1, dur)  # px/s so the text fully crosses

                def _pos(t, _bw=bw, _y=y_pos, _speed=speed):
                    return (int(width - _speed * t), _y)

                clip = clip.with_position(_pos)
                overlays.append(clip)
            else:
                rendered = _render_caption_image(
                    caption, font_path, fsize, box_width,
                    max_height=max_band_h, stroke_width=stroke_width,
                )
                if not rendered:
                    continue
                arr, (bw, bh) = rendered
                y_pos = max(0, height - bh - bottom_margin_px)
                clip = (
                    ImageClip(arr, transparent=True)
                    .with_start(start)
                    .with_duration(dur)
                    .with_position(("center", y_pos))
                )
                overlays.append(clip)
        except Exception as e:
            print(f"⚠️ [VideoMux] Skipping caption '{caption[:30]}...': {e}")
            continue

    if overlays:
        print(f"📝 [VideoMux] Built {len(overlays)} subtitle overlay(s) [{eff_mode}]")
    return overlays


def _clip_windows(video_segments: list, transition_fade: float) -> list:
    """Compute ``(start, end)`` timeline windows for each segment.

    When a crossfade is applied, each successive clip starts ``transition_fade``
    seconds earlier (overlap), matching ``concatenate_videoclips(padding=-fade)``.
    With no transition, clips are laid end-to-end. Used to time subtitles.
    """
    windows = []
    cursor = 0.0
    if not video_segments:
        return windows
    min_dur = min(float(getattr(c, "duration", 0) or 0) for c in video_segments)
    safe_fade = 0.0
    if transition_fade and transition_fade > 0 and len(video_segments) >= 2:
        safe_fade = float(max(0.05, min(transition_fade, max(0.05, min_dur * 0.5))))
    for idx, clip in enumerate(video_segments):
        dur = float(getattr(clip, "duration", 0) or 0)
        if idx > 0 and safe_fade > 0:
            cursor -= safe_fade
        windows.append((cursor, cursor + dur))
        cursor += dur
    return windows


def mux_video_with_audio_segments(
    video_paths: list,
    narration_paths: list = None,
    full_narration_path: str = None,
    bgm_path: str = None,
    output_path: str = None,
    *,
    video_volume: float = 0.35,
    video_volumes: list = None,  # Per-segment video volumes (overrides video_volume if provided)
    narration_volume: float = 0.60,
    bgm_volume: float = 0.90,
    normalize: bool = True,
    fade_duration: float = 0.5,
    transition_duration: float = None,
    subtitle_enable: bool = False,
    subtitle_texts: list = None,
    subtitle_font: str = None,
    subtitle_font_size: int = None,
    subtitle_scale: float = None,
    subtitle_bottom_margin: float = None,
    subtitle_mode: str = None,
    narration_target_rms: float = 0.12,
    video_target_rms: float = 0.10,
    bgm_target_rms: float = 0.08,
    output_fps: int = None,
    output_preset: str = "medium",
    output_bitrate: str = None,
    output_audio_bitrate: str = "192k",
    transition_styles: list = None,
    intro_card: dict = None,
    outro_card: dict = None,
    card_duration: float = 2.0,
) -> str:
    """
    Merge multiple video segments with either segmented narration or one full narration track, plus optional BGM.

    Audio Processing with Normalization:
    1. For each video segment:
       - Preserve original video audio (normalized, scaled by video_volume or video_volumes[i])
       - Add narration/TTS (normalized, scaled to narration_volume)
       - Mix both tracks together
    2. Concatenate all video segments (with an optional crossfade transition)
    3. Optionally add a full narration track to the concatenated video
    4. Add BGM to final video (normalized, scaled to bgm_volume)
    5. Optionally burn timed subtitle captions onto the video
    6. Write a broadly-compatible H.264 + AAC file (faststart for web playback)

    Args:
        video_volumes: Optional list of per-segment video volumes. If provided, overrides video_volume.
                      If not provided or shorter than video_paths, falls back to video_volume.
        fade_duration: BGM fade in/out length (seconds). Also used as the default
                      inter-clip crossfade length when ``transition_duration`` is None.
        transition_duration: crossfade length between clips (seconds). Falls back to
                      ``fade_duration`` when None; set 0 to disable transitions. Any
                      transition failure degrades to plain concatenation (fail-safe).
        subtitle_enable: when True, burn ``subtitle_texts`` as bottom captions timed
                      per segment. Missing fonts / TextClip errors skip captions.
        subtitle_texts: per-segment caption strings aligned with ``video_paths``.
        subtitle_font: optional explicit TrueType font path for captions.
        subtitle_font_size: optional caption font size (auto-derived from height if None).
        subtitle_scale: multiplier applied to the (auto or explicit) font size
                      (default 0.5 -> ~half the old size so full text fits). Env:
                      ``ARTALOR_SUBTITLE_SCALE``.
        subtitle_bottom_margin: caption bottom margin as a fraction of frame
                      height (default 0.03 -> sits low near the bottom). Env:
                      ``ARTALOR_SUBTITLE_BOTTOM_MARGIN``.
        subtitle_mode: ``'static'`` (default, bottom multi-line block) or
                      ``'scroll'`` (bottom right->left news-ticker marquee). Env:
                      ``ARTALOR_SUBTITLE_MODE``.
        narration_target_rms / video_target_rms / bgm_target_rms: RMS normalization
                      targets controlling relative loudness (narration loudest so it
                      stays audible above ambient video + BGM).
        output_fps / output_preset / output_bitrate / output_audio_bitrate: libx264/AAC
                      encoding knobs. faststart is enabled via ``ffmpeg_params`` for web.
        transition_styles: optional per-segment transition style keys aligned with
                      ``video_paths`` (``dissolve``/``slide``/``zoom``/``fadeblack``/
                      ``cut``). ``styles[i]`` is the transition entering clip ``i``.
                      When None, the plain crossfade (V3 behaviour) is used. Any
                      failure degrades to plain concatenation (fail-safe).
        intro_card / outro_card: optional dict specs (``title``/``subtitle``/
                      ``logo_path``/``bg_color``/``accent_color``) rendered as short
                      title/CTA cards prepended/appended to the timeline. A card that
                      fails to render is simply skipped (never breaks the video).
        card_duration: intro/outro card length in seconds (default 2.0).

    All audio tracks are normalized first (RMS-based) to ensure consistent loudness,
    then scaled to appropriate levels before mixing to prevent volume inconsistencies.
    Every enhancement (transition / subtitle / faststart) is fail-safe: on failure the
    function degrades to the simpler working path and still produces a valid video.
    """
    if not video_paths or not any(os.path.exists(vp) for vp in video_paths if vp):
        raise ValueError("No valid video paths provided")

    # Resolve effective crossfade length via the shared resolver so this matches
    # any workflow-side per-segment duration compensation exactly (precedence:
    # ARTALOR_TRANSITION_DURATION env > explicit transition_duration > fade_duration
    # > 0.4 default). A mismatch would clip the last segment's narration tail.
    _preferred = transition_duration if transition_duration is not None else fade_duration
    transition_duration = resolve_transition_duration(_preferred)
    
    # Load valid videos
    video_segments = []
    opened_audios = []  # defer closing until after write
    # Narration is NOT baked into per-clip audio. It is collected here and laid
    # onto a SEPARATE global narration track positioned at each segment's
    # (overlap-adjusted) window start AFTER concatenation. This guarantees each
    # segment's TTS plays in full and is never truncated/eaten by crossfade
    # overlap between clips (fixes "TTS cut off before it finishes").
    # Each entry: {'seg_index': int, 'path': str}
    pending_narrations = []
    for i, vp in enumerate(video_paths):
        if not vp or not os.path.exists(vp):
            print(f"⚠️ [VideoMux] Skipping invalid video path: {vp}")
            continue
            
        video = VideoFileClip(vp)
        
        # Collect audio tracks to mix
        audio_tracks = []
        
        # 1. Preserve and normalize original video audio (if exists)
        if video.audio is not None:
            # Determine volume for this segment
            if video_volumes and isinstance(video_volumes, list) and i < len(video_volumes):
                current_video_volume = float(video_volumes[i])
            else:
                current_video_volume = float(video_volume)
            
            print(f"🔊 [VideoMux] Preserving original video audio for segment {i+1} (volume: {current_video_volume:.2f})")
            try:
                if normalize:
                    original_audio_norm = _normalize_audio_clip(video.audio, target_rms=video_target_rms)
                else:
                    original_audio_norm = video.audio
                original_audio_scaled = _scale_audio_clip(original_audio_norm, current_video_volume)
                # Ensure video audio starts at time 0 for proper mixing
                original_audio_scaled = original_audio_scaled.with_start(0)
                audio_tracks.append(original_audio_scaled)
                opened_audios.extend([original_audio_norm, original_audio_scaled])
            except Exception as e:
                print(f"⚠️ [VideoMux] Failed to process original audio: {str(e)}")
        
        # 2. Narration: DEFERRED to a separate global track (see pending_narrations).
        #    We intentionally do NOT bake narration into this clip's audio and do
        #    NOT truncate it to the clip duration here. It is placed later at the
        #    segment's timeline-window start so its full length always plays,
        #    unaffected by inter-clip crossfade overlap (fixes "TTS cut off").
        if narration_paths and i < len(narration_paths) and narration_paths[i] and not (isinstance(narration_paths[i], str) and str(narration_paths[i]).startswith('dummy://')):
            np_raw = narration_paths[i]
            narration_path = os.path.abspath(np_raw)
            if narration_path and os.path.exists(narration_path):
                # seg_index = position of THIS clip within video_segments (invalid
                # clips are skipped, so it equals len(video_segments) at append time).
                pending_narrations.append({'seg_index': len(video_segments), 'path': narration_path})
                print(f"\U0001F3A4 [VideoMux] Queued narration for segment {i+1} on global track: {os.path.basename(narration_path)}")
            else:
                print(f"\u26A0\uFE0F [VideoMux] Narration file not found at: {narration_path}")

        # 3. Mix audio tracks for this segment (video ambient only; narration is
        #    added later on the global track so transitions cannot cut it).
        if audio_tracks:
            print(f"🎚️ [VideoMux] Mixing {len(audio_tracks)} audio track(s) for segment {i+1}")
            mixed_audio = CompositeAudioClip(audio_tracks)
            video = video.with_audio(mixed_audio)
            opened_audios.append(mixed_audio)
        
        video_segments.append(video)
    
    if not video_segments:
        raise ValueError("No valid video segments created")
    
    print(f"🎬 [VideoMux] Concatenating {len(video_segments)} video segments")

    # Compute per-segment timeline windows BEFORE concatenation (accounts for
    # crossfade overlap). Used later to time burned-in subtitle captions.
    segment_windows = _clip_windows(video_segments, transition_duration)

    # Concatenate all video segments. Prefer a smooth transition; if anything
    # about the transition fails, fall back to plain concatenation so a valid
    # video is always produced (fail-safe). When ``transition_styles`` provides
    # per-segment styles (slide/zoom/fadeblack/cut), use the styled dispatcher;
    # otherwise keep the V3 crossfade path exactly.
    if len(video_segments) == 1:
        final_video = video_segments[0]
        segment_windows = _clip_windows(video_segments, 0.0)
    else:
        final_video = None
        if transition_duration and transition_duration > 0:
            try:
                use_styled = bool(transition_styles) and any(
                    s and s != "dissolve" for s in transition_styles[1:]
                )
                if use_styled:
                    final_video = _apply_transitions(
                        video_segments, transition_duration, list(transition_styles)
                    )
                if final_video is None:
                    # No/failed styled transitions -> proven crossfade path.
                    final_video = _apply_crossfade_transitions(video_segments, transition_duration)
            except Exception as e:
                # Belt-and-braces: even an unexpected error must not break the render.
                print(f"⚠️ [VideoMux] Transition step raised, falling back to plain concat: {e}")
                final_video = None
        if final_video is None:
            # No transition requested, or transition failed -> plain concat.
            segment_windows = _clip_windows(video_segments, 0.0)
            final_video = concatenate_videoclips(video_segments)

    # --- Global narration track (fixes TTS being cut by transition overlap) ---
    # Each segment's narration was deferred; place it at its overlap-adjusted
    # window start so the full TTS always plays. Narration is anchored via
    # ``with_start`` on a CompositeAudioClip over the whole final video, so
    # inter-clip crossfade overlap can no longer eat a segment's narration tail.
    if pending_narrations:
        try:
            total_dur = float(getattr(final_video, "duration", 0) or 0)
            narration_layers = []
            for item in pending_narrations:
                seg_idx = item['seg_index']
                npath = item['path']
                # Window start for this segment (falls back to end-to-end if unknown).
                if 0 <= seg_idx < len(segment_windows):
                    seg_start = float(segment_windows[seg_idx][0])
                else:
                    seg_start = 0.0
                try:
                    nar = AudioFileClip(npath)
                    if nar.reader is None:
                        print(f"\u26A0\uFE0F [VideoMux] Narration file corrupted, skipping: {npath}")
                        continue
                    # Do NOT truncate to clip length. Only clamp the tail if it would
                    # run past the end of the whole video (avoids exceeding timeline).
                    if total_dur > 0 and (seg_start + nar.duration) > total_dur:
                        max_len = max(0.05, total_dur - seg_start)
                        if nar.duration > max_len:
                            nar = nar.subclipped(0, max_len)
                    nar_norm = _normalize_audio_clip(nar, target_rms=narration_target_rms) if normalize else nar
                    nar_scaled = _scale_audio_clip(nar_norm, float(narration_volume)).with_start(seg_start)
                    narration_layers.append(nar_scaled)
                    opened_audios.extend([nar, nar_norm, nar_scaled])
                    print(f"\U0001F3A4 [VideoMux] Placed narration at {seg_start:.2f}s (len {nar.duration:.2f}s): {os.path.basename(npath)}")
                except Exception as e:
                    print(f"\u26A0\uFE0F [VideoMux] Failed to place narration {npath}: {e}")
            if narration_layers:
                if final_video.audio is not None:
                    mixed = CompositeAudioClip([final_video.audio] + narration_layers)
                else:
                    mixed = CompositeAudioClip(narration_layers)
                final_video = final_video.with_audio(mixed)
                opened_audios.append(mixed)
                print(f"\U0001F39A\uFE0F [VideoMux] Mixed {len(narration_layers)} narration segment(s) on global track")
        except Exception as e:
            # Fail-safe: if the global narration track can't be built, the video
            # still renders (just without per-segment narration).
            print(f"\u26A0\uFE0F [VideoMux] Global narration track failed, continuing without it: {e}")

    # Add one full narration track after concatenation, if provided.
    if full_narration_path and not (isinstance(full_narration_path, str) and full_narration_path.startswith('dummy://')):
        print(f"🎤 [VideoMux] Adding full narration track to final video")
        try:
            resolved_narration = os.path.abspath(full_narration_path)
            if not os.path.exists(resolved_narration):
                print(f"⚠️ [VideoMux] Full narration file not found at: {resolved_narration}")
                full_narration = None
            else:
                full_narration = AudioFileClip(resolved_narration)
        except Exception as e:
            print(f"⚠️ [VideoMux] Failed to load full narration {full_narration_path}: {str(e)}")
            full_narration = None
    else:
        full_narration = None

    if full_narration:
        try:
            if full_narration.duration > final_video.duration:
                full_narration = full_narration.subclipped(0, final_video.duration)
            elif full_narration.duration < final_video.duration:
                try:
                    fps = getattr(full_narration, 'fps', 44100)
                    narration_arr = full_narration.to_soundarray(fps=fps)
                    channels = narration_arr.shape[1] if narration_arr.ndim == 2 else 1
                except Exception:
                    fps, channels = 44100, 2
                    narration_arr = full_narration.to_soundarray(fps=fps)
                remaining = max(0.0, float(final_video.duration) - float(full_narration.duration))
                silence_samples = int(remaining * fps)
                silence_arr = np.zeros((silence_samples, channels), dtype=np.float32)
                padded_arr = np.concatenate([narration_arr, silence_arr], axis=0)
                full_narration = AudioArrayClip(padded_arr, fps=fps).with_duration(final_video.duration)

            narration_norm = _normalize_audio_clip(full_narration, target_rms=narration_target_rms) if normalize else full_narration
            narration_scaled = _scale_audio_clip(narration_norm, float(narration_volume)).with_start(0)

            if final_video.audio:
                mixed_audio = CompositeAudioClip([final_video.audio, narration_scaled])
                final_video = final_video.with_audio(mixed_audio)
                opened_audios.append(mixed_audio)
            else:
                final_video = final_video.with_audio(narration_scaled)

            opened_audios.extend([full_narration, narration_norm, narration_scaled])
        except Exception as e:
            print(f"⚠️ [VideoMux] Failed to mix full narration track: {str(e)}")
    
    # Add BGM to the final concatenated video (defer close until after write)
    if bgm_path and not (isinstance(bgm_path, str) and bgm_path.startswith('dummy://')):
        print(f"🎵 [VideoMux] Adding BGM to final video")
        try:
            resolved_bgm = os.path.abspath(bgm_path)
            if not os.path.exists(resolved_bgm):
                print(f"⚠️ [VideoMux] BGM file not found at: {resolved_bgm}")
                bgm = None
            else:
                print(f"🎵 [VideoMux] Resolved BGM path: {resolved_bgm}")
                bgm = AudioFileClip(resolved_bgm)
                if bgm.reader is None:
                    print(f"⚠️ [VideoMux] BGM file corrupted: {resolved_bgm}")
                    bgm = None
                else:
                    print(f"🎵 [VideoMux] BGM loaded successfully, duration: {bgm.duration}s")
        except Exception as e:
            print(f"⚠️ [VideoMux] Failed to load BGM {bgm_path}: {str(e)}")
            bgm = None
    else:
        bgm = None
    
    if bgm:
        print(f"🎵 [VideoMux] Processing BGM with normalization={normalize}")
        # Adjust BGM duration to match final video without looping (pad with silence)
        if bgm.duration > final_video.duration:
            bgm = bgm.subclipped(0, final_video.duration)
        elif bgm.duration < final_video.duration:
            # Pad with silence using manual array concatenation
            # (concatenate_audioclips has a bug that loses audio at the beginning)
            try:
                fps = getattr(bgm, 'fps', 44100)
                bgm_arr = bgm.to_soundarray(fps=fps)
                channels = bgm_arr.shape[1] if bgm_arr.ndim == 2 else 1
            except Exception:
                fps, channels = 44100, 2
                bgm_arr = bgm.to_soundarray(fps=fps)
            remaining = max(0.0, float(final_video.duration) - float(bgm.duration))
            silence_samples = int(remaining * fps)
            silence_arr = np.zeros((silence_samples, channels), dtype=np.float32)
            padded_arr = np.concatenate([bgm_arr, silence_arr], axis=0)
            bgm = AudioArrayClip(padded_arr, fps=fps).with_duration(final_video.duration)
        
        # Normalize BGM to consistent loudness
        if normalize:
            print(f"🎚️ [VideoMux] Normalizing BGM audio")
            bgm_norm = _normalize_audio_clip(bgm, target_rms=bgm_target_rms)
        else:
            bgm_norm = bgm
        # Scale to configured volume
        bgm_scaled = _scale_audio_clip(bgm_norm, float(bgm_volume))
        # Ensure BGM starts at time 0 for proper mixing
        bgm_scaled = bgm_scaled.with_start(0)
        if fade_duration and fade_duration > 0:
            try:
                # Prefer clip methods if available to avoid import dependency on moviepy.audio.fx
                if hasattr(bgm_scaled, 'audio_fadein'):
                    bgm_scaled = bgm_scaled.audio_fadein(fade_duration)
                if hasattr(bgm_scaled, 'audio_fadeout'):
                    bgm_scaled = bgm_scaled.audio_fadeout(fade_duration)
            except Exception:
                pass
        print(f"🔉 [VideoMux] BGM scaled to {bgm_volume:.2f} for background mixing")
        
        # Mix BGM with existing audio (video + narration)
        if final_video.audio:
            print(f"🎚️ [VideoMux] Mixing BGM with existing audio tracks")
            mixed_audio = CompositeAudioClip([final_video.audio, bgm_scaled])
            final_video = final_video.with_audio(mixed_audio)
            opened_audios.append(mixed_audio)
        else:
            final_video = final_video.with_audio(bgm_scaled)
        opened_audios.extend([bgm, bgm_norm, bgm_scaled])
    
    # Set output path
    if not output_path:
        os.makedirs("videos", exist_ok=True)
        ts = datetime.utcnow().strftime("%Y%m%d%H%M%S")
        output_path = os.path.join("videos", f"final_complete_{ts}.mp4")
    
    # Prepend/append optional intro & outro title/CTA cards. Each card is built
    # to match the main video size and concatenated with a compose method so a
    # size mismatch cannot corrupt the timeline. A card that fails to build is
    # skipped (fail-safe) and the video is produced exactly as before. When an
    # intro card is added, subtitle windows are shifted so captions still align
    # with their segments on the extended timeline.
    card_clips = []  # keep refs to close after write
    intro_shift = 0.0
    if intro_card or outro_card:
        try:
            main_size = final_video.size
            pieces = [final_video]
            if intro_card:
                intro_clip = build_card_clip(
                    intro_card, main_size, duration=card_duration,
                    font=subtitle_font, fps=(output_fps or 24),
                )
                if intro_clip is not None:
                    pieces = [intro_clip] + pieces
                    card_clips.append(intro_clip)
                    intro_shift = float(getattr(intro_clip, "duration", 0) or 0)
            if outro_card:
                outro_clip = build_card_clip(
                    outro_card, main_size, duration=card_duration,
                    font=subtitle_font, fps=(output_fps or 24),
                )
                if outro_clip is not None:
                    pieces = pieces + [outro_clip]
                    card_clips.append(outro_clip)
            if len(pieces) > 1:
                base_audio = final_video.audio
                sequenced = concatenate_videoclips(pieces, method="compose")
                # Cards carry no audio; re-attach the mixed main-video audio,
                # shifted by the intro card duration so it stays in sync.
                if base_audio is not None:
                    try:
                        sequenced = sequenced.with_audio(base_audio.with_start(intro_shift))
                    except Exception as ae:
                        print(f"⚠️ [VideoMux] Could not re-anchor audio after cards: {ae}")
                final_video = sequenced
                # Shift subtitle windows so captions stay on their segments.
                if intro_shift > 0 and segment_windows:
                    segment_windows = [
                        (s + intro_shift, e + intro_shift) for (s, e) in segment_windows
                    ]
                print(f"🪧 [VideoMux] Added {len(card_clips)} card(s) (intro_shift={intro_shift:.2f}s)")
        except Exception as e:
            # Any failure -> keep the card-free video (graceful degradation).
            print(f"⚠️ [VideoMux] Intro/outro cards failed, rendering without cards: {e}")

    # Burn in timed subtitle captions (fail-safe: never blocks the render).
    subtitle_overlays = []
    if subtitle_enable and subtitle_texts:
        try:
            from moviepy import CompositeVideoClip

            overlays = _build_subtitle_clips(
                subtitle_texts=list(subtitle_texts),
                segment_windows=segment_windows,
                video_size=final_video.size,
                font=subtitle_font,
                font_size=subtitle_font_size,
                scale=subtitle_scale,
                bottom_margin=subtitle_bottom_margin,
                mode=subtitle_mode,
            )
            if overlays:
                base_audio = final_video.audio
                composited = CompositeVideoClip([final_video] + overlays)
                # CompositeVideoClip drops audio unless re-attached explicitly.
                if base_audio is not None:
                    composited = composited.with_audio(base_audio)
                final_video = composited
                subtitle_overlays = overlays
                print(f"📝 [VideoMux] Burned {len(overlays)} subtitle caption(s) onto video")
        except Exception as e:
            # Any failure -> keep the caption-free video (graceful degradation).
            print(f"⚠️ [VideoMux] Subtitle overlay failed, rendering without captions: {e}")

    # Broadly-compatible H.264 + AAC encoding. faststart moves the moov atom to
    # the front so the file streams/plays before it's fully downloaded (web).
    ffmpeg_params = ["-movflags", "+faststart", "-pix_fmt", "yuv420p"]
    # Speed: the final encode is a full-length pass; a faster preset + all cores
    # cuts it substantially with negligible quality loss for this content.
    # Env-overridable so quality can be dialed back up if ever needed.
    _final_preset = os.environ.get("ARTALOR_FINAL_PRESET") or (
        output_preset if output_preset != "medium" else "veryfast")
    _final_threads = int(os.environ.get("ARTALOR_FINAL_THREADS", str(os.cpu_count() or 4)))
    write_kwargs = dict(
        codec="libx264",
        audio_codec="aac",
        audio_bitrate=output_audio_bitrate,
        preset=_final_preset,
        threads=_final_threads,
        ffmpeg_params=ffmpeg_params,
    )
    if output_fps:
        write_kwargs["fps"] = int(output_fps)
    if output_bitrate:
        write_kwargs["bitrate"] = output_bitrate

    print(f"💾 [VideoMux] Writing final video: {output_path}")
    try:
        final_video.write_videofile(output_path, **write_kwargs)
    except Exception as e:
        # Fail-safe: retry with the minimal, previously-proven write call so we
        # never regress the baseline (valid H.264 + AAC) due to an encoding knob.
        print(f"⚠️ [VideoMux] Enhanced encode failed ({e}); retrying with baseline settings")
        final_video.write_videofile(output_path, codec="libx264", audio_codec="aac")

    # Clean up (close AFTER writing to avoid NoneType readers)
    try:
        final_video.close()
    except Exception:
        pass
    for clip in subtitle_overlays:
        try:
            clip.close()
        except Exception:
            pass
    for clip in card_clips:
        try:
            clip.close()
        except Exception:
            pass
    for clip in opened_audios:
        try:
            clip.close()
        except Exception:
            pass
    for video in video_segments:
        try:
            video.close()
        except Exception:
            pass
    
    return output_path
