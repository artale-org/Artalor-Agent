# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

# 2_business_components/analysis/product_analyzer.py
from pydantic import BaseModel, Field
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.messages import HumanMessage
from typing import List, Optional
import sys
import os
import base64
import mimetypes

# Add infrastructure layer to path
sys.path.append(os.path.join(os.path.dirname(__file__), '../../modules'))
from modules.nodes.chat_node import ChatNode
from domain_components.analysis.reflection import reflect_and_improve

# 1. Output data structure definition
class ProductFeature(BaseModel):
    feature_name: str = Field(description="Feature name")
    feature_description: str = Field(description="Feature detailed description")
    visual_importance: int = Field(description="Visual importance score 1-10")

class ProductAnalysisResult(BaseModel):
    product_category: str = Field(description="Product category")
    visual_style: str = Field(description="Visual style")
    key_features: List[ProductFeature] = Field(description="Key features list")
    color_palette: List[str] = Field(description="Main colors")
    mood_keywords: List[str] = Field(description="Emotional keywords")
    target_audience: str = Field(description="Target audience")
    selling_points: List[str] = Field(description="Selling points")

# 2. Prompt template definition
PRODUCT_ANALYSIS_TEMPLATE = ChatPromptTemplate.from_template("""
You are a professional product analyst and marketing expert. Please carefully analyze the provided product requirement description and provide detailed product analysis for advertisement creation.

Product requirement description:
{requirement}

Please conduct the following analysis:

1. **Product Category Identification**: Determine the specific category and market positioning of the product
2. **Visual Style Analysis**: Analyze the overall visual style of the product (modern, classic, minimalist, luxury, etc.)
3. **Key Feature Extraction**: Identify the main visual features and unique selling points
   - Design characteristics
   - Material texture
   - Color coordination
   - Craftsmanship details
4. **Color Analysis**: Infer the main colors and color schemes of the product
5. **Emotional Keywords**: Summarize the emotions and atmosphere conveyed by the product (warm, elegant, energetic, etc.)
6. **Target Audience**: Analyze the target consumer group of the product
7. **Selling Points**: Summarize the core selling points and competitive advantages of the product

Requirements:
- Analysis should be specific and detailed, facilitating subsequent advertisement creative design
- Focus on visualizable features to guide image and video generation
- Emotional keywords should accurately reflect product character
- Selling points should highlight the unique value of the product
""")

# Instruction used when an actual product image is available. The requirement
# text is interpolated and the image(s) are attached as multimodal content parts
# (mirrors image_understander.py so analysis is grounded in the REAL product).
_IMAGE_ANALYSIS_INSTRUCTION = (
    "You are a professional product analyst and marketing expert. Analyze the "
    "ACTUAL product shown in the attached image(s) together with the requirement "
    "text below, and produce a detailed product analysis for advertisement "
    "creation. Ground every observation in what is actually visible in the image "
    "(shape, materials, colors, branding, distinctive features) rather than "
    "guessing from the text alone.\n\n"
    "Product requirement description:\n{requirement}\n\n"
    "Provide:\n"
    "1. Product category & market positioning (from the image)\n"
    "2. Visual style (modern / classic / minimalist / luxury, etc.)\n"
    "3. Key features with a visual_importance score 1-10 each (design, material, "
    "color, craftsmanship details you can actually see)\n"
    "4. Color palette (the real dominant colors of the product)\n"
    "5. Emotional keywords the product conveys\n"
    "6. Target audience\n"
    "7. Core selling points and competitive advantages\n\n"
    "Return structured JSON matching the schema."
)


# 3. Business component class
class ProductAnalyzer:
    """Product analysis business component - self-contained node, template, structure.

    v1: analysis is now grounded in the ACTUAL product image (the image is sent to
    the multimodal model, mirroring ``image_understander.py``) and refined through a
    bounded, fail-safe self-reflection loop (see ``reflection.py``).
    """

    # Input-output mapping configuration
    INPUT_MAPPING = {
        'requirement': ['ad_requirement', 'requirement', 'product_requirement'],
        'product_image': ['subject_image_path', 'product_image', 'image_path', 'subject_image']
    }

    OUTPUT_MAPPING = {
        'product_category': 'analyzed_category',
        'visual_style': 'product_style',
        'key_features': 'product_features',
        'color_palette': 'colors',
        'mood_keywords': 'mood',
        'target_audience': 'audience',
        'selling_points': 'selling_points'
    }

    # Reflection planner kind (used for critique focus + config overrides)
    REFLECT_KIND = 'product_analysis'

    @classmethod
    def create_node(cls, name: str, task_path: str, **config) -> ChatNode:
        """Factory method: create product analysis node."""
        node = ChatNode(name, task_path)

        # Configure node
        node.prompt_template = PRODUCT_ANALYSIS_TEMPLATE
        node.output_structure = ProductAnalysisResult

        # Custom run logic
        def custom_run(inputs):
            # Input mapping processing
            requirement = cls._map_input(inputs, 'requirement')
            if not requirement:
                raise ValueError("No requirement found in inputs")

            # Resolve valid product image paths (may be empty -> text-only fallback)
            image_paths = cls._resolve_image_paths(inputs)

            # Build the multimodal message once (image is now actually attached);
            # falls back to text-only prompt when no image is available.
            base_message = cls._build_analysis_message(requirement, image_paths)

            structured_model = node.chat_model.with_structured_output(node.output_structure)

            def generate(feedback):
                """First pass (feedback=None) or reflective regeneration."""
                message = base_message
                if feedback:
                    message = cls._with_feedback(base_message, feedback)
                result = structured_model.invoke([message])
                return result.model_dump() if hasattr(result, 'model_dump') else result

            # Bounded, fail-safe reflection loop grounded in the requirement text.
            result = reflect_and_improve(
                kind=cls.REFLECT_KIND,
                generate=generate,
                chat_model=node.chat_model,
                context_text=(
                    f"Requirement: {requirement}\n"
                    f"Product image provided: {'yes' if image_paths else 'no'}"
                ),
            )

            # Output mapping processing
            output = cls._map_output(result)
            return output

        node.run = custom_run
        return node

    # ------------------------------------------------------------------
    # Multimodal message construction (mirrors image_understander.py)
    # ------------------------------------------------------------------
    @classmethod
    def _resolve_image_paths(cls, inputs: dict) -> List[str]:
        """Return existing product image paths from inputs (order preserved)."""
        raw = cls._map_input(inputs, 'product_image')
        if not raw:
            return []
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, (list, tuple)):
            return []
        valid = []
        for p in raw:
            if isinstance(p, str) and p and os.path.exists(p):
                valid.append(p)
        return valid

    @classmethod
    def _build_analysis_message(cls, requirement: str, image_paths: List[str]) -> HumanMessage:
        """Build a HumanMessage; attaches the product image(s) when available."""
        if not image_paths:
            # Text-only fallback (no image available) — keep behaviour safe.
            text = PRODUCT_ANALYSIS_TEMPLATE.format(requirement=requirement)
            return HumanMessage(content=text)

        instruction = _IMAGE_ANALYSIS_INSTRUCTION.format(requirement=requirement)
        content_parts = [{'type': 'text', 'text': instruction}]
        for img_path in image_paths:
            mime, _ = mimetypes.guess_type(img_path)
            if mime is None:
                mime = 'image/png'
            with open(img_path, 'rb') as f:
                b64 = base64.b64encode(f.read()).decode('utf-8')
            content_parts.append({
                'type': 'image_url',
                'image_url': {'url': f"data:{mime};base64,{b64}"}
            })
        return HumanMessage(content=content_parts)

    @staticmethod
    def _with_feedback(message: HumanMessage, feedback: str) -> HumanMessage:
        """Return a copy of ``message`` with a reflection-feedback text block appended."""
        content = message.content
        feedback_part = {'type': 'text', 'text': f"\n\nREVISION FEEDBACK:\n{feedback}"}
        if isinstance(content, list):
            return HumanMessage(content=list(content) + [feedback_part])
        return HumanMessage(content=f"{content}\n\nREVISION FEEDBACK:\n{feedback}")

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

        return {**result, **mapped_result}


# ============================================================================
# LangChain Agent Tool Version
# ============================================================================
# NOTE (v1 consolidation): the tool below is a thin wrapper around the single
# ``ProductAnalyzer.create_node`` implementation above. There is no longer a
# duplicate analysis code path to maintain — the tool simply reuses the node.

from langchain_core.tools import BaseTool
from langchain_core.callbacks import CallbackManagerForToolRun
import json

class ProductAnalysisInput(BaseModel):
    """Input parameters for product analysis tool"""
    requirement: str = Field(description="Product requirement description or advertisement brief")
    product_image: Optional[str] = Field(
        default=None,
        description="Optional path to the actual product image (grounds the analysis).",
    )

class ProductAnalyzerTool(BaseTool):
    """Product analysis tool - Analyze product features and characteristics for advertisement creation"""

    name: str = "product_analyzer"
    description: str = """
    Professional product analysis tool for advertisement creation. Analyzes product requirements and provides:
    - Product category identification
    - Visual style analysis
    - Key feature extraction
    - Color palette analysis
    - Emotional keywords
    - Target audience identification
    - Core selling points

    This tool helps create targeted advertising content by understanding product characteristics.
    """
    args_schema: type = ProductAnalysisInput

    def _run(
        self,
        requirement: str,
        product_image: Optional[str] = None,
        run_manager: Optional[CallbackManagerForToolRun] = None,
    ) -> str:
        """Execute product analysis (delegates to the consolidated node impl)."""
        try:
            print(f"🔍 [ProductAnalyzerTool] Starting product analysis...")
            print(f"🔍 [ProductAnalyzerTool] Requirement: {requirement[:100]}...")

            # Reuse the single ProductAnalyzer node implementation (no duplication).
            node = ProductAnalyzer.create_node("temp_analyzer", ".")
            node.enable_cache = False

            tool_inputs = {'requirement': requirement}
            if product_image:
                tool_inputs['product_image'] = product_image
            result = node.run(tool_inputs)

            formatted_result = {
                "analysis_summary": f"Product analysis completed for: {requirement[:50]}...",
                "product_category": result.get('product_category', 'Not determined'),
                "visual_style": result.get('visual_style', 'Not specified'),
                "target_audience": result.get('target_audience', 'Not identified'),
                "selling_points": result.get('selling_points', []),
                "mood_keywords": result.get('mood_keywords', []),
                "color_palette": result.get('color_palette', []),
                "raw_data": result,  # Full data for other tools to use
            }

            success_msg = f"✅ Product analysis completed successfully!\n{json.dumps(formatted_result, indent=2, ensure_ascii=False)}"
            print(f"🔍 [ProductAnalyzerTool] Analysis completed")
            return success_msg

        except Exception as e:
            error_msg = f"❌ Error occurred during product analysis: {str(e)}"
            print(f"🔍 [ProductAnalyzerTool] {error_msg}")
            return error_msg
