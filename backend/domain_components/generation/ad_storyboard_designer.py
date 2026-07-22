# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

from pydantic import BaseModel, Field
from langchain_core.prompts import ChatPromptTemplate
from typing import List, Optional
import sys
import os

# Add infrastructure layer to path
sys.path.append(os.path.join(os.path.dirname(__file__), '../../modules'))
from modules.nodes.chat_node import ChatNode
from domain_components.analysis.reflection import reflect_and_improve

# ---------------------------------------------------------------------------
# Sane bounds for content-aware shot planning so downstream never explodes.
# ---------------------------------------------------------------------------
MIN_FRAMES = 3
MAX_FRAMES = 7
ALLOWED_SHOT_TYPES = ["close-up", "wide", "motion", "medium", "detail", "establishing"]


# 1. Output data structure definition
class AdStoryboardFrame(BaseModel):
    frame_id: int = Field(description="Frame number")
    scene_type: str = Field(description="Scene type: opening/product_showcase/lifestyle/ending")
    shot_type: str = Field(default="", description="Shot type: close-up / wide / motion / medium / detail / establishing")
    duration: str = Field(description="Duration")
    first_image_description: str = Field(description="First frame image description - must include user's actual product")
    last_image_description: str = Field(description="Last frame image description - must include user's actual product")
    video_description: str = Field(description="Video action description")
    camera_movement: str = Field(description="Camera movement")
    text_overlay: str = Field(description="Text overlay content")
    transition: str = Field(description="Transition effect")

class AdStoryboardResult(BaseModel):
    total_frames: int = Field(description="Total number of frames")
    total_duration: str = Field(description="Total duration")
    visual_theme: str = Field(description="Visual theme")
    storyboard_frames: List[AdStoryboardFrame] = Field(description="Advertisement storyboard frames list")


# ---------------------------------------------------------------------------
# Content-aware shot plan (replaces the arithmetic num_frames clamp).
# ---------------------------------------------------------------------------
class ShotPlanItem(BaseModel):
    """A single planned shot: what kind of shot and roughly how long."""
    scene_type: str = Field(description="Functional role: opening/product_showcase/lifestyle/ending")
    shot_type: str = Field(description="Shot type: close-up / wide / motion / medium / detail / establishing")
    camera_movement: str = Field(description="Suggested camera movement (push/pull/pan/tilt/static/handheld)")
    purpose: str = Field(description="What this shot must accomplish (e.g. reveal logo, show scale, demo use)")
    approx_duration_seconds: float = Field(description="Approximate duration in seconds for this shot")


class ShotPlan(BaseModel):
    """Content-aware shot plan for the whole ad."""
    num_frames: int = Field(description="Total number of shots (must respect the requested bounds)")
    rationale: str = Field(description="Short reasoning for the chosen count and shot variety")
    shots: List[ShotPlanItem] = Field(description="Ordered list of planned shots")


SHOT_PLAN_TEMPLATE = ChatPromptTemplate.from_template("""
You are a professional advertisement director planning the SHOT LIST for a short ad.
Decide, based on the product, the story and the target duration, HOW MANY shots the ad
needs and WHAT KIND of shot each one is (close-up, wide, motion, medium, detail,
establishing). Vary shot types and camera moves for pacing and visual interest.

Target total duration: ~{target_duration} seconds.
Each shot becomes one generated video clip of ~{video_duration_per_clip} seconds, so the
number of shots should be roughly target_duration / clip_duration, but you may adjust it
by +/-1 when the content genuinely benefits (e.g. an extra detail close-up of a key
selling point, or fewer shots for a very short ad).

HARD BOUNDS: num_frames MUST be an integer between {min_frames} and {max_frames} inclusive.

Advertisement script:
- Opening: {hook}
- Main content: {main_content}
- Call to action: {call_to_action}
- Visual notes: {visual_notes}

Product features:
- Category: {product_category}
- Visual style: {visual_style}
- Core selling points: {selling_points}

ACTUAL PRODUCT (from reference image analysis) — plan shots that showcase these real features:
{reference_image_context}

Planning rules:
1) Choose a shot count that fits the duration AND the number of distinct selling points to show.
2) Ensure variety: do NOT make every shot the same type. Mix close-ups (product detail),
   wide/establishing (context/lifestyle) and motion (dynamic reveal / interaction).
3) Front-load a hook shot, dedicate the core to product showcase, and end with a CTA shot.
4) Each shot needs a clear purpose tied to a real product feature or the ad message.
5) approx_duration_seconds should sum to roughly the target duration.

Return the structured shot plan.
""")


# 2. Dynamic prompt template function
def create_ad_storyboard_template(
    target_duration: int = 30,
    video_duration_per_clip: float = 5.0,
    num_frames: Optional[int] = None,
    shot_plan_text: str = "",
) -> ChatPromptTemplate:
    """Create ad storyboard template.

    Args:
        target_duration: Target total video duration in seconds.
        video_duration_per_clip: Duration of each generated video clip.
        num_frames: Explicit frame count (from the content-aware shot plan). When
            ``None`` we fall back to the legacy arithmetic estimate so the template
            remains usable standalone / for backward compatibility.
        shot_plan_text: Rendered content-aware shot plan injected into the prompt so
            the storyboard follows the planned shot types and pacing.

    Returns:
        ChatPromptTemplate configured for the target duration and shot plan.
    """
    if num_frames is None:
        # Legacy fallback (kept only for standalone/backward-compat use).
        num_frames = max(MIN_FRAMES, min(MAX_FRAMES, int(target_duration / video_duration_per_clip + 0.5)))
    num_frames = max(MIN_FRAMES, min(MAX_FRAMES, int(num_frames)))

    # Calculate duration per frame (should approximately equal video_duration_per_clip)
    duration_per_frame = target_duration / num_frames

    shot_plan_block = shot_plan_text.strip() if shot_plan_text else "No explicit shot plan provided; design balanced shots."

    template_text = f"""
You are a professional advertisement storyboard designer. Based on the advertisement script, product analysis and the SHOT PLAN below, design a detailed advertisement storyboard.

⚠️ **CRITICAL AUDIO REQUIREMENT - READ FIRST** ⚠️
The video generation model will create videos WITH audio. You MUST specify ONLY ambient/environmental sounds in your descriptions.
- ✅ ALLOWED AUDIO: footsteps, wind, water flowing, paper rustling, fabric sounds, product interaction sounds, ambient room tone
- ❌ STRICTLY FORBIDDEN: human voice, narration, speech, music, BGM, singing, voiceover, talking
- WHY: The final video will have professional voiceover and BGM added separately in post-production
- CONSEQUENCE: If you include narration/music in video descriptions, the final result will have overlapping audio tracks

**CONTENT-AWARE SHOT PLAN** (follow this shot list — one storyboard frame per planned shot):
{shot_plan_block}

Advertisement script:
- Opening: {{hook}}
- Main content: {{main_content}}
- Call to action: {{call_to_action}}
- Visual notes: {{visual_notes}}

Product features:
- Product category: {{product_category}}
- Visual style: {{visual_style}}
- Core selling points: {{selling_points}}
- Color scheme: {{color_palette}}

**CRITICAL PRODUCT REFERENCE** (All frames MUST maintain exact product consistency):
{{reference_image_context}}

**⚠️ MANDATORY REQUIREMENT - PRODUCT CONSISTENCY**:
The user has provided ACTUAL PRODUCT IMAGE(S). You MUST:
1. Use the EXACT product described in the reference images above
2. Maintain IDENTICAL visual characteristics: shape, color, material, distinctive features
3. DO NOT create, modify, or imagine a different product
4. DO NOT change product colors, shape, branding, or any visual features
5. Every frame description must reference specific product features from the analysis above

**CRITICAL**: Design EXACTLY {num_frames} storyboards (total duration: ~{target_duration} seconds), one per planned shot, preserving the planned shot_type and camera movement for each.

IMPORTANT: Each storyboard frame will be converted into a single video clip that is approximately {video_duration_per_clip:.1f} seconds long.
Therefore, allocate approximately {duration_per_frame:.1f} seconds per frame.

Each storyboard includes:
- **Scene Type**: Functional positioning of the storyboard (align with the plan)
- **Shot Type**: The planned shot type (close-up / wide / motion / medium / detail / establishing)
- **Duration**: Specific time allocation (~{duration_per_frame:.1f} seconds per frame, total ~{target_duration} seconds)
- **First Frame Description**: Detailed static scene description
  * MUST explicitly mention the EXACT product with its specific features from reference
  * MUST include: product shape, color, distinctive features, material, brand elements
- **Last Frame Description**: Scene at the end of storyboard (CRITICAL: this is the target end state)
  * MUST explicitly mention the EXACT product with its specific features from reference
  * MUST maintain all product characteristics from first frame
- **Video Description**: Dynamic changes from first to last frame
  * CRITICAL: Must describe the motion/transition that leads to the EXACT scene in "Last Frame Description"
  * Focus on: camera movement (match the planned shot), subject motion, lighting changes
  * **AUDIO REQUIREMENT**: Only ambient/environmental sounds (NO narration, NO background music, NO voiceover)
- **Camera Movement**: Camera techniques like push/pull/pan/tilt (match the shot plan)
- **Text Overlay**: Copy content to be added
- **Transition Effect**: Connection with next storyboard

**Key Principles**:
1. **Product Consistency**: All storyboards must feature the same product provided by the user
2. **Shot Variety**: Follow the planned shot types so pacing stays dynamic (not all shots identical)
3. **Visual Coherence**: Maintain unified overall visual style
4. **Practicality**: Descriptions should be specific and executable for AI generation
5. **Duration Accuracy**: MUST generate EXACTLY {num_frames} frames, each ~{duration_per_frame:.1f} seconds, totaling ~{target_duration} seconds
6. **Audio Guidelines**: Video descriptions should ONLY reference ambient/environmental sounds
"""

    return ChatPromptTemplate.from_template(template_text)

# Keep default template for backward compatibility
AD_STORYBOARD_TEMPLATE = create_ad_storyboard_template(30, 5.0)

# 3. Business component class
class AdStoryboardDesigner:
    """Advertisement storyboard design business component.

    v1: shot count and shot types are now decided by a content-aware LLM shot
    planner (using the reference-image understanding + target duration) instead of
    a pure arithmetic clamp, and the resulting storyboard is refined by a bounded,
    fail-safe self-reflection loop (see ``reflection.py``).
    """

    # Input-output mapping configuration
    INPUT_MAPPING = {
        'hook': ['ad_hook', 'hook', 'opening'],
        'main_content': ['ad_main_content', 'main_content', 'content'],
        'call_to_action': ['ad_cta', 'call_to_action', 'cta'],
        'visual_notes': ['ad_visual_notes', 'visual_notes'],
        'product_category': ['analyzed_category', 'product_category', 'category'],
        'visual_style': ['product_style', 'visual_style', 'style'],
        'selling_points': ['selling_points', 'key_benefits'],
        'color_palette': ['colors', 'color_palette', 'primary_colors'],
        'reference_image_descriptions': ['reference_image_descriptions'],
        'target_duration': ['target_duration'],  # Target total video duration
        'video_duration_per_clip': ['video_duration_per_clip']  # Duration per video clip from model
    }

    OUTPUT_MAPPING = {
        'storyboard_frames': 'ad_storyboard',  # Maintain compatibility
        'total_frames': 'frame_count',
        'total_duration': 'duration',
        'visual_theme': 'theme'
    }

    REFLECT_KIND = 'storyboard_design'

    @classmethod
    def create_node(cls, name: str, task_path: str, **config) -> ChatNode:
        """Factory method: create advertisement storyboard design node."""
        node = ChatNode(name, task_path)

        # Configure node
        node.prompt_template = AD_STORYBOARD_TEMPLATE
        node.output_structure = AdStoryboardResult

        # Custom run logic
        def custom_run(inputs):
            # Input mapping processing
            mapped_inputs = {}
            for target_field in cls.INPUT_MAPPING.keys():
                mapped_inputs[target_field] = cls._map_input(inputs, target_field)

            # Check required fields
            required_fields = ['hook', 'main_content', 'call_to_action']
            for field in required_fields:
                if not mapped_inputs[field]:
                    raise ValueError(f"Missing required field: {field}")

            # Process list type fields
            if isinstance(mapped_inputs['selling_points'], list):
                mapped_inputs['selling_points'] = ', '.join(mapped_inputs['selling_points'])
            if isinstance(mapped_inputs['color_palette'], list):
                mapped_inputs['color_palette'] = ', '.join(mapped_inputs['color_palette'])

            # Handle null values
            for key, value in mapped_inputs.items():
                if value is None:
                    mapped_inputs[key] = "Not provided"

            # Build detailed reference image context string for the prompt
            mapped_inputs['reference_image_context'] = cls._build_reference_context(
                mapped_inputs.get('reference_image_descriptions')
            )

            # Resolve durations
            target_duration = cls._coerce_int(mapped_inputs.get('target_duration'), 30)
            video_duration_per_clip = cls._coerce_float(mapped_inputs.get('video_duration_per_clip'), 5.0)

            # ---- Content-aware shot planning (replaces arithmetic clamp) ----
            num_frames, shot_plan_text = cls._plan_shots(
                node, mapped_inputs, target_duration, video_duration_per_clip
            )

            def generate(feedback):
                dynamic_template = create_ad_storyboard_template(
                    target_duration, video_duration_per_clip,
                    num_frames=num_frames, shot_plan_text=shot_plan_text,
                )
                prompt_inputs = dict(mapped_inputs)
                if feedback:
                    prompt_inputs['visual_notes'] = (
                        f"{prompt_inputs.get('visual_notes', '')}\n\nREVISION FEEDBACK:\n{feedback}"
                    )
                result = (dynamic_template | node.chat_model.with_structured_output(node.output_structure)).invoke(prompt_inputs)
                return result.model_dump() if hasattr(result, 'model_dump') else result

            # Bounded, fail-safe reflection loop.
            result = reflect_and_improve(
                kind=cls.REFLECT_KIND,
                generate=generate,
                chat_model=node.chat_model,
                context_text=(
                    f"Hook: {mapped_inputs.get('hook')}\n"
                    f"Main: {mapped_inputs.get('main_content')}\n"
                    f"CTA: {mapped_inputs.get('call_to_action')}\n"
                    f"Selling points: {mapped_inputs.get('selling_points')}\n"
                    f"Target duration ~{target_duration}s across {num_frames} shots.\n"
                    f"Shot plan:\n{shot_plan_text}"
                ),
            )

            # Output mapping processing
            output = cls._map_output(result)
            return output

        node.run = custom_run
        return node

    # ------------------------------------------------------------------
    # Content-aware shot planning
    # ------------------------------------------------------------------
    @classmethod
    def _plan_shots(cls, node, mapped_inputs: dict, target_duration: int,
                    video_duration_per_clip: float):
        """Ask the LLM for a content-aware shot plan; return (num_frames, plan_text).

        Fails safe: on any error we fall back to the legacy arithmetic estimate so
        the storyboard step never crashes.
        """
        arithmetic_frames = max(
            MIN_FRAMES,
            min(MAX_FRAMES, int(target_duration / max(0.1, video_duration_per_clip) + 0.5)),
        )
        try:
            plan_inputs = {
                'target_duration': target_duration,
                'video_duration_per_clip': f"{video_duration_per_clip:.1f}",
                'min_frames': MIN_FRAMES,
                'max_frames': MAX_FRAMES,
                'hook': mapped_inputs.get('hook', 'Not provided'),
                'main_content': mapped_inputs.get('main_content', 'Not provided'),
                'call_to_action': mapped_inputs.get('call_to_action', 'Not provided'),
                'visual_notes': mapped_inputs.get('visual_notes', 'Not provided'),
                'product_category': mapped_inputs.get('product_category', 'Not provided'),
                'visual_style': mapped_inputs.get('visual_style', 'Not provided'),
                'selling_points': mapped_inputs.get('selling_points', 'Not provided'),
                'reference_image_context': mapped_inputs.get('reference_image_context', 'Not provided'),
            }
            plan = (SHOT_PLAN_TEMPLATE | node.chat_model.with_structured_output(ShotPlan)).invoke(plan_inputs)
            plan = plan if not hasattr(plan, 'model_dump') else plan  # keep model
            shots = getattr(plan, 'shots', None) or []
            # Prefer actual number of shots returned, clamped to bounds.
            n = len(shots) if shots else getattr(plan, 'num_frames', arithmetic_frames)
            num_frames = max(MIN_FRAMES, min(MAX_FRAMES, int(n)))
            # Trim/pad-free: only keep as many shots as num_frames.
            shots = list(shots)[:num_frames]
            plan_text = cls._render_shot_plan(getattr(plan, 'rationale', ''), shots)
            print(f"🎬 [AdStoryboardDesigner] content-aware shot plan: {num_frames} shots "
                  f"(arithmetic would give {arithmetic_frames})")
            return num_frames, plan_text
        except Exception as exc:
            print(f"⚠️ [AdStoryboardDesigner] shot planning failed "
                  f"({type(exc).__name__}: {exc}); falling back to arithmetic {arithmetic_frames} frames.")
            return arithmetic_frames, ""

    @staticmethod
    def _render_shot_plan(rationale: str, shots: list) -> str:
        lines = []
        if rationale:
            lines.append(f"Rationale: {rationale}")
        for i, s in enumerate(shots, 1):
            get = (lambda k, d='': getattr(s, k, d)) if not isinstance(s, dict) else (lambda k, d='': s.get(k, d))
            lines.append(
                f"Shot {i}: [{get('scene_type', '?')}] shot_type={get('shot_type', '?')}, "
                f"camera={get('camera_movement', '?')}, ~{get('approx_duration_seconds', '?')}s "
                f"— purpose: {get('purpose', '')}"
            )
        return "\n".join(lines)

    @staticmethod
    def _build_reference_context(rid) -> str:
        """Render structured reference-image descriptions into a prompt block."""
        if not (isinstance(rid, list) and len(rid) > 0):
            return "Not provided"
        try:
            lines = []
            for item in rid:
                if isinstance(item, dict):
                    idx = item.get('index', '?')
                    lines.append(f"\n=== PRODUCT IMAGE {idx} - DETAILED ANALYSIS ===")
                    lines.append(f"Summary: {item.get('summary', 'N/A')}")
                    lines.append(f"Category: {item.get('product_category', 'N/A')}")
                    lines.append(f"Brand: {item.get('brand_info', 'N/A')}")
                    lines.append(f"Shape & Structure: {item.get('shape_structure', 'N/A')}")
                    lines.append(f"Color Scheme: {item.get('color_scheme', 'N/A')}")
                    lines.append(f"Material & Texture: {item.get('material_texture', 'N/A')}")
                    lines.append(f"Distinctive Features: {item.get('distinctive_features', 'N/A')}")
                    lines.append(f"Size & Proportion: {item.get('size_proportion', 'N/A')}")
                    elements = item.get('key_elements', [])
                    elements_str = ', '.join([str(e) for e in elements]) if isinstance(elements, list) else str(elements)
                    lines.append(f"Additional Elements: {elements_str}")
                    lines.append("=" * 50)
                else:
                    lines.append(str(item))
            return "\n".join(lines)
        except Exception as e:
            return f"Provided but failed to parse: {str(e)}"

    @staticmethod
    def _coerce_int(value, default: int) -> int:
        if value is None or value == "Not provided":
            return default
        try:
            return int(value)
        except (ValueError, TypeError):
            return default

    @staticmethod
    def _coerce_float(value, default: float) -> float:
        if value is None or value == "Not provided":
            return default
        try:
            return float(value)
        except (ValueError, TypeError):
            return default

    @classmethod
    def _map_input(cls, inputs: dict, target_field: str):
        """Input field mapping."""
        possible_fields = cls.INPUT_MAPPING.get(target_field, [target_field])
        for field in possible_fields:
            if field in inputs and inputs[field]:
                return inputs[field]
        return None

    @classmethod
    def _map_output(cls, result: dict) -> dict:
        """Output field mapping."""
        mapped_result = {}
        for source_field, target_field in cls.OUTPUT_MAPPING.items():
            if source_field in result:
                mapped_result[target_field] = result[source_field]

        # Add additional compatibility mapping
        if 'storyboard_frames' in result:
            mapped_result['storyboard'] = result['storyboard_frames']  # Compatible with ImageNode

        return {**result, **mapped_result}


# ============================================================================
# LangChain Agent Tool Version
# ============================================================================
# NOTE (v1 consolidation): the tool below is a thin wrapper over the single
# ``AdStoryboardDesigner.create_node`` implementation above (content-aware shot
# planning + reflection). No duplicate storyboard logic remains.

from langchain_core.tools import BaseTool
from langchain_core.callbacks import CallbackManagerForToolRun
import json

class AdStoryboardDesignInput(BaseModel):
    """Input parameters for advertisement storyboard design tool"""
    hook: str = Field(description="Advertisement opening hook")
    main_content: str = Field(description="Advertisement main content")
    call_to_action: str = Field(description="Advertisement call to action")
    visual_notes: Optional[str] = Field(default=None, description="Visual presentation notes (optional)")
    product_category: Optional[str] = Field(default=None, description="Product category (optional)")
    visual_style: Optional[str] = Field(default=None, description="Visual style preference (optional)")
    selling_points: Optional[str] = Field(default=None, description="Key selling points (optional)")
    color_palette: Optional[str] = Field(default=None, description="Color palette (optional)")

class AdStoryboardDesignerTool(BaseTool):
    """Advertisement storyboard design tool - Create detailed ad storyboards for video production"""

    name: str = "ad_storyboard_designer"
    description: str = """
    Professional advertisement storyboard design tool. Creates detailed ad storyboards with:
    - Opening scene storyboards
    - Product showcase storyboards
    - Lifestyle demonstration storyboards
    - Ending/call-to-action storyboards
    - Frame-by-frame image descriptions
    - Video action descriptions
    - Camera movements and transitions
    - Text overlay specifications

    This tool creates production-ready storyboards optimized for advertisement video creation.
    """
    args_schema: type = AdStoryboardDesignInput

    def _run(
        self,
        hook: str,
        main_content: str,
        call_to_action: str,
        visual_notes: Optional[str] = None,
        product_category: Optional[str] = None,
        visual_style: Optional[str] = None,
        selling_points: Optional[str] = None,
        color_palette: Optional[str] = None,
        run_manager: Optional[CallbackManagerForToolRun] = None,
    ) -> str:
        """Execute advertisement storyboard design (delegates to consolidated node)."""
        try:
            print(f"📺 [AdStoryboardDesignerTool] Starting ad storyboard design...")
            print(f"📺 [AdStoryboardDesignerTool] Hook: {hook[:50]}...")

            input_data = {
                'hook': hook,
                'main_content': main_content,
                'call_to_action': call_to_action,
                'visual_notes': visual_notes or "Not provided",
                'product_category': product_category or "Not specified",
                'visual_style': visual_style or "Not specified",
                'selling_points': selling_points or "Not specified",
                'color_palette': color_palette or "Not specified"
            }

            # Reuse the single AdStoryboardDesigner node implementation (no duplication).
            node = AdStoryboardDesigner.create_node("temp_ad_storyboard_designer", ".")
            node.enable_cache = False
            result = node.run(input_data)

            frames_summary = []
            if 'storyboard_frames' in result:
                for frame in result['storyboard_frames']:
                    if isinstance(frame, dict):
                        frame_text = f"Frame {frame.get('frame_id', '?')} ({frame.get('scene_type', 'Unknown')}): {frame.get('duration', 'N/A')}"
                        frames_summary.append(frame_text)
                    else:
                        frames_summary.append(str(frame))

            formatted_result = {
                "storyboard_summary": f"Advertisement storyboard design completed with {result.get('total_frames', 0)} frames",
                "total_frames": result.get('total_frames', 0),
                "total_duration": result.get('total_duration', 'Not specified'),
                "visual_theme": result.get('visual_theme', 'Not specified'),
                "frames_summary": frames_summary,
                "production_ready": "Yes - includes detailed image and video descriptions for each frame",
                "raw_data": result,
            }

            try:
                scene_groups = {}
                for frame in result.get('storyboard_frames', []):
                    scene_type = frame.get('scene_type', 'unknown') if isinstance(frame, dict) else getattr(frame, 'scene_type', 'unknown')
                    scene_groups.setdefault(scene_type, []).append(frame)

                storyboards = []
                for idx, (scene_type, frames) in enumerate(scene_groups.items(), 1):
                    storyboards.append({
                        "storyboard_id": idx,
                        "scene_type": scene_type,
                        "frames": frames,
                        "frame_count": len(frames)
                    })

                formatted_result["storyboards"] = storyboards
                formatted_result["total_storyboards"] = len(storyboards)
            except Exception:
                formatted_result["storyboards"] = [
                    {
                        "storyboard_id": 1,
                        "scene_type": "combined",
                        "frames": result.get('storyboard_frames', []),
                        "frame_count": result.get('total_frames', 0)
                    }
                ]
                formatted_result["total_storyboards"] = 1

            # Return pure JSON string (no status prefix) so downstream tools can parse without regex.
            print("📺 [AdStoryboardDesignerTool] Storyboard design completed")
            return json.dumps(formatted_result, ensure_ascii=False)

        except Exception as e:
            error_msg = f"❌ Error occurred during ad storyboard design: {str(e)}"
            print(f"📺 [AdStoryboardDesignerTool] {error_msg}")
            return error_msg
