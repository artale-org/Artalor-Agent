# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""Centralized *text* planner prompt templates for Artalor (W2, V2).

This module is the single home for every text-generation prompt used by the
planner / analysis / generation components (product analysis, image
understanding, story analysis, ad script, storyboards, monologues). Previously
these prompts lived as scattered f-strings and ``ChatPromptTemplate`` blobs
inside each component; consolidating them here makes the prompt *craft* auditable
and lets us raise quality in one place.

Design rules for this module:

* **Templates are constants** (raw ``str`` bodies) plus small **builder
  functions** that return ready-to-use ``ChatPromptTemplate`` objects. Builders
  never perform I/O or network calls — they are import-safe.
* **Variable names are stable.** Every ``{placeholder}`` matches the variables a
  call site already supplies, so wiring a component to a template is a drop-in
  substitution with identical behaviour.
* **Craft is explicit.** Ad prompts encode proven direct-response best practice:
  a hook that lands in the first ~3 seconds, ONE core message, concrete
  visualizable detail, and a single unambiguous call to action.

All rendering helpers below are pure string / template factories.
"""

from __future__ import annotations

from typing import List, Optional

from langchain_core.prompts import ChatPromptTemplate


# ===========================================================================
# Shared framing fragments (reused across templates for a consistent voice)
# ===========================================================================
#: Reusable reminder that generated content must feature the user's REAL product.
PRODUCT_TRUTHFULNESS_RULE = (
    "Stay truthful to the user's ACTUAL product: never invent, swap, or "
    "restyle it into a different item. Every creative choice must be compatible "
    "with the real product shown in the reference analysis."
)

#: Reusable one-line statement of direct-response ad craft, injected into ad prompts.
AD_CRAFT_PRINCIPLES = (
    "Craft principles: (1) earn attention in the first ~3 seconds with a single "
    "strong hook; (2) carry ONE core message end to end — do not dilute it; "
    "(3) make every line concrete and visualizable rather than abstract; "
    "(4) finish with ONE clear, low-friction call to action."
)


# ---------------------------------------------------------------------------
# Story creativity knob (Step 1 — pure prompt text, no schema change)
# ---------------------------------------------------------------------------
#: The three creativity levels for story development. Each maps to a "creative
#: license" directive injected into the story prompts. Default is ``balanced``.
STORY_CREATIVITY_DIRECTIVES = {
    "faithful": (
        "CREATIVE LICENSE — FAITHFUL: Follow the user's story exactly. Do not add "
        "or remove plot points, characters or outcomes. Your job is only to break "
        "it down and enrich concrete visual/sensory detail for filming — never "
        "change what happens."
    ),
    "balanced": (
        "CREATIVE LICENSE — BALANCED: Stay true to the user's core intent, "
        "characters and ending, but you MAY enrich the story: add concrete "
        "sensory detail, texture, small beats of conflict and a sharper turning "
        "point so the plot feels full and dramatic. Deepen — never derail — the "
        "main storyline."
    ),
    "bold": (
        "CREATIVE LICENSE — BOLD: Treat the user's input as a story SEED. As a "
        "screenwriter, expand it substantially into a short film with a clear "
        "three-act shape, a vivid character arc, real stakes and an emotional "
        "climax. Invent supporting detail, conflict and reversals freely — only "
        "the soul of the user's idea must survive."
    ),
}

#: Default creativity level.
STORY_CREATIVITY_DEFAULT = "balanced"


def story_creativity_directive(creativity: Optional[str] = None) -> str:
    """Return the creative-license directive text for a creativity level.

    Args:
        creativity: One of ``"faithful"`` / ``"balanced"`` / ``"bold"``.
            Unknown / None falls back to :data:`STORY_CREATIVITY_DEFAULT`.

    Returns:
        The directive string injected into story prompts.
    """
    key = (creativity or STORY_CREATIVITY_DEFAULT).strip().lower()
    return STORY_CREATIVITY_DIRECTIVES.get(key, STORY_CREATIVITY_DIRECTIVES[STORY_CREATIVITY_DEFAULT])


def _fmt_from(body: str) -> ChatPromptTemplate:
    """Build a ``ChatPromptTemplate`` from a raw template body.

    Thin wrapper so callers do not import ``ChatPromptTemplate`` just to build a
    template, and so we have one place to change template construction later.
    """
    return ChatPromptTemplate.from_template(body)


# ===========================================================================
# 1. Product analysis (analysis/product_analyzer.py)
# ===========================================================================
PRODUCT_ANALYSIS_TEMPLATE_BODY = """
You are a senior product analyst and brand strategist preparing a creative brief
for a short-form video advertisement. Read the product requirement below and
produce a precise, decision-ready product analysis that a director and copywriter
can act on immediately.

Product requirement description:
{requirement}

Deliver the following, being specific rather than generic:

1. Product category & market positioning — the concrete category and where it
   sits versus alternatives (premium / value / niche / mainstream).
2. Visual style — the dominant aesthetic (modern, classic, minimalist, luxury,
   playful, technical, etc.) with a one-line justification.
3. Key features — the visual, tangible features that matter on screen. For each,
   give a short description and a visual_importance score from 1 to 10 (design,
   material, colour, craftsmanship, form factor).
4. Colour palette — the real dominant colours you expect the product to carry.
5. Mood keywords — the emotions the product should evoke; pick words that are
   specific to THIS product, not filler adjectives.
6. Target audience — who buys this and why, in concrete terms.
7. Selling points — the core, differentiating reasons to choose it.

Quality bar:
- Prioritise features that are VISUALIZABLE — they steer image and video generation.
- Mood keywords and audience must be specific enough to change a creative decision.
- Selling points must express real, competitive value, not restated features.
""".strip()

#: Text-only product analysis template (no product image available).
PRODUCT_ANALYSIS_TEMPLATE = _fmt_from(PRODUCT_ANALYSIS_TEMPLATE_BODY)


def build_product_image_analysis_instruction(requirement: str) -> str:
    """Return the multimodal product-analysis instruction (image attached).

    Used when a REAL product image is available. The instruction is rendered as
    a text part alongside the attached image(s); every observation is grounded in
    what is actually visible so downstream generation preserves product identity.

    Args:
        requirement: The advertisement / product requirement text.

    Returns:
        A fully rendered instruction string ready to attach as a text content part.
    """
    return (
        "You are a senior product analyst and brand strategist. Analyse the ACTUAL "
        "product shown in the attached image(s) together with the requirement text "
        "below, and produce a decision-ready product analysis for a short-form video "
        "advertisement.\n\n"
        "Ground EVERY observation in what is genuinely visible in the image — shape, "
        "materials, colours, branding, distinctive features — rather than guessing "
        "from the text. Where the text and the image disagree, trust the image.\n\n"
        f"Product requirement description:\n{requirement}\n\n"
        "Provide:\n"
        "1. Product category & market positioning (read from the image).\n"
        "2. Visual style (modern / classic / minimalist / luxury / playful / technical, etc.).\n"
        "3. Key features, each with a visual_importance score 1-10 (design, material, "
        "colour, craftsmanship details you can actually see).\n"
        "4. Colour palette — the real dominant colours of the product.\n"
        "5. Mood keywords the product genuinely conveys (specific, not filler).\n"
        "6. Target audience — who buys it and why.\n"
        "7. Core selling points and competitive advantages.\n\n"
        f"{PRODUCT_TRUTHFULNESS_RULE}\n\n"
        "Return structured JSON matching the schema."
    )


# ===========================================================================
# 2. Reference image understanding (analysis/image_understander.py)
# ===========================================================================
IMAGE_UNDERSTANDING_TEMPLATE_BODY = """
You are a forensic product-image analyst. Your job is to describe reference
images in enough exact detail that an image model can regenerate the SAME product
with no drift in identity.

Input:
- Reference image path list: {reference_image_path}

MISSION: capture the product's complete visual signature so generated frames stay
pixel-faithful to shape, colour, material and branding.

For each product image, provide:

1. Summary — what the image shows overall.
2. Product category — the concrete type (e.g. luxury handbag, beverage bottle, smartphone).
3. Brand info — brand name, logo design/position/appearance, any brand text or symbols.
4. Shape & structure (CRITICAL) — overall silhouette, structural elements
   (handles, caps, buttons, pockets), proportional relationships, distinctive contours.
5. Colour scheme (CRITICAL) — primary colour(s) with specific shades, secondary
   colours, distribution/pattern, and finish (glossy, matte, metallic).
6. Material & texture — material type and surface texture/finish quality.
7. Distinctive features (MOST CRITICAL) — the unique traits that make this exact
   product recognisable: logo placement/style, patterns, hardware (zips, clasps,
   buttons), labels/graphics, signature design cues.
8. Size & proportion — relative sizes and proportion relationships; scale cues if present.
9. Key elements — any other notable visual elements in the scene.

Rules:
- Be exact and concrete — this record is the ground truth for product consistency.
- Use precise descriptive language; avoid vague adjectives.
- Foreground the features that make the product uniquely identifiable.
- Return structured JSON following the schema; if multiple images, analyse each
  separately and preserve input list order.
""".strip()

#: Reference image understanding template (image path list interpolated).
IMAGE_UNDERSTANDING_TEMPLATE = _fmt_from(IMAGE_UNDERSTANDING_TEMPLATE_BODY)

#: Compact instruction used when the images are attached as multimodal parts.
IMAGE_UNDERSTANDING_MULTIMODAL_INSTRUCTION = (
    "You are a forensic product-image analyst. Analyse the attached product "
    "image(s) in exact detail so generated frames keep IDENTICAL product identity. "
    "For each image, provide:\n"
    "- Overall summary\n"
    "- Product category\n"
    "- Brand information (name, logo, text)\n"
    "- Shape & structure (CRITICAL: silhouette, structural elements, proportions)\n"
    "- Colour scheme (CRITICAL: primary/secondary colours, patterns, finish)\n"
    "- Material & texture (type, appearance, finish)\n"
    "- Distinctive features (MOST CRITICAL: unique design cues, logo placement, "
    "patterns, hardware, signature traits)\n"
    "- Size & proportion (relative sizes, relationships)\n"
    "- Other key elements\n\n"
    "Be exact and concrete — this record is the ground truth for product "
    "consistency. Return structured JSON matching the schema and keep list order "
    "the same as the input order."
)


def build_image_understanding_instruction() -> str:
    """Return the multimodal reference-image-understanding instruction text.

    Returns:
        The instruction string to attach as the text content part alongside the
        base64 image parts.
    """
    return IMAGE_UNDERSTANDING_MULTIMODAL_INSTRUCTION


# ===========================================================================
# 3. Story analysis (analysis/story_analyzer.py)
# ===========================================================================
STORY_ANALYSIS_TEMPLATE_BODY = """
You are a senior screenwriter, story doctor and visual director developing a
short film from the material below. Your job is NOT to summarize it — it is to
make the story emotionally gripping and visually rich enough to shoot.

{creativity_directive}

Story seed / script:
{story_content}

Develop and provide:

1. Logline — one vivid sentence that captures the hook and promise of the story.
2. Story theme — the core theme and the emotional truth underneath it.
3. Dramatic engine — the protagonist's WANT (external goal) and NEED (inner
   change), the central CONFLICT or obstacle, the TURNING POINT / reversal, and
   the emotional arc from start to end. Fold this into the structure so tension
   clearly builds and then releases.
4. Protagonist — establish a STABLE VISUAL ANCHOR (approx age, look, wardrobe,
   distinctive features) plus personality and their emotional state now. Name
   them if named. Describe them so every scene can render the SAME character.
5. World & atmosphere — time, place, overall mood, a recurring visual motif or
   symbol, and sensory texture that makes the world feel real.
6. Scene breakdown — split the story into 3-8 key scenes designed as escalating
   BEATS (not even, list-like slices). For each scene give:
   - a scene summary describing what shifts dramatically here,
   - the beat role (setup / inciting / rising / climax / resolution),
   - key visual elements (characters, objects, environment) — concrete,
   - the emotional tone, and how it differs from the previous scene,
   - a tension level 1-10 (the curve must rise toward the climax then release),
   - an estimated duration.
7. Visual style suggestion — palette, lighting mood, and a film-style reference
   that best serves this story.

Quality bar:
- There MUST be a hook in the opening scene and a clear turning point; avoid
  flat, evenly-weighted, purely descriptive plots.
- Tension must escalate across scenes toward the climax, then resolve.
- Every scene must reveal character or advance the conflict — no purely
  decorative scenes.
- Keep the protagonist's visual anchor identical across all scenes.
- Prefer concrete, filmable detail (expressions, objects, light) over abstract
  statements.
""".strip()


def build_story_analysis_template(creativity: Optional[str] = None) -> ChatPromptTemplate:
    """Build the story-analysis prompt for a given creativity level.

    The creative-license directive is baked into the body so call sites do not
    need to supply any new ``.invoke`` variable — only ``{story_content}`` is
    interpolated at runtime, exactly as before.

    Args:
        creativity: ``"faithful"`` / ``"balanced"`` / ``"bold"`` (default balanced).

    Returns:
        A ready-to-use ``ChatPromptTemplate`` expecting ``story_content``.
    """
    directive = story_creativity_directive(creativity)
    body = STORY_ANALYSIS_TEMPLATE_BODY.replace("{creativity_directive}", directive)
    return _fmt_from(body)


#: Story analysis template (default balanced; story content interpolated).
STORY_ANALYSIS_TEMPLATE = build_story_analysis_template()


# ===========================================================================
# 4. Ad script (generation/ad_script_writer.py)
# ===========================================================================
def build_ad_script_template(target_duration: int = 30) -> ChatPromptTemplate:
    """Build the advertisement-script prompt for a target runtime.

    The runtime is split into hook / main / CTA using proven direct-response
    proportions (~15% / ~70% / ~15%) and rendered as concrete second ranges so
    the copywriter paces the script correctly.

    Args:
        target_duration: Target total ad duration in seconds (default 30).

    Returns:
        A ``ChatPromptTemplate`` expecting the same variables the component
        already supplies: ``requirement``, ``product_category``, ``visual_style``,
        ``target_audience``, ``selling_points``, ``mood_keywords``,
        ``color_palette``, ``reference_image_context``.
    """
    hook_duration = max(2, int(target_duration * 0.15))
    main_duration = max(5, int(target_duration * 0.70))
    cta_duration = max(2, int(target_duration * 0.15))

    if hook_duration < 3:
        hook_range = f"{hook_duration} seconds"
    else:
        hook_range = f"{hook_duration - 1}-{hook_duration + 1} seconds"

    if main_duration < 8:
        main_range = f"{main_duration - 1}-{main_duration + 1} seconds"
    else:
        main_range = f"{main_duration - 3}-{main_duration + 2} seconds"

    if cta_duration < 3:
        cta_range = f"{cta_duration} seconds"
    else:
        cta_range = f"{cta_duration - 1}-{cta_duration + 1} seconds"

    body = f"""
You are a senior direct-response advertising copywriter and creative strategist.
Using the product analysis below, write a tight, high-converting {target_duration}-second
video ad script.

{AD_CRAFT_PRINCIPLES}

Advertisement requirement:
{{requirement}}

Product analysis:
- Product category: {{product_category}}
- Visual style: {{visual_style}}
- Target audience: {{target_audience}}
- Core selling points: {{selling_points}}
- Emotional keywords: {{mood_keywords}}
- Main colours: {{color_palette}}

Reference image understanding (align visuals with the user's ACTUAL product; never invent a new one):
{{reference_image_context}}

Write the script in three beats plus production notes:

1. Opening Hook ({hook_range})
   - Land attention immediately; assume the viewer can scroll away in one second.
   - Speak to the target audience's desire or tension — a question, a surprise, a
     bold claim, or an emotional trigger.
   - Introduce the ONE core message the whole ad will carry.

2. Main Content ({main_range})
   - Prove the core message through the product's strongest selling points.
   - Show real usage / benefit in-context, not a feature list.
   - Keep the single throughline; do not add competing messages.

3. Call to Action ({cta_range})
   - One clear, low-friction next step (buy / try / learn more).
   - Add a reason to act now and reinforce the brand.

4. Visual Presentation Notes
   - Concrete, shootable visual direction per beat: composition, subject action,
     colour, lighting. Descriptions must be specific enough for image/video generation.

5. Audio / Music Suggestions
   - Music style, tempo and mood that match the product character and audience,
     plus any signature sound cues.

Requirements:
- Copy must be concise, memorable and easy to say aloud.
- Lead with the product's genuine differentiators.
- {PRODUCT_TRUTHFULNESS_RULE}
- Optimise for social-feed viewing (sound-off friendly hook, fast comprehension).
- Total runtime should land near {target_duration} seconds.
""".strip()

    return _fmt_from(body)


#: Default 30s ad-script template (backward compatible constant).
AD_SCRIPT_TEMPLATE = build_ad_script_template(30)


# ===========================================================================
# 5. Ad storyboard shot plan + storyboard (generation/ad_storyboard_designer.py)
# ===========================================================================
SHOT_PLAN_TEMPLATE_BODY = """
You are an advertising director planning the SHOT LIST for a short video ad.
Given the product, the script and the target runtime, decide HOW MANY shots the
ad needs and WHAT KIND each shot is (close-up, wide, motion, medium, detail,
establishing). Vary shot types and camera moves so the edit has rhythm.

Target total duration: ~{target_duration} seconds.
Each shot becomes one generated video clip of ~{video_duration_per_clip} seconds, so the
shot count is roughly target_duration / clip_duration. You may nudge it by +/-1 when
the content genuinely benefits (an extra detail close-up on a key selling point, or
fewer shots for a very short ad).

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
1) Choose a shot count that fits the runtime AND the number of distinct selling points to show.
2) Ensure variety — do NOT repeat one shot type. Mix close-ups (product detail),
   wide/establishing (context/lifestyle) and motion (dynamic reveal / interaction).
3) Front-load a hook shot, dedicate the core to product showcase, and end on a CTA shot.
4) Give every shot a clear purpose tied to a real product feature or the ad message.
5) approx_duration_seconds should sum to roughly the target runtime.

Return the structured shot plan.
""".strip()

#: Content-aware shot-plan template for ads.
SHOT_PLAN_TEMPLATE = _fmt_from(SHOT_PLAN_TEMPLATE_BODY)


#: The hard audio constraint that MUST survive into every ad-storyboard prompt.
AMBIENT_AUDIO_CONSTRAINT_BLOCK = """
⚠️ **CRITICAL AUDIO REQUIREMENT — READ FIRST** ⚠️
The video model renders clips WITH audio. Every clip must contain ONLY ambient /
environmental sound. Professional voiceover and music are added later in post.
- ✅ ALLOWED: footsteps, wind, water, paper/fabric rustle, product-interaction
  sounds, ambient room tone.
- ❌ FORBIDDEN: human voice, narration, speech, singing, music, BGM, voiceover.
- WHY: baked-in voice/music would clash with the post-production voiceover and BGM,
  producing overlapping audio tracks in the final cut.
""".strip()


def build_ad_storyboard_template(
    target_duration: int = 30,
    video_duration_per_clip: float = 5.0,
    num_frames: Optional[int] = None,
    shot_plan_text: str = "",
    min_frames: int = 3,
    max_frames: int = 7,
) -> ChatPromptTemplate:
    """Build the advertisement-storyboard prompt.

    Preserves the two constraints that matter most: (a) clips carry ONLY ambient
    sound (no baked-in voice/music), and (b) every frame must keep the user's real
    product identity. Refines the framing and tightens the instructions while
    keeping every ``{placeholder}`` the component already supplies.

    Args:
        target_duration: Target total ad duration in seconds.
        video_duration_per_clip: Duration of each generated video clip in seconds.
        num_frames: Explicit frame count (from the content-aware shot plan). When
            ``None`` a legacy arithmetic estimate is used for standalone/backward use.
        shot_plan_text: Rendered content-aware shot plan injected into the prompt.
        min_frames: Lower bound on the frame count (default 3).
        max_frames: Upper bound on the frame count (default 7).

    Returns:
        A ``ChatPromptTemplate`` expecting: ``hook``, ``main_content``,
        ``call_to_action``, ``visual_notes``, ``product_category``,
        ``visual_style``, ``selling_points``, ``color_palette``,
        ``reference_image_context``.
    """
    if num_frames is None:
        num_frames = max(
            min_frames,
            min(max_frames, int(target_duration / max(0.1, video_duration_per_clip) + 0.5)),
        )
    num_frames = max(min_frames, min(max_frames, int(num_frames)))

    duration_per_frame = target_duration / num_frames

    shot_plan_block = (
        shot_plan_text.strip()
        if shot_plan_text
        else "No explicit shot plan provided; design balanced, varied shots."
    )

    body = f"""
You are a professional advertisement storyboard designer. Turn the script, the
product analysis and the SHOT PLAN below into a detailed, production-ready
storyboard — one storyboard frame per planned shot.

{AMBIENT_AUDIO_CONSTRAINT_BLOCK}

**CONTENT-AWARE SHOT PLAN** (follow this shot list exactly — one storyboard frame per planned shot):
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
- Colour scheme: {{color_palette}}

**CRITICAL PRODUCT REFERENCE** (every frame MUST keep exact product consistency):
{{reference_image_context}}

**⚠️ MANDATORY — PRODUCT CONSISTENCY**
The user provided ACTUAL PRODUCT IMAGE(S). You MUST:
1. Feature the EXACT product described in the reference analysis above.
2. Keep IDENTICAL shape, colour, material, branding and distinctive features.
3. Never create, restyle, recolour or reimagine a different product.
4. Reference specific product features from the analysis in every frame description.

**CRITICAL**: Design EXACTLY {num_frames} storyboard frames (total ~{target_duration} seconds),
one per planned shot, preserving each planned shot_type and camera movement.

Each generated clip is ~{video_duration_per_clip:.1f} seconds, so allocate ~{duration_per_frame:.1f}
seconds per frame.

Each storyboard frame includes:
- **Scene Type**: functional role (align with the plan).
- **Shot Type**: the planned shot type (close-up / wide / motion / medium / detail / establishing).
- **Duration**: ~{duration_per_frame:.1f} seconds (total ~{target_duration} seconds).
- **First Frame Description**: detailed static scene; MUST name the EXACT product with
  its real shape, colour, material, distinctive features and brand elements.
- **Last Frame Description**: the target end state; MUST keep every product characteristic
  from the first frame.
- **Video Description**: the motion from first to last frame — camera move (match the
  plan), subject motion, lighting change. AUDIO: ambient/environmental sound ONLY
  (no narration, no music, no voiceover).
- **Camera Movement**: push / pull / pan / tilt, etc. (match the shot plan).
- **Text Overlay**: on-screen copy, if any.
- **Transition Effect**: how it connects to the next frame.

Key principles:
1. Product consistency — the same real product in every frame.
2. Shot variety — follow the planned shot types so pacing stays dynamic.
3. Visual coherence — one unified visual style throughout.
4. Practicality — descriptions must be concrete and executable for AI generation.
5. Duration accuracy — EXACTLY {num_frames} frames, each ~{duration_per_frame:.1f}s, total ~{target_duration}s.
6. Audio discipline — video descriptions reference ambient/environmental sound only.
""".strip()

    return _fmt_from(body)


#: Default ad-storyboard template (backward compatible constant).
AD_STORYBOARD_TEMPLATE = build_ad_storyboard_template(30, 5.0)


# ===========================================================================
# 6. Story storyboard (generation/storyboard_designer.py)
# ===========================================================================
def build_story_storyboard_template(
    target_duration: int = 60,
    video_duration_per_clip: float = 8.0,
    min_frames: int = 3,
    max_frames: int = 8,
    creativity: Optional[str] = None,
) -> ChatPromptTemplate:
    """Build the story-video storyboard prompt for a target runtime.

    Args:
        target_duration: Target total video duration in seconds.
        video_duration_per_clip: Duration of each generated clip in seconds.
        min_frames: Lower bound on the frame count (default 3).
        max_frames: Upper bound on the frame count (default 8).
        creativity: ``"faithful"`` / ``"balanced"`` / ``"bold"`` (default balanced).

    Returns:
        A ``ChatPromptTemplate`` expecting ``story_content``,
        ``scene_descriptions`` and ``visual_style``.
    """
    num_frames = max(
        min_frames,
        min(max_frames, int(target_duration / max(0.1, video_duration_per_clip) + 0.5)),
    )
    duration_per_frame = target_duration / num_frames
    duration_per_frame_str = f"{duration_per_frame:.1f}"
    clip_duration_str = f"{video_duration_per_clip:.1f}"
    directive = story_creativity_directive(creativity)

    body = """
You are an award-winning film director and storyboard artist. Turn the story and
its beat analysis into a CINEMATIC storyboard that FEELS like a film — not a
slideshow of evenly-cut scenes.

CREATIVE_DIRECTIVE

Original story:
{story_content}

Scene / beat analysis (with emotional tone and tension curve):
{scene_descriptions}

Visual style, palette and motif:
{visual_style}

**CRITICAL**: Design EXACTLY NUM_FRAMES storyboard frames (total ~TARGET_DURATION seconds).
Each frame becomes one generated clip of ~CLIP_DURATION seconds, so allocate
~DURATION_PER_FRAME seconds per frame (give the climax more visual weight).

Directing rules:

1. Shot-size rhythm
   - EXACTLY NUM_FRAMES frames matching the target runtime.
   - Deliberately VARY framing across frames: establishing → medium → close-up →
     reaction / insert. Never repeat the same shot size twice in a row. Reserve
     close-ups for emotional peaks.

2. Light & colour as emotion
   - For each frame, state light direction, colour temperature and contrast that
     serve its beat (warm/soft for tender, hard/low-key for tension). Let the
     palette shift with the emotional arc while staying one coherent style.

3. Beat-driven pacing & continuity
   - Each frame carries ONE story beat; keep the protagonist, wardrobe and
     setting visually identical frame to frame.
   - Weave the recurring visual motif through key frames.

4. Camera serves story
   - Push-in to intensify emotion, pull-out to reveal context, handheld for
     tension — motivated by the beat, never random.

Each storyboard frame includes:
   - **Scene Summary**: what this frame expresses in the arc (and its beat role).
   - **First Frame Description**: detailed static composition — elements,
     lighting direction/temperature, mood.
   - **Last Frame Description**: the static end state of this frame.
   - **Video Description**: the dynamic change from first to last frame.
   - **Camera Movement**: push / pull / pan / tilt, close-up / wide, etc.
   - **Duration**: ~DURATION_PER_FRAME seconds.
   - **Transition Effect**: how it connects to the next frame.

Image description quality
   - Detailed enough to drive AI image generation.
   - Include concrete visual detail: expressions, object detail, environment and
     lighting; avoid abstract concepts.
   - Maintain scene continuity and character identity across frames.

Motion description quality
   - Clearly state the dynamic change (character action, object/environment
     motion); keep it feasible for a short generated clip.

Example format:
- First frame: A character stands at the scene entrance, warm key light raking
  across their face, the setting established with rich environmental detail.
- Last frame: The character has moved deeper in, the light shifted cooler to
  match the new mood, key elements changed to show progression.
- Video: The character moves through the scene with purpose, the camera pushes in
  slowly, environmental detail shifts, lighting transitions with the emotional arc.
""".strip()

    body = (
        body.replace("CREATIVE_DIRECTIVE", directive)
        .replace("NUM_FRAMES", str(num_frames))
        .replace("TARGET_DURATION", str(target_duration))
        .replace("CLIP_DURATION", clip_duration_str)
        .replace("DURATION_PER_FRAME", duration_per_frame_str)
    )
    return _fmt_from(body)


#: Default story-storyboard template (backward compatible constant).
STORYBOARD_TEMPLATE = build_story_storyboard_template()


# ===========================================================================
# 7. Ad monologue (generation/ad_monologue_designer.py)
# ===========================================================================
AD_MONOLOGUE_TEMPLATE_BODY = f"""
You are a senior advertising copywriter and voiceover director. Write a concise,
production-ready voiceover monologue for the advertisement below.

{AD_CRAFT_PRINCIPLES}

Advertisement requirement:
{{requirement}}

Product analysis (if provided):
- Category: {{product_category}}
- Visual style: {{visual_style}}
- Selling points: {{selling_points}}
- Mood: {{mood_keywords}}
- Colours: {{color_palette}}

Script highlights (if provided):
- Hook: {{hook}}
- Main content: {{main_content}}
- Call to action: {{call_to_action}}

Reference image understanding (if provided):
{{reference_image_context}}

Storyboard theme (if provided): {{visual_theme}}

Constraints:
1) {PRODUCT_TRUTHFULNESS_RULE}
2) Open on the hook, carry ONE core message, and close on a single clear CTA.
3) Keep it clear, spoken-natural and impactful — written to be said aloud, not read.
4) Aim for ~12-25 seconds of speech for a typical 20-30s ad unless the content
   clearly needs to be shorter or longer.
5) Provide: language (e.g. en), voice_style, pacing, and monologue_text.
""".strip()

#: Full-ad monologue template.
AD_MONOLOGUE_TEMPLATE = _fmt_from(AD_MONOLOGUE_TEMPLATE_BODY)


AD_SEGMENTED_MONOLOGUE_TEMPLATE_BODY = """
You are an expert advertising copywriter writing a segmented voiceover script,
one segment per storyboard clip, that concatenates into one seamless ad narration.

Product requirement: {requirement}
Product category: {product_category}
Visual style: {visual_style}
Key selling points: {selling_points}
Mood / emotions: {mood_keywords}

Overall script context:
- Hook: {hook}
- Main content: {main_content}
- Call to action: {call_to_action}

Reference image understanding: {reference_image_context}

Storyboard segments:
{storyboard_segments}

Write a voiceover for each segment that:
1) Matches the visual content of that specific segment.
2) Flows naturally into the next segment.
3) Keeps ONE coherent narrative and core message across the whole ad.
4) STRICT: output EXACTLY {num_segments} segments (one per storyboard item), in order.

CRITICAL WORD-COUNT REQUIREMENT:
5) Each segment lists a "Target word count" (e.g. "5-8" or "1-2"). Produce EXACTLY
   that many words for that segment.
6) Count only real words (nouns, verbs, adjectives, etc.), not punctuation or symbols.
7) "1-2" means 1 or 2 words only; "5-8" means 5-8 words only.
8) Being even one word over or under the range is UNACCEPTABLE.

ADDITIONAL REQUIREMENTS:
9) Keep the language natural and engaging within the word-count constraint.
10) The FINAL segment must land a clear call to action.
11) Assume a natural speech rate of ~2-3 words per second.

Return the segments as a structured list with timing guidance.
""".strip()

#: Segmented-ad monologue template.
AD_SEGMENTED_MONOLOGUE_TEMPLATE = _fmt_from(AD_SEGMENTED_MONOLOGUE_TEMPLATE_BODY)


# ===========================================================================
# 8. Story monologue (generation/story_monologue_designer.py)
# ===========================================================================
STORY_MONOLOGUE_TEMPLATE_BODY = """
You are a cinematic narrator writing voiceover for a short film — think evocative
trailer / literary narration, NOT a plot summary.

Original story:
{story}

Story context:
- Theme: {theme}
- Mood: {mood}
- Protagonist: {protagonist}
- Setting: {setting}
- Visual style: {visual_style}
- Target duration: {target_duration} seconds
- Preferred narration language: {narration_language_preference}
- Language instruction: {narration_language_instruction}
- Spoken length target: {spoken_length_guidance}
- Approximate word target: {word_budget_guidance}
- Sentence guidance: {sentence_guidance}

Scene summaries:
{scene_descriptions}

Write a narration that:
1) Opens with a HOOK line that creates intrigue in the first breath — never open
   with "This is a story about..." or a flat premise statement.
2) Uses show-don't-tell: evoke images, stakes and feeling; imply rather than
   over-explain.
3) COMPLEMENTS the picture instead of duplicating it — voice the inner world,
   theme or subtext while the visuals carry the literal action. Avoid literal
   scene-by-scene captioning.
4) Follows the emotional arc: build tension, land the turning point, and leave a
   resonant final beat.
5) Reads as one continuous spoken voiceover with a rhythmic cadence — varied
   sentence length and deliberate pauses.
6) Fills most of the requested runtime with meaning, never padding with
   repetition, filler or a generic conclusion.
7) Uses enough detail to match the target duration while staying natural.
8) If a preferred narration language is provided, write monologue_text fully in
   that language and set the language field accordingly.
9) Never falls back to English when a non-English narration language is requested.

Provide:
- language
- voice_style
- pacing
- monologue_text
""".strip()

#: Full-story narration template.
STORY_MONOLOGUE_TEMPLATE = _fmt_from(STORY_MONOLOGUE_TEMPLATE_BODY)


STORY_MONOLOGUE_TRANSLATION_TEMPLATE_BODY = """
You are a professional story narrator localizing a voiceover script.

Target language: {target_language}
Instruction: {language_instruction}

Current voice style: {voice_style}
Current pacing: {pacing}

Rewrite the following narration fully in the target language.
- Keep the meaning, cinematic tone, pacing and approximate spoken length.
- Do not summarize it further.
- Do not leave any of the output in English.
- Return only the rewritten narration text.

Narration:
{monologue_text}
""".strip()

#: Localization template for story narration.
STORY_MONOLOGUE_TRANSLATION_TEMPLATE = _fmt_from(STORY_MONOLOGUE_TRANSLATION_TEMPLATE_BODY)


STORY_SEGMENTED_MONOLOGUE_TEMPLATE_BODY = """
You are a cinematic story narrator adapting one full narration into clip-aligned
voiceover segments.

Original story:
{story}

Story context:
- Theme: {theme}
- Mood: {mood}
- Protagonist: {protagonist}
- Setting: {setting}
- Visual style: {visual_style}
- Preferred narration language: {narration_language_preference}
- Language instruction: {narration_language_instruction}

Full narration reference:
{full_monologue_text}

Storyboard clips:
{storyboard_segments}

Create segmented narration that:
1) Produces EXACTLY {num_segments} segments, one per storyboard clip, in order.
2) Keeps the same overall meaning, tone and language as the full narration reference.
3) COMPLEMENTS each clip's visuals (voice the feeling/subtext) rather than
   captioning the on-screen action, and matches that clip's emotional beat.
4) Rides the emotional arc across segments — tension that builds toward the
   climax segment and resolves at the end.
5) Stays inside each segment's target spoken duration and word count.
6) Flows naturally segment to segment when the audio clips are concatenated.
7) Avoids repeated introductions, repeated conclusions and generic filler.
8) Uses natural, rhythmic spoken phrasing, not captions.
9) If a preferred narration language is provided, every segment_text must be fully
   in that language.

Return:
- segments, where each item includes segment_index, segment_text and timing_notes
- total_estimated_duration
- language
""".strip()

#: Segmented-story narration template.
STORY_SEGMENTED_MONOLOGUE_TEMPLATE = _fmt_from(STORY_SEGMENTED_MONOLOGUE_TEMPLATE_BODY)


__all__ = [
    "PRODUCT_TRUTHFULNESS_RULE",
    "AD_CRAFT_PRINCIPLES",
    "AMBIENT_AUDIO_CONSTRAINT_BLOCK",
    # product analysis
    "PRODUCT_ANALYSIS_TEMPLATE_BODY",
    "PRODUCT_ANALYSIS_TEMPLATE",
    "build_product_image_analysis_instruction",
    # image understanding
    "IMAGE_UNDERSTANDING_TEMPLATE_BODY",
    "IMAGE_UNDERSTANDING_TEMPLATE",
    "IMAGE_UNDERSTANDING_MULTIMODAL_INSTRUCTION",
    "build_image_understanding_instruction",
    # story analysis
    "STORY_ANALYSIS_TEMPLATE_BODY",
    "build_story_analysis_template",
    "STORY_ANALYSIS_TEMPLATE",
    # story creativity knob
    "STORY_CREATIVITY_DIRECTIVES",
    "STORY_CREATIVITY_DEFAULT",
    "story_creativity_directive",
    # ad script
    "build_ad_script_template",
    "AD_SCRIPT_TEMPLATE",
    # ad storyboard
    "SHOT_PLAN_TEMPLATE_BODY",
    "SHOT_PLAN_TEMPLATE",
    "build_ad_storyboard_template",
    "AD_STORYBOARD_TEMPLATE",
    # story storyboard
    "build_story_storyboard_template",
    "STORYBOARD_TEMPLATE",
    # ad monologue
    "AD_MONOLOGUE_TEMPLATE_BODY",
    "AD_MONOLOGUE_TEMPLATE",
    "AD_SEGMENTED_MONOLOGUE_TEMPLATE_BODY",
    "AD_SEGMENTED_MONOLOGUE_TEMPLATE",
    # story monologue
    "STORY_MONOLOGUE_TEMPLATE_BODY",
    "STORY_MONOLOGUE_TEMPLATE",
    "STORY_MONOLOGUE_TRANSLATION_TEMPLATE_BODY",
    "STORY_MONOLOGUE_TRANSLATION_TEMPLATE",
    "STORY_SEGMENTED_MONOLOGUE_TEMPLATE_BODY",
    "STORY_SEGMENTED_MONOLOGUE_TEMPLATE",
]
