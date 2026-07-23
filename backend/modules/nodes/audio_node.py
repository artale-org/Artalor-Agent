# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

# modules/nodes/audio_node.py
import os
import sys
from modules.nodes.base_node import BaseNode, ToolNode, GenModelNode

# Add tools path for audio utilities
sys.path.append(os.path.join(os.path.dirname(__file__), '../../../modules'))
from modules.tools.audio_gen import (
    replicate_tts,
    replicate_bgm,
    mux_video_with_audio_segments,
    ken_burns_clip,
    map_transition_style,
)


class VoiceoverNode(GenModelNode):
    """Voiceover generation node using Replicate TTS"""

    def __init__(self, name: str, task_path: str):
        super().__init__(name, task_path)
        self.default_model = 'coqui/xtts-v2'
        self.voice = None
        self.output_dir = os.path.join(task_path, 'audios')
        os.makedirs(self.output_dir, exist_ok=True)
        
    def configure(self, default_model=None, voice=None):
        if default_model:
            self.default_model = default_model
        if voice:
            self.voice = voice

    def get_category(self) -> str:
        return "tts"

    def run(self, inputs: dict):
        # Extract monologue text from various possible keys
        voice_text = (inputs.get('ad_monologue_text') or 
                     inputs.get('monologue_text') or 
                     inputs.get('hook', '') + ' ' + inputs.get('main_content', '') + ' ' + inputs.get('call_to_action', ''))
        
        if not voice_text or not voice_text.strip():
            print("⚠️ [VoiceoverNode] No text found for voiceover generation")
            return {'voiceover_path': None}

        # Generate output path
        intended_path = os.path.join(self.output_dir, 'voiceover.mp3')
        voiceover_path = self.prepare_output_path(intended_path)
        
        # Check if should use cached file
        if self.should_use_cache(voiceover_path):
            self.log_cache_status(voiceover_path, True)
            return {'voiceover_path': voiceover_path}
        
        self.log_cache_status(voiceover_path, False)
        
        try:
            # Get effective parameters
            overrides = inputs.get(self.name, {}) if isinstance(inputs.get(self.name), dict) else {}
            model_params = self.get_model_parameters(asset_path=voiceover_path, overrides=overrides)
            current_model = model_params.get('model', self.default_model)
            
            print(f"🎤 [VoiceoverNode] Generating voiceover with model: {current_model}")
            print(f"🎤 [VoiceoverNode] Text: {voice_text[:100]}...")
            
            # Extract voice if provided in params
            voice = model_params.get('voice_id') or model_params.get('voice') or self.voice
            speed = model_params.get('speed')
            print(
                f"🎛️ [VoiceoverNode] Effective TTS params: "
                f"voice_id={model_params.get('voice_id') or voice}, "
                f"language_boost={model_params.get('language_boost')}, "
                f"emotion={model_params.get('emotion')}"
            )
            
            # Save config BEFORE generation so it exists even if generation fails
            metadata_to_save = {
                'model': current_model,
                'voice': voice,
                'voice_id': model_params.get('voice_id') or voice,
                'speed': speed,
                'text': voice_text.strip(),
                **model_params
            }
            self.save_asset_metadata(voiceover_path, metadata_to_save)
            tts_call_params = {
                k: v for k, v in model_params.items()
                if k not in {'model', 'text', 'voice'}
            }
            
            result_path = replicate_tts(
                text=voice_text.strip(),
                voice=voice,
                model=current_model,
                output_dir=self.output_dir,
                **tts_call_params,
            )
            
            # Rename to consistent filename for caching
            if result_path and os.path.exists(result_path):
                os.rename(result_path, voiceover_path)
                
                print(f"✅ [VoiceoverNode] Voiceover generated: {voiceover_path}")
                self.update_data_version(['voiceover'], voiceover_path)
                
                return {'voiceover_path': voiceover_path}
            else:
                print(f"❌ [VoiceoverNode] Generation failed")
                return {'voiceover_path': None}
            
        except Exception as e:
            print(f"❌ [VoiceoverNode] Failed: {str(e)}")
            return {'voiceover_path': None}
    
    def get_output_fields(self) -> list:
        """Declare node output fields (field names in state)"""
        return ['voiceover_path']


class BGMNode(GenModelNode):
    """Background music generation node using Replicate"""

    def __init__(self, name: str, task_path: str):
        super().__init__(name, task_path)
        self.default_model = 'meta/musicgen-large'
        self.default_duration = 20.0
        self.output_dir = os.path.join(task_path, 'audios')
        os.makedirs(self.output_dir, exist_ok=True)
        
    def configure(self, default_model=None, default_duration=None):
        if default_model:
            self.default_model = default_model
        if default_duration:
            self.default_duration = default_duration

    def get_category(self) -> str:
        return "bgm"

    def run(self, inputs: dict):
        # Build BGM prompt from mood and style
        mood = inputs.get('mood_keywords', 'energetic')
        style = inputs.get('visual_style', 'modern')
        
        bgm_prompt = f"Background music for an advertisement. Mood: {mood}. Style: {style}, cinematic, clean mix."
        
        # Calculate BGM duration based on total video duration
        bgm_duration = self.default_duration  # fallback default
        video_durations = inputs.get('video_durations', [])
        if video_durations:
            try:
                total_video_duration = sum(float(d) for d in video_durations if d is not None)
                if total_video_duration > 0:
                    bgm_duration = total_video_duration
                    print(f"🎵 [BGMNode] Using total video duration: {bgm_duration:.1f}s")
            except Exception as e:
                print(f"⚠️  [BGMNode] Failed to calculate video duration, using default: {e}")
        
        # Generate output path
        intended_path = os.path.join(self.output_dir, 'bgm.mp3')
        bgm_path = self.prepare_output_path(intended_path)
        
        # Check if should use cached file
        if self.should_use_cache(bgm_path):
            self.log_cache_status(bgm_path, True)
            return {'bgm_path': bgm_path}
        
        self.log_cache_status(bgm_path, False)
        
        try:
            # Get effective parameters
            overrides = inputs.get(self.name, {}) if isinstance(inputs.get(self.name), dict) else {}
            model_params = self.get_model_parameters(asset_path=bgm_path, overrides=overrides)
            current_model = model_params.get('model', self.default_model)
            current_duration = model_params.get('duration', bgm_duration)
            
            print(f"🎵 [BGMNode] Generating BGM with model: {current_model}")
            print(f"🎵 [BGMNode] Prompt: {bgm_prompt}")
            print(f"🎵 [BGMNode] Duration: {current_duration:.1f}s")
            
            # Save config BEFORE generation so it exists even if generation fails
            metadata_to_save = {
                'model': current_model,
                'prompt': bgm_prompt,
                'duration': current_duration,
                **model_params
            }
            self.save_asset_metadata(bgm_path, metadata_to_save)
            
            result_path = replicate_bgm(
                prompt=bgm_prompt,
                duration_s=current_duration,
                model=current_model,
                output_dir=self.output_dir
            )
            
            # Rename to consistent filename for caching
            if result_path and os.path.exists(result_path):
                os.rename(result_path, bgm_path)
                
                # Update data version
                self.update_data_version(['bgm'], bgm_path)
                
                print(f"✅ [BGMNode] BGM generated: {bgm_path}")
                return {'bgm_path': bgm_path}
            else:
                print(f"❌ [BGMNode] Generation failed")
                return {'bgm_path': None}
            
        except Exception as e:
            print(f"❌ [BGMNode] Failed: {str(e)}")
            return {'bgm_path': None}
    
    def get_output_fields(self) -> list:
        """Declare node output fields (field names in state)"""
        return ['bgm_path']


class VideoEditNode(ToolNode):
    """Video editing node to mux video + voiceover + BGM"""

    def __init__(self, name: str, task_path: str):
        super().__init__(name, task_path)
        self.output_dir = os.path.join(task_path, 'final_videos')
        os.makedirs(self.output_dir, exist_ok=True)
        # Default tool parameters (can be overridden by apply_parameters)
        self.video_volume = 0.35
        self.video_volumes = None  # Per-segment volumes (if set, overrides video_volume)
        self.narration_volume = 0.60
        self.bgm_volume = 0.90
        self.normalize = True
        self.fade_duration = 0.5
        # V3 editor enhancements
        self.transition_duration = 0.4  # crossfade between clips (None -> use fade_duration)
        self.subtitle_enable = True     # burn narration text as bottom captions (default ON)
        self.subtitle_font = None       # optional explicit TrueType font path
        self.subtitle_font_size = None  # None -> auto-derive from video height
        self.subtitle_scale = 0.5       # multiplier on the (auto/explicit) size (~half = full text fits)
        self.subtitle_bottom_margin = 0.03  # bottom margin as a fraction of frame height (lower = closer to bottom)
        self.subtitle_mode = 'static'   # 'static' | 'scroll' (bottom right->left ticker)
        # E1 editor enhancements (professional-ad features)
        self.transition_style = None    # global override style (dissolve/slide/zoom/fadeblack/cut); None -> per-frame from storyboard
        self.ken_burns_enable = True    # synthesize pan/zoom clips for missing/failed segment videos
        self.ken_burns_zoom = 0.12      # fractional zoom for Ken Burns fallback clips
        self.intro_card_enable = False  # prepend an intro title/hook card
        self.outro_card_enable = True   # append an outro brand + CTA card
        self.card_duration = 2.2        # intro/outro card length (seconds)
        
    def configure(self, output_dir=None):
        if output_dir:
            self.output_dir = output_dir
            os.makedirs(self.output_dir, exist_ok=True)

    def run(self, inputs: dict):
        # Apply runtime parameters from state if provided
        try:
            prm = inputs.get('_node_runtime_params', {}).get('edit', {}).get('parameters', {})
            if prm:
                print(f"🧩 [VideoEditNode] Applying parameters: {prm}")
            self.apply_parameters(prm)
        except Exception as e:
            print(f"⚠️ [VideoEditNode] Failed to apply runtime parameters: {e}")
        # Get input paths
        videos = inputs.get('generated_videos', [])
        
        # Get segmented voiceover paths (new approach)
        segmented_voiceover_paths = []
        if 'segmented_voiceover_generation' in inputs and inputs['segmented_voiceover_generation']:
            segmented_voiceover_paths = inputs['segmented_voiceover_generation'].get('segmented_voiceover_paths', [])
        elif 'segmented_voiceover_paths' in inputs:
            segmented_voiceover_paths = inputs['segmented_voiceover_paths']

        voiceover_path = inputs.get('voiceover_path')
        
        # Get BGM path from various possible sources  
        bgm_path = None
        if 'bgm_generation' in inputs and inputs['bgm_generation']:
            bgm_path = inputs['bgm_generation'].get('bgm_path')
            print(f"🎵 [VideoEditNode] Found BGM from bgm_generation: {bgm_path}")
        elif 'bgm_path' in inputs:
            bgm_path = inputs['bgm_path']
            print(f"🎵 [VideoEditNode] Found BGM from direct path: {bgm_path}")
        
        if not videos:
            print("⚠️ [VideoEditNode] No videos found for editing")
            return {'final_video': None}

        # Collect per-segment subtitle text (only used when subtitle_enable is on).
        # Fail-safe: any issue here just yields no captions, never blocks editing.
        subtitle_texts = self._collect_subtitle_texts(inputs, len(videos)) if self.subtitle_enable else None

        print(f"✂️ [VideoEditNode] Processing {len(videos)} video segments")
        print(f"✂️ [VideoEditNode] Segmented voiceovers: {len(segmented_voiceover_paths)} segments")
        print(f"✂️ [VideoEditNode] Full voiceover: {voiceover_path}")
        print(f"✂️ [VideoEditNode] BGM: {bgm_path}")
        if self.subtitle_enable:
            n_caps = len([t for t in (subtitle_texts or []) if t and str(t).strip()])
            print(f"📝 [VideoEditNode] Subtitles enabled: {n_caps} caption(s) collected")
        
        # Ken Burns fallback: for any segment whose rendered video is missing/failed
        # but whose first/last frame image exists, synthesize a slow pan/zoom clip so
        # the timeline keeps motion instead of a frozen/absent frame. Fail-safe: any
        # issue leaves the original path untouched.
        temp_kb_paths = []  # throwaway synthesized clips to clean up after mux
        if self.ken_burns_enable:
            try:
                videos = self._apply_ken_burns_fallback(videos, inputs, temp_kb_paths)
            except Exception as e:
                print(f"⚠️ [VideoEditNode] Ken Burns fallback failed (continuing): {e}")

        # Build per-segment transition styles from storyboard frames (+ optional
        # global override) and intro/outro card specs from product + CTA.
        transition_styles = self._build_transition_styles(inputs, len(videos))
        intro_card = self._build_intro_card(inputs) if self.intro_card_enable else None
        outro_card = self._build_outro_card(inputs) if self.outro_card_enable else None
        if transition_styles:
            print(f"🎞️ [VideoEditNode] Transition styles: {transition_styles}")

        # Generate output path for the final concatenated video
        intended_path = os.path.join(self.output_dir, "final_complete_video.mp4")
        output_path = self.prepare_output_path(intended_path)
        
        # Check if should use cached file
        if self.should_use_cache(output_path):
            self.log_cache_status(output_path, True)
            return {'final_video': output_path}
        
        self.log_cache_status(output_path, False)
        
        try:
            print(f"✂️ [VideoEditNode] Creating complete video from segments...")
            
            # Prepare video_volumes parameter
            # If video_volumes is set and is a list, use it; otherwise use video_volume for all
            volumes_param = {}
            if self.video_volumes and isinstance(self.video_volumes, list):
                volumes_param['video_volumes'] = self.video_volumes
                print(f"🔊 [VideoEditNode] Using per-segment volumes: {self.video_volumes}")
            else:
                volumes_param['video_volume'] = self.video_volume
                print(f"🔊 [VideoEditNode] Using global volume: {self.video_volume}")
            
            final_path = mux_video_with_audio_segments(
                video_paths=videos,
                narration_paths=segmented_voiceover_paths,
                full_narration_path=voiceover_path,
                bgm_path=bgm_path,
                output_path=output_path,
                **volumes_param,
                narration_volume=self.narration_volume,
                bgm_volume=self.bgm_volume,
                normalize=self.normalize,
                fade_duration=self.fade_duration,
                transition_duration=self.transition_duration,
                subtitle_enable=self.subtitle_enable,
                subtitle_texts=subtitle_texts,
                subtitle_font=self.subtitle_font,
                subtitle_font_size=self.subtitle_font_size,
                subtitle_scale=self.subtitle_scale,
                subtitle_bottom_margin=self.subtitle_bottom_margin,
                subtitle_mode=self.subtitle_mode,
                transition_styles=transition_styles,
                intro_card=intro_card,
                outro_card=outro_card,
                card_duration=self.card_duration,
            )
            
            # Save metadata
            metadata_to_save = {
                'video_volume': self.video_volume,
                'video_volumes': self.video_volumes,
                'narration_volume': self.narration_volume,
                'bgm_volume': self.bgm_volume,
                'normalize': self.normalize,
                'fade_duration': self.fade_duration,
                'transition_duration': self.transition_duration,
                'subtitle_enable': self.subtitle_enable,
                'subtitle_font': self.subtitle_font,
                'subtitle_font_size': self.subtitle_font_size,
                'subtitle_scale': self.subtitle_scale,
                'subtitle_bottom_margin': self.subtitle_bottom_margin,
                'subtitle_mode': self.subtitle_mode,
                'subtitle_texts': subtitle_texts,
                'transition_style': self.transition_style,
                'transition_styles': transition_styles,
                'ken_burns_enable': self.ken_burns_enable,
                'ken_burns_fallback_count': len(temp_kb_paths),
                'intro_card_enable': self.intro_card_enable,
                'outro_card_enable': self.outro_card_enable,
                'card_duration': self.card_duration,
                'bgm_path': bgm_path,
                'voiceover_path': voiceover_path,
                'segments_count': len(segmented_voiceover_paths),
                'videos_count': len(videos)
            }
            self.save_asset_metadata(final_path, metadata_to_save)
            
            # Update data version
            self.update_data_version(['final_video'], final_path)
            
            print(f"✅ [VideoEditNode] Created final complete video: {final_path}")
            return {'final_video': final_path}
            
        except Exception as e:
            print(f"❌ [VideoEditNode] Failed to create complete video: {str(e)}")
            raise Exception(f"Video editing failed: {str(e)}")
        finally:
            # Clean up any throwaway Ken Burns clips synthesized for this render.
            for _p in temp_kb_paths:
                try:
                    if _p and os.path.exists(_p):
                        os.remove(_p)
                except Exception:
                    pass
    
    def get_output_fields(self) -> list:
        """Declare node output fields (field names in state)"""
        return ['final_video']

    def _collect_subtitle_texts(self, inputs: dict, num_videos: int) -> list:
        """Collect per-segment caption text aligned with the video segments.

        Sources the narration text that the segmented monologue planner produced
        (each segment carries ``segment_text``). Falls back to the single full
        monologue text on segment 0 when no per-segment data exists. Always
        returns a list of length ``num_videos`` (padded with empty strings), so a
        missing caption simply shows nothing for that clip. This never raises —
        subtitles are a best-effort enhancement.
        """
        texts = [""] * max(0, num_videos)
        try:
            segments = inputs.get('segments')
            if not segments:
                smono = inputs.get('segmented_monologue_design')
                if isinstance(smono, dict):
                    segments = smono.get('segments')
            if segments and isinstance(segments, list):
                for i, seg in enumerate(segments):
                    if i >= num_videos:
                        break
                    if isinstance(seg, dict):
                        txt = seg.get('segment_text') or seg.get('text') or seg.get('content') or ""
                    else:
                        txt = str(seg)
                    texts[i] = str(txt).strip()
            else:
                # Fallback: use the single full monologue for the first segment.
                full = (inputs.get('ad_monologue_text') or inputs.get('monologue_text') or "")
                if full and num_videos > 0:
                    texts[0] = str(full).strip()
        except Exception as e:
            print(f"⚠️ [VideoEditNode] Failed to collect subtitle texts: {e}")
        return texts

    # ---- E1 editor helpers (Ken Burns fallback, transitions, CTA cards) ----
    def _get_storyboard_frames(self, inputs: dict) -> list:
        """Return the storyboard frame dicts from state, or ``[]`` if absent.

        Reads ``storyboard_design.storyboard_frames`` (or a top-level
        ``storyboard_frames``). Never raises — a missing storyboard just yields
        no per-frame metadata and callers fall back to sensible defaults.
        """
        try:
            sb = inputs.get('storyboard_design')
            frames = None
            if isinstance(sb, dict):
                frames = sb.get('storyboard_frames')
            if not frames:
                frames = inputs.get('storyboard_frames')
            if isinstance(frames, list):
                return frames
        except Exception as e:
            print(f"⚠️ [VideoEditNode] Could not read storyboard frames: {e}")
        return []

    def _build_transition_styles(self, inputs: dict, num_videos: int) -> list:
        """Build a per-segment transition-style list aligned with the videos.

        A global ``self.transition_style`` override wins for every boundary.
        Otherwise each frame's free-text ``transition`` is mapped to a style via
        :func:`map_transition_style` (default ``dissolve``). Index 0 is ignored by
        the mux (nothing precedes the first clip) but kept for alignment.

        Returns a list of length ``num_videos`` (or ``None`` when there is nothing
        useful to say, so the mux keeps the exact V3 crossfade behaviour).
        """
        if num_videos <= 0:
            return None
        override = None
        if self.transition_style:
            override = map_transition_style(str(self.transition_style), default="dissolve")
        frames = self._get_storyboard_frames(inputs)
        styles = []
        for i in range(num_videos):
            if override:
                styles.append(override)
                continue
            ttext = None
            if i < len(frames) and isinstance(frames[i], dict):
                ttext = frames[i].get('transition')
            styles.append(map_transition_style(ttext, default="dissolve"))
        # If nothing differs from the default crossfade, return None so the mux
        # takes the proven V3 path (backward compatible).
        if not override and all(s == "dissolve" for s in styles):
            return None
        return styles

    def _apply_ken_burns_fallback(self, videos: list, inputs: dict, temp_paths: list) -> list:
        """Replace missing/failed segment videos with synthesized Ken Burns clips.

        For each entry in ``videos`` that is falsy or points to a nonexistent file,
        look for that segment's first/last-frame image under the sibling
        ``sub_video_<i>`` directory (or storyboard image descriptions are ignored —
        only real image files are used). When found, synthesize a slow pan/zoom
        clip (:func:`ken_burns_clip`), write it to a temp mp4, and substitute the
        path so the timeline keeps motion instead of an absent frame.

        Fail-safe: any error leaves the original entry untouched; synthesized temp
        files are tracked in ``temp_paths`` for the caller to clean up.
        """
        if not videos:
            return videos
        # Determine a target size from the first valid rendered video (keeps KB
        # clips dimensionally consistent with real footage).
        target_size = self._probe_video_size(videos)
        frames = self._get_storyboard_frames(inputs)
        out = list(videos)
        for i, vp in enumerate(out):
            if vp and isinstance(vp, str) and os.path.exists(vp):
                continue  # rendered clip present -> nothing to do
            img = self._find_segment_image(videos, i)
            if not img:
                print(f"🎥 [VideoEditNode] Segment {i}: no image for Ken Burns fallback, leaving as-is")
                continue
            dur = self._frame_duration(frames, i, default=3.0)
            try:
                import tempfile

                clip = ken_burns_clip(
                    img, dur, target_size=target_size,
                    zoom=self.ken_burns_zoom, direction="auto", seed=i, fps=24,
                )
                if clip is None:
                    continue
                fd, tmp = tempfile.mkstemp(prefix=f"kb_seg{i}_", suffix=".mp4", dir=self.output_dir)
                os.close(fd)
                # KenBurns is a pan/zoom over a still. Encoding is not the main
                # cost (moviepy frame synthesis dominates), so use a moderate
                # fast preset that keeps file size sane (ultrafast bloats the
                # bitrate ~8x) plus multithreading. Env-overridable.
                _kb_preset = os.environ.get("ARTALOR_KENBURNS_PRESET", "veryfast")
                _kb_threads = int(os.environ.get("ARTALOR_KENBURNS_THREADS", str(min(16, os.cpu_count() or 4))))
                clip.write_videofile(
                    tmp, fps=24, codec="libx264", audio=False, logger=None,
                    preset=_kb_preset, threads=_kb_threads,
                    ffmpeg_params=["-crf", "26", "-pix_fmt", "yuv420p"],
                )
                try:
                    clip.close()
                except Exception:
                    pass
                out[i] = tmp
                temp_paths.append(tmp)
                print(f"🎥 [VideoEditNode] Segment {i}: synthesized Ken Burns clip from {os.path.basename(img)}")
            except Exception as e:
                print(f"⚠️ [VideoEditNode] Ken Burns synth failed for segment {i} (leaving as-is): {e}")
        return out

    def _probe_video_size(self, videos: list) -> tuple:
        """Return ``(w, h)`` of the first openable rendered video, else a 16:9 default."""
        for vp in videos:
            if vp and isinstance(vp, str) and os.path.exists(vp):
                try:
                    from moviepy import VideoFileClip

                    vc = VideoFileClip(vp)
                    size = (int(vc.size[0]), int(vc.size[1]))
                    vc.close()
                    return size
                except Exception:
                    continue
        return (1280, 720)

    def _find_segment_image(self, videos: list, index: int):
        """Locate a still image for segment ``index`` (first frame preferred).

        Looks in the ``sub_video_<index>`` directory that sits alongside the
        rendered clips (the pipeline writes ``image_first_v1.png`` /
        ``image_last_v1.png`` there). Returns an absolute path or ``None``.
        """
        # Try to anchor on a sibling sub_video_<index> directory under the task.
        candidates = []
        try:
            base = None
            for vp in videos:
                if vp and isinstance(vp, str):
                    # .../sub_video_k/video_v1.mp4 -> task root
                    parent = os.path.dirname(os.path.dirname(os.path.abspath(vp)))
                    if os.path.isdir(parent):
                        base = parent
                        break
            if not base:
                tp = getattr(self, "task_path", None)
                if tp and os.path.isdir(tp):
                    base = os.path.abspath(tp)
            if base:
                subdir = os.path.join(base, f"sub_video_{index}")
                for name in ("image_first_v1.png", "image_last_v1.png",
                             "image_first.png", "image_last.png"):
                    candidates.append(os.path.join(subdir, name))
        except Exception:
            pass
        for c in candidates:
            try:
                if c and os.path.exists(c):
                    return c
            except Exception:
                continue
        return None

    def _frame_duration(self, frames: list, index: int, default: float = 3.0) -> float:
        """Parse a segment duration (seconds) from storyboard frame metadata.

        Frames carry ``duration`` like ``"3.0s"``; timing notes elsewhere use
        ranges. This extracts the leading float, falling back to ``default``.
        """
        try:
            if index < len(frames) and isinstance(frames[index], dict):
                raw = frames[index].get('duration')
                if raw is not None:
                    import re

                    m = re.search(r"(\d+(?:\.\d+)?)", str(raw))
                    if m:
                        val = float(m.group(1))
                        # Upper bound is generous for narrative segments, whose
                        # stills hold for a whole spoken passage (tens of
                        # seconds), not just short ad/story clips.
                        if 0.3 <= val <= 600.0:
                            return val
        except Exception:
            pass
        return default

    def _clean_card_text(self, text: str) -> str:
        """Tidy free-text for on-card display.

        Strips surrounding straight/smart quotes, collapses whitespace, and drops
        bracketed placeholders like ``[Brand Website]`` that planners sometimes
        leave in the CTA. Never raises; returns a display-ready string.
        """
        try:
            import re

            s = str(text or "").strip()
            # Remove matched wrapping quotes.
            if len(s) >= 2 and s[0] in "\"'“”‘’" and s[-1] in "\"'“”‘’":
                s = s[1:-1].strip()
            # Drop bracketed placeholders and tidy leftover punctuation/space.
            s = re.sub(r"\[[^\]]*\]", "", s)
            s = re.sub(r"\s{2,}", " ", s).strip(" .,-")
            return s
        except Exception:
            return str(text or "").strip()

    def _extract_cta(self, inputs: dict) -> str:
        """Extract the ad call-to-action string from state (various key names)."""
        for key in ('ad_cta', 'call_to_action', 'cta'):
            v = inputs.get(key)
            if v and str(v).strip():
                return str(v).strip()
        # Nested under a script/monologue dict.
        for parent in ('script_writing', 'ad_monologue', 'segmented_monologue_design'):
            p = inputs.get(parent)
            if isinstance(p, dict):
                for key in ('ad_cta', 'call_to_action', 'cta'):
                    v = p.get(key)
                    if v and str(v).strip():
                        return str(v).strip()
        return ""

    def _product_name(self, inputs: dict) -> str:
        """Best-effort product/brand display name for card headings."""
        pa = inputs.get('product_analysis')
        if isinstance(pa, dict):
            for key in ('product_name', 'brand_name', 'brand', 'product_category', 'analyzed_category'):
                v = pa.get(key)
                if v and str(v).strip():
                    return str(v).strip()
        for key in ('product_name', 'brand', 'ad_hook', 'hook'):
            v = inputs.get(key)
            if v and str(v).strip():
                return str(v).strip()
        return "Discover More"

    def _brand_bg_color(self, inputs: dict) -> tuple:
        """Pick a dark, on-brand background color from the product color palette."""
        default = (12, 18, 28)
        try:
            pa = inputs.get('product_analysis')
            palette = None
            if isinstance(pa, dict):
                palette = pa.get('color_palette') or pa.get('colors')
            if isinstance(palette, list) and palette:
                named = {
                    'blue': (10, 26, 48), 'black': (10, 10, 12), 'white': (24, 28, 34),
                    'green': (10, 34, 24), 'red': (40, 12, 16), 'purple': (26, 14, 40),
                    'pink': (44, 18, 34), 'orange': (40, 22, 10), 'gold': (36, 28, 10),
                    'yellow': (38, 32, 10), 'gray': (22, 24, 28), 'grey': (22, 24, 28),
                    'brown': (30, 20, 12), 'teal': (8, 32, 34),
                }
                for c in palette:
                    key = str(c).strip().lower()
                    if key in named:
                        return named[key]
        except Exception:
            pass
        return default

    def _build_intro_card(self, inputs: dict) -> dict:
        """Build an intro card spec (product name / hook) or ``None`` if empty."""
        try:
            title = self._product_name(inputs)
            hook = ""
            for key in ('ad_hook', 'hook'):
                v = inputs.get(key)
                if v and str(v).strip():
                    hook = self._clean_card_text(v)
                    break
            if not title and not hook:
                return None
            return {
                'title': self._clean_card_text(title),
                'subtitle': hook,
                'bg_color': self._brand_bg_color(inputs),
                'accent_color': (200, 220, 255),
            }
        except Exception as e:
            print(f"⚠️ [VideoEditNode] Failed to build intro card (skipping): {e}")
            return None

    def _build_outro_card(self, inputs: dict) -> dict:
        """Build an outro card spec (brand + CTA + hero logo) or ``None`` if empty.

        Sources the brand/product name and the call-to-action from state; uses the
        first-frame product image of the last segment as an optional hero/logo.
        """
        try:
            title = self._product_name(inputs)
            cta = self._extract_cta(inputs)
            if not title and not cta:
                return None
            # Hero/logo: first available first-frame product image.
            videos = inputs.get('generated_videos', []) or []
            logo = None
            for i in range(len(videos)):
                img = self._find_segment_image(videos, i)
                if img:
                    logo = img
                    break
            return {
                'title': self._clean_card_text(title),
                'subtitle': self._clean_card_text(cta),
                'logo_path': logo,
                'bg_color': self._brand_bg_color(inputs),
                'accent_color': (200, 220, 255),
            }
        except Exception as e:
            print(f"⚠️ [VideoEditNode] Failed to build outro card (skipping): {e}")
            return None

    # ---- ToolNode interface ----
    def get_input_schema(self) -> dict:
        return {
            'generated_videos': {'type': 'list[string]', 'required': True, 'description': 'Generated video file path list'},
            'segmented_voiceover_paths': {'type': 'list[string]', 'required': False, 'description': 'Segmented voiceover audio path list'},
            'segmented_voiceover_generation': {'type': 'dict', 'required': False, 'description': 'Segmented voiceover generation result (alternative to segmented_voiceover_paths)'},
            'voiceover_path': {'type': 'string', 'required': False, 'description': 'Single full-track voiceover path'},
            'bgm_path': {'type': 'string', 'required': False, 'description': 'Background music file path'},
            'bgm_generation': {'type': 'dict', 'required': False, 'description': 'BGM generation result (alternative to bgm_path)'},
            'segments': {'type': 'list[dict]', 'required': False, 'description': 'Segmented monologue segments (each with segment_text); source for burned-in subtitles'},
            'segmented_monologue_design': {'type': 'dict', 'required': False, 'description': 'Segmented monologue design (alternative subtitle text source)'},
            'storyboard_design': {'type': 'dict', 'required': False, 'description': 'Storyboard design (frames carry per-frame transition + camera_movement + duration; source for transition styles and Ken Burns durations)'},
            'product_analysis': {'type': 'dict', 'required': False, 'description': 'Product/brand analysis (product_category, color_palette, etc.); source for intro/outro card content'},
            'ad_cta': {'type': 'string', 'required': False, 'description': 'Ad call-to-action text for the outro card (also read from call_to_action/cta)'}
        }

    def get_parameter_schema(self) -> dict:
        return {
            'video_volume': {'type': 'float', 'default': 0.35, 'range': [0.0, 2.0], 'description': 'Global video audio volume (used if video_volumes not set)'},
            'video_volumes': {'type': 'list[float]', 'default': None, 'description': 'Per-segment video volumes (overrides video_volume if provided)'},
            'narration_volume': {'type': 'float', 'default': 0.60, 'range': [0.0, 2.0], 'description': 'Narration audio volume'},
            'bgm_volume': {'type': 'float', 'default': 0.90, 'range': [0.0, 2.0], 'description': 'Background music volume'},
            'normalize': {'type': 'boolean', 'default': True, 'description': 'Normalize all audio tracks'},
            'fade_duration': {'type': 'float', 'default': 0.5, 'range': [0.0, 5.0], 'description': 'BGM fade in/out duration (seconds)'},
            'transition_duration': {'type': 'float', 'default': 0.4, 'range': [0.0, 2.0], 'description': 'Crossfade duration between clips (seconds); 0 disables transitions'},
            'subtitle_enable': {'type': 'boolean', 'default': True, 'description': 'Burn narration text as bottom captions (default ON; set false to disable)'},
            'subtitle_font': {'type': 'string', 'default': None, 'description': 'Optional explicit TrueType font path for captions'},
            'subtitle_font_size': {'type': 'integer', 'default': None, 'description': 'Caption font size (auto-derived from video height if unset)'},
            'subtitle_scale': {'type': 'float', 'default': 0.5, 'range': [0.1, 4.0], 'description': 'Multiplier on the (auto/explicit) caption font size; 0.5 = half size so long lines fully fit'},
            'subtitle_bottom_margin': {'type': 'float', 'default': 0.03, 'range': [0.0, 0.45], 'description': 'Caption bottom margin as a fraction of frame height (smaller = text sits lower/closer to bottom)'},
            'subtitle_mode': {'type': 'string', 'default': 'static', 'description': "Caption mode: 'static' (bottom multi-line block) or 'scroll' (bottom right->left news-ticker marquee)"},
            'transition_style': {'type': 'string', 'default': None, 'description': 'Global transition-style override (dissolve/slide/zoom/fadeblack/cut); None -> map per-frame storyboard transition'},
            'ken_burns_enable': {'type': 'boolean', 'default': True, 'description': 'Synthesize a pan/zoom clip from a segment first/last frame image when its rendered video is missing/failed'},
            'ken_burns_zoom': {'type': 'float', 'default': 0.12, 'range': [0.02, 0.4], 'description': 'Fractional zoom for Ken Burns fallback clips'},
            'intro_card_enable': {'type': 'boolean', 'default': False, 'description': 'Prepend an intro title/hook card (product name + hook)'},
            'outro_card_enable': {'type': 'boolean', 'default': True, 'description': 'Append an outro brand + CTA card (with product hero image)'},
            'card_duration': {'type': 'float', 'default': 2.2, 'range': [0.6, 6.0], 'description': 'Intro/outro card length (seconds)'}
        }

    def apply_parameters(self, params: dict):
        if not isinstance(params, dict):
            return
        self.video_volume = float(params.get('video_volume', self.video_volume))
        
        # Handle video_volumes (can be list or None)
        if 'video_volumes' in params:
            vv = params['video_volumes']
            if vv is None:
                self.video_volumes = None
            elif isinstance(vv, list):
                self.video_volumes = [float(v) for v in vv]
            else:
                print(f"⚠️ [VideoEditNode] Invalid video_volumes type: {type(vv)}, ignoring")
        
        self.narration_volume = float(params.get('narration_volume', self.narration_volume))
        self.bgm_volume = float(params.get('bgm_volume', self.bgm_volume))
        self.normalize = bool(params.get('normalize', self.normalize))
        self.fade_duration = float(params.get('fade_duration', self.fade_duration))

        # V3 editor enhancements
        if 'transition_duration' in params and params['transition_duration'] is not None:
            try:
                self.transition_duration = float(params['transition_duration'])
            except (TypeError, ValueError):
                print(f"⚠️ [VideoEditNode] Invalid transition_duration: {params['transition_duration']}, ignoring")
        self.subtitle_enable = bool(params.get('subtitle_enable', self.subtitle_enable))
        if 'subtitle_font' in params:
            sf = params['subtitle_font']
            self.subtitle_font = str(sf) if sf else None
        if 'subtitle_font_size' in params:
            sfs = params['subtitle_font_size']
            if sfs is None:
                self.subtitle_font_size = None
            else:
                try:
                    self.subtitle_font_size = int(sfs)
                except (TypeError, ValueError):
                    print(f"⚠️ [VideoEditNode] Invalid subtitle_font_size: {sfs}, ignoring")
        if 'subtitle_scale' in params and params['subtitle_scale'] is not None:
            try:
                self.subtitle_scale = float(params['subtitle_scale'])
            except (TypeError, ValueError):
                print(f"⚠️ [VideoEditNode] Invalid subtitle_scale: {params['subtitle_scale']}, ignoring")
        if 'subtitle_bottom_margin' in params and params['subtitle_bottom_margin'] is not None:
            try:
                self.subtitle_bottom_margin = float(params['subtitle_bottom_margin'])
            except (TypeError, ValueError):
                print(f"⚠️ [VideoEditNode] Invalid subtitle_bottom_margin: {params['subtitle_bottom_margin']}, ignoring")
        if 'subtitle_mode' in params and params['subtitle_mode']:
            sm = str(params['subtitle_mode']).strip().lower()
            if sm in ('static', 'scroll'):
                self.subtitle_mode = sm
            else:
                print(f"⚠️ [VideoEditNode] Invalid subtitle_mode: {params['subtitle_mode']}, ignoring")

        # E1 editor enhancements
        if 'transition_style' in params:
            ts = params['transition_style']
            self.transition_style = str(ts).strip() if ts else None
        self.ken_burns_enable = bool(params.get('ken_burns_enable', self.ken_burns_enable))
        if 'ken_burns_zoom' in params and params['ken_burns_zoom'] is not None:
            try:
                self.ken_burns_zoom = float(params['ken_burns_zoom'])
            except (TypeError, ValueError):
                print(f"⚠️ [VideoEditNode] Invalid ken_burns_zoom: {params['ken_burns_zoom']}, ignoring")
        self.intro_card_enable = bool(params.get('intro_card_enable', self.intro_card_enable))
        self.outro_card_enable = bool(params.get('outro_card_enable', self.outro_card_enable))
        if 'card_duration' in params and params['card_duration'] is not None:
            try:
                self.card_duration = float(params['card_duration'])
            except (TypeError, ValueError):
                print(f"⚠️ [VideoEditNode] Invalid card_duration: {params['card_duration']}, ignoring")


class SegmentedVoiceoverNode(GenModelNode):
    """Segmented voiceover generation node for multi-segment videos"""

    def __init__(self, name: str, task_path: str):
        super().__init__(name, task_path)
        self.default_model = 'coqui/xtts-v2'
        self.voice = None
        # Removed self.output_dir as segments are now stored in sub_video dirs
        
    def configure(self, default_model=None, voice=None):
        if default_model:
            self.default_model = default_model
        if voice:
            self.voice = voice

    def get_category(self) -> str:
        return "tts"

    def run(self, inputs: dict):
        """
        Standard run method following the unified fine-grained execution architecture
        
        Architecture pattern (same as ImageNode/VideoNode):
        1. Scan for dirty elements using BaseNode.scan_dirty_elements()
        2. If dirty elements exist: incremental execution (only dirty segments)
        3. Else: full execution (all segments)
        4. Clean dirty flags using BaseNode.clean_dirty_flags()
        """
        # Get segmented monologue data
        # Note: workflow unpacks segmented_monologue_design, so segments is directly in inputs
        segments = inputs.get('segments')
        if not segments:
            # Try legacy format for backwards compatibility
            segmented_monologue = inputs.get('segmented_monologue_design')
            if segmented_monologue and segmented_monologue.get('segments'):
                segments = segmented_monologue['segments']
        
        if not segments:
            print("⚠️ [SegmentedVoiceoverNode] No segmented monologue found")
            return {'segmented_voiceover_paths': []}
        
        # Scan for dirty elements (fine-grained execution)
        dirty_segments = self.scan_dirty_elements(segments)
        
        if dirty_segments and not self._force_execute:
            # Incremental execution - only process dirty segments
            result = self._incremental_execution(dirty_segments, segments, inputs)
        else:
            # Full execution - process all segments
            result = self._full_execution(segments, inputs)
        
        return result
    
    def _incremental_execution(self, dirty_segments: dict, segments: list, inputs: dict) -> dict:
        """
        Incremental execution: only regenerate dirty segments
        
        This is the fine-grained execution path following the unified architecture
        (same pattern as ImageNode/VideoNode._incremental_execution)
        """
        print(f"🎯 [SegmentedVoiceoverNode] Incremental execution: processing {len(dirty_segments)} segment(s)")
        print(f"   Dirty segments: {list(dirty_segments.keys())}")
        
        voiceover_paths = []
        
        for i, segment in enumerate(segments):
            if i in dirty_segments:
                # Dirty segment - regenerate
                print(f"   🔄 Regenerating segment {i}, dirty fields: {dirty_segments[i]}")
                # Clean dirty metadata from segment before passing to generation
                clean_segment = {k: v for k, v in segment.items() 
                                if not k.startswith('_dirty')} if isinstance(segment, dict) else segment
                path = self._generate_single_segment(clean_segment, i, inputs)
                voiceover_paths.append(path)
            else:
                # Not dirty - find and return existing cached audio
                existing_path = self._get_existing_voiceover(i)
                if existing_path:
                    print(f"   📄 Using cached segment {i}: {os.path.basename(existing_path)}")
                    voiceover_paths.append(existing_path)
                else:
                    # Cached audio missing, need to generate
                    print(f"   ⚠️ Cached segment {i} missing, regenerating...")
                    clean_segment = {k: v for k, v in segment.items() 
                                    if not k.startswith('_dirty')} if isinstance(segment, dict) else segment
                    path = self._generate_single_segment(clean_segment, i, inputs)
                    voiceover_paths.append(path)
        
        # Clean dirty flags using BaseNode helper
        cleaned_segments = self.clean_dirty_flags(segments)
        
        return {
            'segmented_voiceover_paths': voiceover_paths,
            'segments': cleaned_segments
        }
    
    def _full_execution(self, segments: list, inputs: dict) -> dict:
        """
        Full execution: generate all segments
        
        This is the standard execution path when no dirty segments exist or force_execute is True
        """
        if self._force_execute:
            print(f"🎤 [SegmentedVoiceoverNode] Full regeneration (force_execute=True)")
        else:
            print(f"🎤 [SegmentedVoiceoverNode] Full regeneration (no dirty segments)")
        
        print(f"🎤 [SegmentedVoiceoverNode] Processing {len(segments)} segments")
        
        voiceover_paths = []
        for i, segment in enumerate(segments):
            path = self._generate_single_segment(segment, i, inputs)
            voiceover_paths.append(path)
        
        return {'segmented_voiceover_paths': voiceover_paths}
    
    def _get_existing_voiceover(self, idx: int):
        """
        Get the latest existing versioned voiceover file path for a given segment index.
        Returns None if no voiceover file exists.
        """
        sub_video_dir = os.path.join(self.task_path, f'sub_video_{idx}')
        if not os.path.exists(sub_video_dir):
            return None
        
        name = 'voiceover'
        ext = '.mp3'
        
        # Look for versioned files: voiceover_v1.mp3, voiceover_v2.mp3, ...
        max_v = 0
        for f in os.listdir(sub_video_dir):
            if f.startswith(f"{name}_v") and f.endswith(ext):
                v_str = f[len(name) + 2: -len(ext)]
                if v_str.isdigit():
                    max_v = max(max_v, int(v_str))
        
        if max_v > 0:
            return os.path.abspath(os.path.join(sub_video_dir, f"{name}_v{max_v}{ext}"))
        
        # Fallback: check non-versioned file
        plain_path = os.path.join(sub_video_dir, f"{name}{ext}")
        if os.path.exists(plain_path):
            return os.path.abspath(plain_path)
        
        return None
    
    def _generate_single_segment(self, segment: dict, i: int, inputs: dict):
        """Generate a single TTS segment (extracted from original run loop)"""
        segment_text = segment.get('segment_text', '')
        if not segment_text.strip():
            print(f"⚠️ [SegmentedVoiceoverNode] Empty text for segment {i+1}")
            return None
        
        # Generate output path for this segment
        sub_video_dir = os.path.join(self.task_path, f'sub_video_{i}')
        os.makedirs(sub_video_dir, exist_ok=True)
        
        intended_path = os.path.join(sub_video_dir, 'voiceover.mp3')
        segment_path = self.prepare_output_path(intended_path)
        
        # Check if should use cached segment
        if self.should_use_cache(segment_path):
            self.log_cache_status(segment_path, True)
            return segment_path
        
        self.log_cache_status(segment_path, False)
        
        try:
            # Get effective parameters (overrides from segment dict)
            overrides = segment if isinstance(segment, dict) else {}
            model_params = self.get_model_parameters(asset_path=segment_path, overrides=overrides)
            current_model = model_params.get('model', self.default_model)
            
            print(f"🎤 [SegmentedVoiceoverNode] Generating segment {i+1}: {segment_text[:50]}...")
            print(f"   Using model: {current_model}")
            
            # Generate with adaptive speed to ensure <= 5s
            safe_text = segment_text.strip()
            if len(safe_text) > 220:
                safe_text = safe_text[:220]

            # Determine target duration window based on per-segment overrides or video durations
            seg_targets = inputs.get('segment_target_seconds') or []
            min_target = None
            max_target = None
            if isinstance(seg_targets, list) and i < len(seg_targets):
                tgt = seg_targets[i]
                if isinstance(tgt, (list, tuple)) and len(tgt) == 2:
                    try:
                        min_target = float(int(tgt[0]))
                        max_target = float(int(tgt[1]))
                        if min_target < 1:
                            min_target = 1.0
                        if max_target < min_target:
                            max_target = min_target
                    except Exception:
                        min_target = None
                        max_target = None
            if min_target is None or max_target is None:
                video_durations = inputs.get('video_durations') or []
                seg_video_dur = None
                if isinstance(video_durations, list) and i < len(video_durations):
                    try:
                        seg_video_dur = float(video_durations[i]) if video_durations[i] is not None else None
                    except Exception:
                        seg_video_dur = None
                if seg_video_dur and seg_video_dur > 0:
                    min_target = max(0.5, 0.70 * seg_video_dur)
                    max_target = seg_video_dur
                else:
                    min_target, max_target = 3.0, 5.0

            # Always use 1.0 speed - no speed adjustment
            tts_speed = 1.0
            
            # Extract voice from params
            voice = model_params.get('voice', self.voice)
            
            # Save config BEFORE generation so it exists even if generation fails
            metadata_to_save = {
                'model': current_model,
                'voice': voice,
                'text': safe_text,
                'target_duration': [min_target, max_target],
                **model_params
            }
            self.save_asset_metadata(segment_path, metadata_to_save)
            
            tmp_path = replicate_tts(
                text=safe_text,
                voice=voice,
                model=current_model,
                output_dir=sub_video_dir,
                speed=tts_speed
            )
            # Measure duration
            try:
                from moviepy import AudioFileClip
                clip = AudioFileClip(tmp_path)
                dur = clip.duration
                clip.close()
            except Exception:
                dur = None
                print(f"❌ [SegmentedVoiceoverNode] Failed to measure duration for segment {i+1}")

            if dur is not None:
                os.rename(tmp_path, segment_path)
                
                # Update metadata with actual duration after successful generation
                metadata_to_save['duration'] = dur
                self.save_asset_metadata(segment_path, metadata_to_save)
                
                if dur <= max_target:
                    print(f"✅ [SegmentedVoiceoverNode] Generated segment {i+1} (speed=1.0): {segment_path} ({dur:.2f}s, target {min_target:.2f}-{max_target:.2f}s)")
                else:
                    print(f"⚠️  [SegmentedVoiceoverNode] Generated segment {i+1} (speed=1.0): {segment_path} ({dur:.2f}s > {max_target:.2f}s target) - Script may need regeneration")
                
                # Update data version
                self.update_data_version([f'sub_video_{i}', 'voiceover'], segment_path)
                
                return segment_path
            else:
                # Failed to measure duration, but keep the file
                try:
                    os.rename(tmp_path, segment_path)
                    print(f"⚠️  [SegmentedVoiceoverNode] Generated segment {i+1} but couldn't measure duration: {segment_path}")
                    
                    # Update data version even if duration check failed
                    self.update_data_version([f'sub_video_{i}', 'voiceover'], segment_path)
                    
                    return segment_path
                except Exception:
                    print(f"❌ [SegmentedVoiceoverNode] Failed to save segment {i+1}")
                    return None
                
        except Exception as e:
            print(f"❌ [SegmentedVoiceoverNode] Error generating segment {i+1}: {str(e)}")
            return None
    
    def get_output_fields(self) -> list:
        """Declare node output fields (field names in state)"""
        return ['segmented_voiceover_paths']
