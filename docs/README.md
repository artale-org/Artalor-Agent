# Artalor v1 — Documentation

Design & architecture docs for the Artalor v1 branch.

## Contents

- **[judge_flow.html](./judge_flow.html)** — When the LLM judge (planner reflection)
  and the VLM judge (Qwen3-VL quality critic) are triggered during a workflow,
  with flow diagrams for the full pipeline, the reflection loop, and the
  two-layer critic. Open the HTML file in a browser to view.

### LLM judge vs VLM judge (summary)

- **LLM judge (planner reflection)** — fires *inside* the planner nodes
  (`product_analysis`, `storyboard_design`, `segmented_monologue`): after a plan
  is generated it is self-scored 0–10; below threshold (default 7.0) it is
  regenerated with the critique, capped at `MAX_REFLECT` (default 2). Implemented
  in `domain_components/analysis/reflection.py`.
- **VLM judge (quality critic)** — fires as dedicated LangGraph nodes
  (`img_critic`, `video_critic`, `final_critic`) after the corresponding
  generation node. Deterministic checks run first (resolution / black-frame /
  duration / audio track); if they pass, a Replicate VLM (default
  `lucataco/qwen3-vl-8b-instruct`) scores consistency / prompt-alignment /
  video quality; low scores trigger a capped regenerate. Fail-safe: any critic
  error degrades to a neutral pass and never blocks video creation. Implemented
  in `domain_components/critics/`.
