# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

# workflow_applications/narrative/narrative_workflow_langgraph.py
"""LangGraph-based NARRATIVE (explainer) video workflow.

Turns a long article / event-analysis script into a narrated explainer video:
faithful, segment-by-segment TTS of the source text paired with a MIX of
on-screen visuals — info-cards (key information on screen), Ken-Burns still
images, and a small amount of true text-to-video. The default strategy prefers
info-cards + Ken-Burns images and uses t2v sparingly (cost control).

Topology (mirrors the story workflow's proven structure):

    START -> narrative_analysis -> visual_generation -> segmented_tts
          -> video_editing -> final_critic -> (regen -> video_editing | END)

Design notes
------------
* ``narrative_analysis`` (ChatNode via NarrativeAnalyzer) segments the source
  into an ordered plan; each segment carries a faithful ``narration``, a
  ``visual_type`` and either an info-card ``info_card_spec`` (N2 schema) or an
  ``image_prompt``.
* ``visual_generation`` dispatches per segment: info_card -> render a PNG with
  ``modules.tools.infocard.render_info_card`` into ``sub_video_<i>/image_first.png``;
  ken_burns_image -> generate a still with the shared ImageNode; t2v -> generate
  a still then a short clip via VideoNode. Non-t2v segments leave their video
  slot empty so the edit node's Ken Burns fallback animates the still.
* ``segmented_tts`` speaks each segment's narration (VoiceoverNode) in the
  selected language, then concatenates the clips into one full narration track
  aligned to per-segment slot durations (the "full length, not truncated" fix).
* ``video_editing`` (VideoEditNode / mux_video_with_audio_segments) assembles the
  clips + full narration + transitions + burned-in subtitles.
* ``final_critic`` is a lightweight deterministic whole-video sanity check.

Everything reuses the shared reliability infra (bounded polling / retry lives
inside the generation tools) and is fail-safe: a bad segment or visual degrades
gracefully (Ken Burns of a still, or a plain title card) instead of crashing the
whole video.

Usage:
  python narrative_workflow_langgraph.py --text-file article.txt \\
      --task-path task_data/my_narrative --language Chinese \\
      --target-duration 120 [--config my_config.json]
"""

import os
import sys
import argparse
import sqlite3
import json
import hashlib
from datetime import datetime, timezone
from typing import TypedDict, Annotated, Any, Optional, List

import numpy as np
from moviepy import AudioFileClip, VideoFileClip, concatenate_audioclips
from moviepy.audio.AudioClip import AudioArrayClip

# LangGraph
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.sqlite import SqliteSaver

# Add architecture paths (backend root) + this dir (for config_manager import).
current_dir = os.path.dirname(os.path.abspath(__file__))
arch_root = os.path.join(current_dir, '../../')
sys.path.insert(0, arch_root)
sys.path.insert(0, current_dir)

# Data Version Manager
from modules.utils.data_version_manager import DataVersionManager

# Infrastructure nodes (reused, not reinvented).
infra_image = __import__('modules.nodes.image_node', fromlist=['ImageNode'])
infra_video = __import__('modules.nodes.video_node', fromlist=['VideoNode'])
infra_audio = __import__('modules.nodes.audio_node', fromlist=['VoiceoverNode', 'VideoEditNode'])
ImageNode = infra_image.ImageNode
VideoNode = infra_video.VideoNode
VoiceoverNode = infra_audio.VoiceoverNode
VideoEditNode = infra_audio.VideoEditNode

# Info-card renderer (N2 — frozen; imported only).
from modules.tools.infocard import render_info_card

# Cooperative stop: raised/checked at node boundaries so a Stop request aborts
# the run promptly (subprocess is also killed by the server, but the in-process
# rerun/continue thread path can only be stopped cooperatively).
from modules.tools.reliability import check_stop, StopRequested

# Per-segment information-design image brief (turns verbatim narration into a
# rich, layout-aware infographic prompt for the image model).
from domain_components.prompts.narrative_prompts import NARRATIVE_IMAGE_BRIEF_TEMPLATE

# Narrative planner (W3 — Direction A).
biz_narrative = __import__('domain_components.generation.narrative_analyzer',
                           fromlist=['NarrativeAnalyzer'])
NarrativeAnalyzer = biz_narrative.NarrativeAnalyzer

# Quality-feedback critic (reused from the shared critics package). Import-safe.
try:
    from domain_components.critics import evaluate_final_video, get_regenerate_cap
    _CRITICS_AVAILABLE = True
except Exception:  # pragma: no cover - critics optional
    evaluate_final_video = None
    get_regenerate_cap = None
    _CRITICS_AVAILABLE = False


# ============================================================================
# Reducers + small media helpers (mirror the story workflow)
# ============================================================================
def replace_value(left: Any, right: Any) -> Any:
    """State reducer: replace old value with new value unless new value is None."""
    return right if right is not None else left


def _measure_audio_duration(path: str) -> Optional[float]:
    """Return the audio duration in seconds, or ``None`` if unmeasurable."""
    if not path or not os.path.exists(path):
        return None
    clip = None
    try:
        clip = AudioFileClip(path)
        return float(clip.duration) if clip.duration is not None else None
    except Exception:
        return None
    finally:
        if clip is not None:
            clip.close()


def _measure_video_duration(path: str) -> Optional[float]:
    """Return the video duration in seconds, or ``None`` if unmeasurable."""
    if not path or not os.path.exists(path):
        return None
    clip = None
    try:
        clip = VideoFileClip(path)
        return float(clip.duration) if clip.duration is not None else None
    except Exception:
        return None
    finally:
        if clip is not None:
            clip.close()


def _concatenate_audio_segments(
    segment_paths: List[str],
    output_path: str,
    slot_durations: Optional[List[Optional[float]]] = None,
) -> Optional[float]:
    """Concatenate per-segment narration clips into one track.

    When ``slot_durations`` is provided, each clip is trimmed / silence-padded to
    its slot so the narration stays aligned with the visual timeline. Returns the
    merged duration, or ``None`` when no valid inputs exist. Fail-safe on I/O.
    """
    valid_paths = [p for p in segment_paths if isinstance(p, str) and os.path.exists(p)]
    if not valid_paths:
        return None

    clips = []
    merged_clip = None
    try:
        for i, path in enumerate(valid_paths):
            clip = AudioFileClip(path)
            target_duration = None
            if isinstance(slot_durations, list) and i < len(slot_durations):
                try:
                    raw_duration = slot_durations[i]
                    if raw_duration is not None:
                        target_duration = float(raw_duration)
                except Exception:
                    target_duration = None

            if target_duration and target_duration > 0:
                if clip.duration > target_duration:
                    clip = clip.subclipped(0, target_duration)
                elif clip.duration < target_duration:
                    fps = getattr(clip, 'fps', 44100)
                    clip_arr = clip.to_soundarray(fps=fps)
                    channels = clip_arr.shape[1] if clip_arr.ndim == 2 else 1
                    silence_samples = int(max(target_duration - clip.duration, 0) * fps)
                    silence_arr = np.zeros((silence_samples, max(1, channels)), dtype=np.float32)
                    padded_arr = np.concatenate([clip_arr, silence_arr], axis=0)
                    padded_clip = AudioArrayClip(padded_arr, fps=fps).with_duration(target_duration)
                    try:
                        clip.close()
                    except Exception:
                        pass
                    clip = padded_clip

            clips.append(clip)
        merged_clip = concatenate_audioclips(clips)
        merged_clip.write_audiofile(output_path, logger=None)
        return float(merged_clip.duration) if merged_clip.duration is not None else None
    finally:
        if merged_clip is not None:
            merged_clip.close()
        for clip in clips:
            try:
                clip.close()
            except Exception:
                pass


# ============================================================================
# State schema
# ============================================================================
class WorkflowState(TypedDict, total=False):
    """State schema for the narrative video workflow.

    Node names (``narrative_analysis``, ``visual_generation``, ``segmented_tts``,
    ``video_editing``) are handled by LangGraph automatically; every other shared
    field must be declared here so LangGraph merges it into state.
    """
    # Input
    source_text: Annotated[str, replace_value]
    language: Annotated[str, replace_value]
    target_duration: Annotated[int, replace_value]
    video_duration_per_clip: Annotated[float, replace_value]

    # Planner output
    title: Annotated[str, replace_value]
    summary: Annotated[str, replace_value]
    segments: Annotated[list, replace_value]           # list of narrated-segment dicts
    narration_language_preference: Annotated[str, replace_value]
    fidelity: Annotated[str, replace_value]  # verbatim (default) | condensed
    narration_language_instruction: Annotated[str, replace_value]

    # Visual generation output
    generated_videos: Annotated[list, replace_value]   # per-segment video path or None
    segment_images: Annotated[list, replace_value]     # per-segment still image path

    # TTS output
    voiceover_path: Annotated[str, replace_value]
    segment_voiceover_paths: Annotated[list, replace_value]
    segment_slot_durations: Annotated[list, replace_value]  # per-segment visual/audio slot seconds

    # Final output
    final_video: Annotated[str, replace_value]

    # Control flow
    _dirty_flags: Annotated[dict, replace_value]
    _final_critic_decision: Annotated[str, replace_value]
    _final_critic_attempt: Annotated[int, replace_value]
    _critic_report: Annotated[dict, replace_value]


# ============================================================================
# Dirty-check wrapper (mirrors the story workflow)
# ============================================================================
def wrap_node_with_dirty_check(node_func, node_name: str, node_instance=None):
    """Wrap a node so LangGraph passes ``force_execute`` / ``create_new_version``.

    A slimmed version of the story workflow's wrapper. The narrative graph does
    not depend on the fine-grained Pydantic dependency models, so this simply
    threads the execution options and clears the node's own dirty flag.
    """
    def wrapped_node(state: dict) -> dict:
        # Cooperative stop: abort at the node boundary before doing any work so a
        # Stop request halts the graph within a node hop rather than after the
        # whole (possibly minutes-long) node finishes.
        check_stop(where=f"node:{node_name}")
        force_execute = state.get('_force_execute', False)
        create_new_version = state.get('_create_new_version', False)
        dirty_flags = dict(state.get('_dirty_flags', {}) or {})
        if dirty_flags.get(node_name):
            force_execute = True
        result = node_func(state, force_execute=force_execute, create_new_version=create_new_version)
        if isinstance(result, dict):
            if node_name in dirty_flags:
                dirty_flags.pop(node_name, None)
                result.setdefault('_dirty_flags', dirty_flags)
        return result

    return wrapped_node


# ============================================================================
# App builder
# ============================================================================
def build_app(task_path: str = None, compile_graph: bool = True,
              workflow_config_path: str = None, resume: bool = None):
    """Build (and optionally compile) the narrative LangGraph application.

    Args:
        task_path: Task directory. Auto-generated under ``task_data/`` if absent.
        compile_graph: When ``False`` return the uncompiled builder (for viz).
        workflow_config_path: Optional path to a workflow config JSON.
        resume: Deprecated; resume is auto-detected from an existing checkpoint.

    Returns:
        ``(app, task_path, config_manager)`` when compiled, else the graph builder.
    """
    # Auto-detect resume.
    resume = False
    if task_path and os.path.exists(task_path):
        resume = os.path.exists(os.path.join(task_path, 'checkpoints.sqlite'))
        if resume:
            print("🔍 Auto-detected: task_path exists with checkpoint, using resume mode")

    if not task_path:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        task_path = os.path.join('task_data', f"narrative_video_langgraph_{timestamp}")
    os.makedirs(task_path, exist_ok=True)
    if not resume:
        print(f"📁 Narrative task directory: {task_path}")

    from config_manager import ConfigManager
    config_manager = ConfigManager(task_path, workflow_config_path)
    workflow_config = config_manager.workflow_config or {}

    narrative_settings = workflow_config.get('narrative_settings', {}) or {}
    min_segments = int(narrative_settings.get('min_segments', 6))
    max_segments = int(narrative_settings.get('max_segments', 20))
    max_t2v = int(narrative_settings.get('max_t2v', 2))
    still_duration = float(narrative_settings.get('info_card_still_duration', 6.0))

    # Instantiate reused nodes.
    narrative_analyzer = NarrativeAnalyzer.create_node(
        'narrative_analysis', task_path,
        min_segments=min_segments, max_segments=max_segments, max_t2v=max_t2v,
    )
    image_generator = ImageNode('visual_generation', task_path)
    video_generator = VideoNode('visual_generation_video', task_path)
    voiceover_generator = VoiceoverNode('tts', task_path)
    video_editor = VideoEditNode('video_editing', task_path)

    for gen in (image_generator, video_generator, voiceover_generator):
        gen.set_config_manager(config_manager)

    image_gen_config = workflow_config.get('image_generation', {})
    video_gen_config = workflow_config.get('video_generation', {})
    tts_config = workflow_config.get('tts', {})

    image_generator.configure(default_model=image_gen_config.get('model', 'google/nano-banana-pro'))
    video_generator.configure(default_model=video_gen_config.get(
        'model', 'lucataco/wan-2.2-first-last-frame'))
    voiceover_generator.configure(
        default_model=tts_config.get('model', 'minimax/speech-2.8-hd'),
        voice=tts_config.get('parameters', {}).get('voice_id'),
    )

    node_registry = {
        'narrative_analysis': narrative_analyzer,
        'visual_generation': image_generator,
        'segmented_tts': voiceover_generator,
        'video_editing': video_editor,
    }

    # ------------------------------------------------------------------
    # Node: narrative_analysis
    # ------------------------------------------------------------------
    def node_narrative_analysis(state: dict, force_execute=False, create_new_version=False) -> dict:
        """Segment the source text into a narrated-explainer plan."""
        state_with_options = {**state, '_force_execute': force_execute,
                              '_create_new_version': create_new_version}
        # Ensure the planner sees the language + duration + fidelity.
        state_with_options.setdefault('narration_language_preference', state.get('language'))
        # Fidelity: how closely to follow the user's script. Default "verbatim"
        # (read the script almost as written) so the whole text is spoken; can be
        # set to "condensed" via config for a shorter faithful retelling.
        state_with_options.setdefault(
            'fidelity',
            state.get('fidelity') or narrative_settings.get('fidelity', 'verbatim'))
        result = narrative_analyzer(state_with_options)
        payload = result.get('narrative_analysis', result) if isinstance(result, dict) else {}

        segments = payload.get('segments', []) or []
        # Initialize data versioning for the segment slots (best-effort).
        try:
            dvm = DataVersionManager(task_path)
            pseudo_storyboard = [{'id': i} for i in range(len(segments))]
            dvm.initialize_from_storyboard(
                pseudo_storyboard,
                global_assets=['voiceover', 'final_video'],
                segment_assets=['image_first', 'image_last', 'video'],
            )
            print(f"📦 Initialized data versioning for {len(segments)} narrative segments")
        except Exception as e:
            print(f"⚠️ Failed to initialize data versioning: {e}")

        return {
            'title': payload.get('title', ''),
            'summary': payload.get('summary', ''),
            'segments': segments,
            'language': payload.get('language', state.get('language')),
            'narration_language_preference': payload.get('narration_language_preference'),
            'narration_language_instruction': payload.get('narration_language_instruction'),
        }

    # ------------------------------------------------------------------
    # Node: visual_generation
    # ------------------------------------------------------------------
    def _render_info_card_still(spec: dict, out_path: str) -> Optional[str]:
        """Render an info-card PNG (fail-safe). Returns path or ``None``."""
        try:
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            return render_info_card(spec, out_path)
        except Exception as e:
            print(f"⚠️ [visual_generation] info-card render failed: {e}")
            return None

    def _generate_still_image(prompt: str, out_path: str, create_new_version: bool) -> Optional[str]:
        """Generate a still image via the shared ImageNode (fail-safe).

        This is a single-shot, per-segment use of the shared ImageNode: we pass a
        SINGLE-element ``image_descriptions`` list, so ImageNode always enumerates
        it at idx 0 and would internally register the result under a fixed
        ``['sub_video_0', 'image_first']`` — clobbering segment 0's slot for every
        Ken-Burns/t2v segment. The correct per-segment registration is done by the
        caller via ``dvm.update_version([f'sub_video_{i}', ...])``. So we neutralize
        the ImageNode's own DVM side effect here by temporarily detaching its DVM
        (``update_data_version`` is a no-op when ``self.dvm`` is falsy) and restore
        it afterwards. Ads/story keep the ImageNode's normal DVM behavior untouched.
        """
        saved_dvm = getattr(image_generator, 'dvm', None)
        try:
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            image_generator._create_new_version = create_new_version
            # Suppress the shared ImageNode's fixed-index (sub_video_0) DVM write
            # for this single-shot per-segment call; the caller registers the
            # correct sub_video_<i> entry itself.
            image_generator.dvm = None
            node_inputs = {
                '_force_execute': False,
                '_create_new_version': create_new_version,
                'image_descriptions': [{
                    'first_image': {'prompt': prompt, 'output_path': out_path},
                    'last_image': {'prompt': prompt, 'output_path': out_path},
                }],
            }
            result = image_generator(node_inputs)
            payload = result.get('visual_generation', result) if isinstance(result, dict) else {}
            imgs = payload.get('generated_images', []) if isinstance(payload, dict) else []
            if imgs:
                entry = imgs[0]
                if isinstance(entry, (list, tuple)) and entry:
                    return entry[0]
                if isinstance(entry, str):
                    return entry
            # Fallback to the on-disk path if the node wrote it.
            if os.path.exists(out_path):
                return out_path
        except Exception as e:
            print(f"⚠️ [visual_generation] image generation failed: {e}")
        finally:
            # Always restore so any other ImageNode use keeps normal DVM behavior.
            image_generator.dvm = saved_dvm
        return out_path if os.path.exists(out_path) else None

    def _generate_t2v_clip(video_desc: str, image_path: str, idx: int,
                           create_new_version: bool) -> Optional[str]:
        """Generate a short t2v clip from a seed still via the shared VideoNode."""
        try:
            video_generator._create_new_version = create_new_version
            node_inputs = {
                '_force_execute': False,
                '_create_new_version': create_new_version,
                'generated_images': [[image_path, image_path]],
                'storyboard': [{'video_description': video_desc, 'index': idx}],
            }
            result = video_generator(node_inputs)
            payload = result.get('visual_generation_video', result) if isinstance(result, dict) else {}
            vids = payload.get('generated_videos', []) if isinstance(payload, dict) else []
            if vids and isinstance(vids[0], str) and os.path.exists(vids[0]):
                return vids[0]
        except Exception as e:
            print(f"⚠️ [visual_generation] t2v generation failed for segment {idx}: {e}")
        return None

    def _image_brief(seg: dict, video_title: str, caption_language: str) -> Optional[str]:
        """Summarize a segment's verbatim narration into a rich, layout-aware
        infographic prompt for the image model (fail-safe → returns None)."""
        narration = (seg.get('narration') or '').strip()
        if not narration:
            return None
        try:
            prompt = NARRATIVE_IMAGE_BRIEF_TEMPLATE.format(
                video_title=video_title or '',
                heading=seg.get('heading', '') or '',
                segment_text=narration[:1200],
                caption_language=caption_language or 'the narration language',
            )
            resp = narrative_analyzer.chat_model.invoke(prompt)
            brief = getattr(resp, 'content', resp)
            brief = brief.strip() if isinstance(brief, str) else ''
            return brief or None
        except Exception as e:
            print(f"⚠️ [visual_generation] image brief failed: {e}")
            return None

    def node_visual_generation(state: dict, force_execute=False, create_new_version=False) -> dict:
        """Dispatch each segment to its visual: info-card / Ken-Burns image / t2v.

        Writes each segment's still to ``sub_video_<i>/image_first.png`` so the
        edit node's Ken Burns fallback can animate it; produces a real clip only
        for the (capped) t2v segments. ``generated_videos[i]`` is a real path for
        t2v segments and ``None`` otherwise (filled by Ken Burns at edit time).
        """
        segments = state.get('segments') or []
        dvm = DataVersionManager(task_path)
        generated_videos: List[Optional[str]] = []
        segment_images: List[Optional[str]] = []

        video_title = state.get('title') or state.get('topic') or ''
        caption_lang = state.get('language') or narrative_settings.get('language') or ''

        for i, seg in enumerate(segments):
            check_stop(where=f"visual_generation:seg{i}")
            seg = seg if isinstance(seg, dict) else {}
            vtype = seg.get('visual_type', 'info_card')
            sub_dir = os.path.join(task_path, f'sub_video_{i}')
            os.makedirs(sub_dir, exist_ok=True)
            still_path = os.path.join(sub_dir, 'image_first.png')

            still = None
            if vtype == 'info_card':
                spec = seg.get('info_card_spec') or {
                    'type': 'title', 'title': seg.get('heading', '') or '•'}
                still = _render_info_card_still(spec, still_path)
                if still is None:
                    # Degrade to a plain title card, then to an image prompt.
                    still = _render_info_card_still(
                        {'type': 'title', 'title': seg.get('heading', '') or '•'}, still_path)
                    if still is None and seg.get('image_prompt'):
                        still = _generate_still_image(seg['image_prompt'], still_path, create_new_version)
            else:
                brief = _image_brief(seg, video_title, caption_lang)
                prompt = brief or seg.get('image_prompt') or seg.get('heading') or seg.get('narration', '')[:120]
                if brief:
                    print(f"🎨 [visual_generation] segment {i}: using LLM image brief ({len(brief)} chars)")
                still = _generate_still_image(prompt, still_path, create_new_version)
                if still is None:
                    # Degrade to an info card of the heading so the segment survives.
                    still = _render_info_card_still(
                        {'type': 'title', 'title': seg.get('heading', '') or '•'}, still_path)

            if still:
                try:
                    dvm.update_version([f'sub_video_{i}', 'image_first'], still)
                    dvm.update_version([f'sub_video_{i}', 'image_last'], still)
                except Exception as e:
                    print(f"⚠️ [visual_generation] failed to register image for segment {i}: {e}")
            segment_images.append(still)

            # Only t2v segments get a real generated clip; others rely on Ken Burns.
            video_path = None
            if vtype == 't2v' and still:
                video_path = _generate_t2v_clip(
                    seg.get('image_prompt') or seg.get('heading', ''), still, i, create_new_version)
                if video_path:
                    try:
                        dvm.update_version([f'sub_video_{i}', 'video'], video_path)
                    except Exception:
                        pass
            generated_videos.append(video_path)

        n_cards = sum(1 for s in segments if isinstance(s, dict) and s.get('visual_type') == 'info_card')
        n_imgs = sum(1 for s in segments if isinstance(s, dict) and s.get('visual_type') == 'ken_burns_image')
        n_t2v = sum(1 for s in segments if isinstance(s, dict) and s.get('visual_type') == 't2v')
        print(f"🖼️ [visual_generation] {len(segments)} segments -> "
              f"info_card={n_cards}, ken_burns_image={n_imgs}, t2v={n_t2v}")

        return {'generated_videos': generated_videos, 'segment_images': segment_images}

    # ------------------------------------------------------------------
    # Node: segmented_tts
    # ------------------------------------------------------------------
    def node_segmented_tts(state: dict, force_execute=False, create_new_version=False) -> dict:
        """Speak each segment's narration, then concatenate into one track."""
        segments = state.get('segments') or []
        tts_overrides = dict(tts_config.get('parameters', {}))
        # Honor the selected narration language via TTS language_boost when set.
        lang = state.get('language') or narrative_settings.get('language')
        if lang and 'language_boost' not in tts_overrides:
            tts_overrides['language_boost'] = lang

        generated_videos = state.get('generated_videos') or []
        # Per-segment slot durations. For a real t2v clip use its measured length;
        # for a still (info-card / Ken-Burns image) the slot is decided AFTER TTS
        # below so the visual holds for the FULL narration (the whole text must be
        # read). Here we only seed t2v slots; stills stay None until TTS is known.
        slot_durations: List[Optional[float]] = []
        for i in range(len(segments)):
            vp = generated_videos[i] if i < len(generated_videos) else None
            dur = _measure_video_duration(vp) if vp else None
            slot_durations.append(dur)  # None for stills -> filled from TTS below

        segment_paths: List[Optional[str]] = []
        segment_durations: List[Optional[float]] = []
        effective_params: dict = {}
        dvm = DataVersionManager(task_path)

        voiceover_generator._create_new_version = create_new_version
        for i, seg in enumerate(segments):
            check_stop(where=f"segmented_tts:seg{i}")
            seg = seg if isinstance(seg, dict) else {}
            text = str(seg.get('narration', '')).strip()
            if not text:
                print(f"⚠️ [segmented_tts] Segment {i} has empty narration; skipping")
                segment_paths.append(None)
                segment_durations.append(None)
                continue
            sub_dir = os.path.join(task_path, f'sub_video_{i}')
            os.makedirs(sub_dir, exist_ok=True)
            seg_path = voiceover_generator.prepare_output_path(os.path.join(sub_dir, 'voiceover.mp3'))
            try:
                model_params = voiceover_generator.get_model_parameters(
                    asset_path=seg_path, overrides=tts_overrides)
                current_model = model_params.get('model', voiceover_generator.default_model)
                voice = (model_params.get('voice_id') or model_params.get('voice')
                         or voiceover_generator.voice)
                tts_call_params = {k: v for k, v in model_params.items()
                                   if k not in {'model', 'text', 'voice'}}
                from modules.tools.audio_gen import replicate_tts
                result_path = replicate_tts(
                    text=text, voice=voice, model=current_model,
                    output_dir=sub_dir, **tts_call_params)
                if result_path and os.path.exists(result_path):
                    if os.path.abspath(result_path) != os.path.abspath(seg_path):
                        os.replace(result_path, seg_path)
                    dur = _measure_audio_duration(seg_path)
                    voiceover_generator.save_asset_metadata(seg_path, {
                        'model': current_model, 'voice': voice, 'text': text,
                        'duration': dur, 'segment_index': i,
                        'language_boost': model_params.get('language_boost'),
                    })
                    segment_paths.append(seg_path)
                    segment_durations.append(dur)
                    effective_params = model_params
                    try:
                        dvm.update_version([f'sub_video_{i}', 'voiceover'], seg_path)
                    except Exception as e:
                        print(f"⚠️ [segmented_tts] failed to register voiceover for segment {i}: {e}")
                    print(f"🎤 [segmented_tts] Segment {i}: {dur if dur else '?'}s")
                else:
                    print(f"❌ [segmented_tts] Segment {i} TTS returned no file")
                    segment_paths.append(None)
                    segment_durations.append(None)
            except Exception as e:
                print(f"❌ [segmented_tts] Segment {i} failed (degrading): {e}")
                segment_paths.append(None)
                segment_durations.append(None)

        # Finalize slot durations so the WHOLE narration is heard: for still
        # segments (info-card / Ken-Burns image, no real t2v clip) hold the visual
        # for the full TTS length + a small tail pause. This makes the total video
        # length track the text length instead of a fixed per-card duration.
        tail_pad = float(narrative_settings.get('segment_tail_padding', 0.6))
        min_still = float(narrative_settings.get('min_segment_duration', 2.0))
        for i in range(len(slot_durations)):
            if slot_durations[i] is not None:
                continue  # real t2v clip length already set
            tts_dur = segment_durations[i] if i < len(segment_durations) else None
            if tts_dur and tts_dur > 0:
                slot_durations[i] = max(min_still, float(tts_dur) + tail_pad)
            else:
                slot_durations[i] = still_duration  # no narration -> default still
        try:
            _total = sum(d for d in slot_durations if d)
            print(f"⏱️ [segmented_tts] Planned total video ~{_total:.1f}s "
                  f"across {len(slot_durations)} segments (follows text length)")
        except Exception:
            pass

        # Concatenate into one full narration track aligned to the slots.
        voiceover_path = voiceover_generator.prepare_output_path(
            os.path.join(voiceover_generator.output_dir, 'voiceover.mp3'))
        merged_duration = _concatenate_audio_segments(
            segment_paths, voiceover_path, slot_durations=slot_durations)

        if merged_duration:
            try:
                voiceover_generator.save_asset_metadata(voiceover_path, {
                    'model': effective_params.get('model', voiceover_generator.default_model),
                    'segment_count': len([p for p in segment_paths if p]),
                    'segment_paths': segment_paths,
                    'segment_durations': segment_durations,
                    'segment_slot_durations': slot_durations,
                    'duration': merged_duration,
                    'source_mode': 'narrative_segmented_voiceover',
                })
                voiceover_generator.update_data_version(['voiceover'], voiceover_path)
            except Exception as e:
                print(f"⚠️ [segmented_tts] Failed to persist voiceover metadata: {e}")
            return {'voiceover_path': voiceover_path,
                    'segment_voiceover_paths': segment_paths,
                    'segment_slot_durations': slot_durations}

        print("⚠️ [segmented_tts] No narration produced; final video will have no voiceover")
        return {'voiceover_path': None, 'segment_voiceover_paths': segment_paths,
                'segment_slot_durations': slot_durations}

    # ------------------------------------------------------------------
    # Node: video_editing
    # ------------------------------------------------------------------
    def node_edit(state: dict, force_execute=False, create_new_version=False) -> dict:
        """Assemble the segment visuals + full narration into the final video."""
        state_with_options = {**state, '_force_execute': force_execute,
                              '_create_new_version': create_new_version}
        segments = state.get('segments') or []

        # --- Subtitle wiring (self-contained) ---------------------------------
        # The edit node applies runtime params only from
        # ``_node_runtime_params['edit']['parameters']``; nothing populated it
        # before, so the config's ``video_editor.parameters`` (incl.
        # ``subtitle_enable``) never reached the node and captions never rendered.
        # Forward the configured editor params here and DEFAULT subtitles to ON
        # unless the config explicitly disables them (subtitle_enable == false).
        try:
            # Read the LIVE config: run_workflow reassigns
            # config_manager.workflow_config AFTER build_app captured the
            # closure ``workflow_config``, so the closure copy is stale/empty on
            # a real run. Prefer the live config so editor params (subtitle,
            # outro_card, volumes) actually reach the node.
            _live_cfg = getattr(config_manager, 'workflow_config', None) or workflow_config or {}
            _editor_params = dict(
                (_live_cfg.get('video_editor', {}) or {}).get('parameters', {}) or {}
            )
        except Exception:
            _editor_params = {}
        if 'subtitle_enable' not in _editor_params:
            _editor_params['subtitle_enable'] = True  # default ON
        _runtime = dict(state_with_options.get('_node_runtime_params') or {})
        _edit_rt = dict(_runtime.get('edit') or {})
        _edit_params = dict(_edit_rt.get('parameters') or {})
        # config-provided params first, then any pre-existing runtime overrides win
        _edit_params = {**_editor_params, **_edit_params}
        _edit_rt['parameters'] = _edit_params
        _runtime['edit'] = _edit_rt
        state_with_options['_node_runtime_params'] = _runtime

        # Load per-segment videos (real clips) from state; missing entries are
        # animated from the segment still by the edit node's Ken Burns fallback.
        generated_videos = list(state.get('generated_videos') or [])
        # Ensure the list length matches the number of segments so the edit node
        # walks every slot (None -> Ken Burns still).
        while len(generated_videos) < len(segments):
            generated_videos.append(None)
        state_with_options['generated_videos'] = generated_videos

        try:
            dvm = DataVersionManager(task_path)
            voiceover_path = dvm.get_current_version(['voiceover'])
            if voiceover_path and isinstance(voiceover_path, str) and os.path.exists(voiceover_path):
                state_with_options['voiceover_path'] = voiceover_path
        except Exception as e:
            print(f"⚠️ [video_editing] Could not load voiceover from version manager: {e}")

        # Subtitles: the edit node reads ``segments[i]['segment_text']``.
        # Per-segment durations: the edit node's Ken-Burns fallback reads a
        # ``frames[i]['duration']`` (e.g. "6.0s") to size each still clip. We feed
        # it the TTS-derived slot durations so each visual holds for the full
        # narration of that segment (whole text is read; total tracks text length).
        #
        # Crossfade transitions overlap adjacent clips (padding = -fade), which
        # SHORTENS the concatenated video by ~fade per boundary. The narration
        # track, however, is laid at non-overlapped positions, so without
        # compensation the crossfaded video ends up shorter than the narration and
        # the LAST segment's audio gets trimmed. Compensate by adding ``fade`` to
        # every still clip's duration so the post-overlap video length still
        # covers the full narration, and give the final segment a little extra
        # tail so its audio never gets clipped.
        #
        # CRITICAL: this ``fade`` MUST equal the crossfade the mux actually applies,
        # otherwise the compensation over/under-shoots and the last narration tail
        # is clipped (or clips linger). Use the shared resolver so config
        # (``narrative_settings.transition_duration``) and the
        # ``ARTALOR_TRANSITION_DURATION`` env override drive BOTH sides identically.
        from modules.tools.audio_gen import resolve_transition_duration
        fade = resolve_transition_duration(
            narrative_settings.get('transition_duration')
        )
        tail_guard = float(narrative_settings.get('final_tail_guard', 1.0))
        slot_durations = list(state.get('segment_slot_durations') or [])
        n_seg = len(segments)
        subtitle_segments = []
        frames = []
        for idx, seg in enumerate(segments):
            seg = seg if isinstance(seg, dict) else {}
            subtitle_segments.append({'segment_text': seg.get('narration', '')})
            dur = None
            if idx < len(slot_durations) and slot_durations[idx]:
                try:
                    dur = float(slot_durations[idx])
                except (TypeError, ValueError):
                    dur = None
            if dur:
                dur += fade                     # offset crossfade overlap loss
                if idx == n_seg - 1:
                    dur += tail_guard           # guarantee the last tail is not clipped
            frames.append({'duration': f"{dur:.2f}s" if dur else "6.0s"})
        state_with_options['segments'] = subtitle_segments
        state_with_options['frames'] = frames
        state_with_options['storyboard_frames'] = frames
        state_with_options['transition_duration'] = fade
        # Force the edit node's mux to crossfade with the SAME resolved ``fade``
        # used for the ``dur += fade`` compensation above. The VideoEditNode reads
        # its params from ``_node_runtime_params['edit']['parameters']`` (a bare
        # top-level ``transition_duration`` is ignored), so inject it there. This
        # keeps the narration-not-cut invariant exact regardless of config/env.
        try:
            rp = dict(state_with_options.get('_node_runtime_params') or {})
            edit_rp = dict(rp.get('edit') or {})
            edit_params = dict(edit_rp.get('parameters') or {})
            edit_params['transition_duration'] = fade
            edit_rp['parameters'] = edit_params
            rp['edit'] = edit_rp
            state_with_options['_node_runtime_params'] = rp
        except Exception as e:
            print(f"⚠️ [video_editing] Could not inject transition_duration into edit params: {e}")

        result = video_editor(state_with_options)
        if isinstance(result, dict) and 'video_editing' in result:
            return result['video_editing']
        return result

    # ------------------------------------------------------------------
    # Node: final_critic (lightweight, deterministic, fail-safe)
    # ------------------------------------------------------------------
    def node_final_critic(state: dict, force_execute=False, create_new_version=False) -> dict:
        """Whole-video sanity check after edit (deterministic, fail-safe).

        Narrative video length intentionally FOLLOWS the narration text (the whole
        script is spoken and the visuals hold for the full narration), so the total
        duration is NOT expected to match the user's global ``target_duration`` —
        a long article legitimately yields a video far longer than the target.
        Comparing final duration to ``target_duration`` therefore causes bogus
        "duration deviates N% from requested" failures that force a full, expensive
        re-compose (re-render of every Ken Burns segment + re-mux) which produces
        the exact same length and cannot fix anything. So by default we do NOT feed
        ``target_duration`` into the final duration check for narrative; the check
        can be re-enabled via ``critic.duration_check: true`` in the config.

        The genuine sanity guardrails are always kept: video not empty / not
        implausibly short, decodable frames, first frame not black, and (required)
        audio track presence.
        """
        if not _CRITICS_AVAILABLE:
            return {'_final_critic_decision': 'pass'}
        try:
            cap = get_regenerate_cap(state, config_manager)
            attempt = int(state.get('_final_critic_attempt', 0))
            final_path = state.get('final_video')
            if not final_path:
                try:
                    final_path = DataVersionManager(task_path).get_current_version(['final_video'])
                except Exception:
                    final_path = None

            # Resolve whether the whole-video duration should be checked against the
            # global target_duration. Default OFF for narrative (length follows the
            # narration text). Opt in via critic.duration_check in the config or a
            # per-run state override (_critic_duration_check).
            duration_check = state.get('_critic_duration_check')
            if duration_check is None and config_manager is not None:
                for getter in ('get_workflow_config', 'get_config'):
                    try:
                        fn = getattr(config_manager, getter, None)
                        if callable(fn):
                            cfg = fn()
                            if isinstance(cfg, dict):
                                duration_check = (cfg.get('critic') or {}).get('duration_check')
                                if duration_check is not None:
                                    break
                    except Exception:
                        continue

            target_total = None
            if duration_check:
                target_total = state.get('target_duration')
                try:
                    target_total = float(target_total) if target_total else None
                except (TypeError, ValueError):
                    target_total = None

            decision = evaluate_final_video(
                final_path, requested_duration=target_total, require_audio=True,
                attempt=attempt, max_regenerate=cap)
            updates = {'_critic_report': {'stage': 'final', 'attempt': attempt,
                                          'cap': cap, **decision.to_dict()}}
            if decision.should_regenerate and attempt < cap:
                updates['_final_critic_attempt'] = attempt + 1
                updates['_final_critic_decision'] = 'regen'
                print(f"🔎 [Final Critic] Re-composing final video (attempt {attempt + 1}/{cap})")
            else:
                updates['_final_critic_decision'] = 'pass'
                if decision.reasons and not decision.passed:
                    print(f"🔎 [Final Critic] Cap reached ({attempt}/{cap}); accepting final video")
                elif decision.reasons:
                    print(f"✅ [Final Critic] Final video accepted (advisory: {decision.reasons[0]})")
                else:
                    print("✅ [Final Critic] Final video passed")
            return updates
        except Exception as e:
            print(f"⚠️ [Final Critic] Error (fail-safe pass): {e}")
            return {'_final_critic_decision': 'pass'}

    # ------------------------------------------------------------------
    # Build graph
    # ------------------------------------------------------------------
    graph_builder = StateGraph(WorkflowState)
    graph_builder.add_node('narrative_analysis',
                           wrap_node_with_dirty_check(node_narrative_analysis, 'narrative_analysis', narrative_analyzer))
    graph_builder.add_node('visual_generation',
                           wrap_node_with_dirty_check(node_visual_generation, 'visual_generation', image_generator))
    graph_builder.add_node('segmented_tts',
                           wrap_node_with_dirty_check(node_segmented_tts, 'segmented_tts', voiceover_generator))
    graph_builder.add_node('video_editing',
                           wrap_node_with_dirty_check(node_edit, 'video_editing', video_editor))
    graph_builder.add_node('final_critic',
                           wrap_node_with_dirty_check(node_final_critic, 'final_critic', None))

    graph_builder.add_edge(START, 'narrative_analysis')
    graph_builder.add_edge('narrative_analysis', 'visual_generation')
    graph_builder.add_edge('visual_generation', 'segmented_tts')
    graph_builder.add_edge('segmented_tts', 'video_editing')
    graph_builder.add_edge('video_editing', 'final_critic')

    def _final_critic_route(state: dict) -> str:
        return state.get('_final_critic_decision', 'pass')

    graph_builder.add_conditional_edges('final_critic', _final_critic_route, {
        'regen': 'video_editing',
        'pass': END,
    })

    if not compile_graph:
        return graph_builder

    checkpoint_db = os.path.join(task_path, 'checkpoints.sqlite')
    conn = sqlite3.connect(checkpoint_db, check_same_thread=False)
    checkpointer = SqliteSaver(conn)
    print(f"💾 Checkpoint database: {checkpoint_db}")
    app = graph_builder.compile(checkpointer=checkpointer)
    app._node_registry = node_registry
    app._task_path = task_path
    app._config_manager = config_manager
    return app, task_path, config_manager


# ============================================================================
# Dirty-flag persistence (parity with the story workflow)
# ============================================================================
def get_dirty_flags_path(task_path: str) -> str:
    """Return the on-disk path of the dirty-flags JSON for a task."""
    return os.path.join(task_path, 'dirty_flags.json')


def save_dirty_flags(task_path: str, dirty_flags: dict) -> None:
    """Persist (or clear) the dirty-flags JSON for a task."""
    dirty_file = get_dirty_flags_path(task_path)
    if not dirty_flags:
        if os.path.exists(dirty_file):
            os.remove(dirty_file)
        return
    with open(dirty_file, 'w', encoding='utf-8') as f:
        json.dump(dirty_flags, f, indent=2, ensure_ascii=False)


def load_dirty_flags(task_path: str) -> dict:
    """Load the dirty-flags JSON for a task, or ``{}`` when absent."""
    dirty_file = get_dirty_flags_path(task_path)
    if not os.path.exists(dirty_file):
        return {}
    try:
        with open(dirty_file, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


# ============================================================================
# Runner
# ============================================================================
def run_workflow(task_path: str = None, source_text: str = None,
                 workflow_config_path: str = None, language: str = None,
                 target_duration: int = 120):
    """Run the narrative video workflow (new task or checkpoint resume).

    Args:
        task_path: Task directory (auto-generated when omitted).
        source_text: The source article / analysis text (required for new tasks).
        workflow_config_path: Optional workflow config JSON path.
        language: Narration language (default Chinese via the planner).
        target_duration: Target total video duration in seconds.

    Returns:
        The final workflow state dict.
    """
    checkpoint_db = os.path.join(task_path, 'checkpoints.sqlite') if task_path else None
    is_resume_mode = bool(checkpoint_db and os.path.exists(checkpoint_db))

    app, actual_task_path, config_manager = build_app(
        task_path=task_path, workflow_config_path=workflow_config_path)

    # Persist the effective workflow config under the task directory.
    cfg_path = os.path.join(actual_task_path, 'workflow_config.json')
    try:
        if workflow_config_path and os.path.exists(workflow_config_path):
            with open(workflow_config_path, 'r', encoding='utf-8') as f:
                cfg = json.load(f) or {}
            with open(cfg_path, 'w', encoding='utf-8') as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
            config_manager.workflow_config = cfg
        elif not os.path.exists(cfg_path):
            template_path = os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                'config', 'narrative_workflow_config_template.json')
            default_cfg = {}
            if os.path.exists(template_path):
                with open(template_path, 'r', encoding='utf-8') as f:
                    default_cfg = json.load(f) or {}
            with open(cfg_path, 'w', encoding='utf-8') as f:
                json.dump(default_cfg, f, indent=2, ensure_ascii=False)
            config_manager.workflow_config = default_cfg
    except Exception as e:
        print(f"⚠️ Failed to ensure workflow_config.json: {e}")

    workflow_config = config_manager.workflow_config or {}
    cfg_target_duration = workflow_config.get('global_settings', {}).get('target_duration', target_duration)
    cfg_language = language or workflow_config.get('global_settings', {}).get('language') \
        or workflow_config.get('narrative_settings', {}).get('language')
    video_clip_duration = workflow_config.get('video_generation', {}).get('parameters', {}).get('duration', 6)

    thread_id = hashlib.md5(actual_task_path.encode()).hexdigest()[:16]
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 60}

    try:
        if is_resume_mode:
            print(f"♻️  Resuming narrative workflow from checkpoint: {actual_task_path}")
            state_updates = {
                'target_duration': cfg_target_duration,
                'video_duration_per_clip': video_clip_duration,
            }
            if source_text:
                state_updates['source_text'] = source_text
            if cfg_language:
                state_updates['language'] = cfg_language
            dirty_flags = load_dirty_flags(actual_task_path)
            if dirty_flags:
                state_updates['_dirty_flags'] = dirty_flags
            app.update_state(config, state_updates)
            final_state = app.invoke(None, config=config)
        else:
            if not source_text:
                raise ValueError("source_text is required for a new narrative task")
            print("🚀 Starting Narrative Video Workflow...")
            print(f"🌐 Language: {cfg_language or 'Chinese (default)'}")
            print(f"🎯 Target Duration: {cfg_target_duration}s")
            initial_state = {
                'source_text': source_text,
                'language': cfg_language,
                'target_duration': cfg_target_duration,
                'video_duration_per_clip': video_clip_duration,
                '_dirty_flags': {},
            }
            final_state = app.invoke(initial_state, config=config)
    except StopRequested as e:
        # Cooperative stop: exit cleanly WITHOUT writing __complete__ so the
        # task shows as stopped/continuable. The LangGraph checkpoint already
        # persisted progress up to the last completed node.
        print(f"🛑 Narrative workflow stopped by request: {e}")
        try:
            config_manager.save_records()
        except Exception:
            pass
        return None

    # Clean up dirty flags + write a completion marker.
    save_dirty_flags(actual_task_path, {})
    try:
        config_manager.save_records()
    except Exception:
        pass
    with open(os.path.join(actual_task_path, '__complete__'), 'w') as f:
        f.write('done')
    print(f"✅ Narrative Video Workflow completed. Results in: {actual_task_path}")
    return final_state


def list_tasks(base_dir: str = 'task_data') -> None:
    """Print narrative tasks found under ``base_dir``."""
    if not os.path.isdir(base_dir):
        print(f"No task directory: {base_dir}")
        return
    for name in sorted(os.listdir(base_dir)):
        if 'narrative' in name:
            print(f"  - {os.path.join(base_dir, name)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Narrative (Explainer) Video Workflow - LangGraph')
    parser.add_argument('--text', type=str, help='Source article / analysis text')
    parser.add_argument('--text-file', type=str, help='Path to a file containing the source text')
    parser.add_argument('--task-path', type=str, help='Task directory path')
    parser.add_argument('--config', type=str, help='Workflow config JSON path')
    parser.add_argument('--language', type=str, default='Chinese', help='Narration language (default Chinese)')
    parser.add_argument('--target-duration', type=int, default=120,
                        help='Target video duration in seconds')
    parser.add_argument('--list-tasks', action='store_true', help='List narrative tasks')

    args = parser.parse_args()

    if args.list_tasks:
        list_tasks()
    else:
        text = args.text
        if args.text_file and os.path.exists(args.text_file):
            with open(args.text_file, 'r', encoding='utf-8') as f:
                text = f.read().strip()
            print(f"📖 Loaded source text from file: {args.text_file}")

        if not text and not args.task_path:
            parser.print_help()
        else:
            run_workflow(
                task_path=args.task_path,
                source_text=text,
                workflow_config_path=args.config,
                language=args.language,
                target_duration=args.target_duration,
            )
