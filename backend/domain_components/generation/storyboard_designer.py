# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

# refactored_architecture/2_business_components/generation/storyboard_designer.py
from pydantic import BaseModel, Field
from langchain_core.prompts import ChatPromptTemplate
from typing import List
import sys
import os

# Add infrastructure layer to path
sys.path.append(os.path.join(os.path.dirname(__file__), '../../modules'))
from modules.nodes.chat_node import ChatNode
from domain_components.analysis.reflection import reflect_and_improve
from domain_components.prompts.text_prompts import (
    build_story_storyboard_template,
    STORYBOARD_TEMPLATE,
)

# 1. Output data structure definition
class StoryboardFrame(BaseModel):
    frame_id: int = Field(description="Frame number")
    scene_summary: str = Field(description="Scene summary description")
    first_image_description: str = Field(description="First frame image description, detailed static scene")
    last_image_description: str = Field(description="Last frame image description, detailed static scene")
    video_description: str = Field(description="Video action description, from first to last frame dynamics")
    camera_movement: str = Field(description="Camera movement description")
    duration: str = Field(description="Duration")
    transition: str = Field(description="Transition effect")

class StoryboardResult(BaseModel):
    total_frames: int = Field(description="Total number of frames")
    overall_style: str = Field(description="Overall visual style")
    storyboard_frames: List[StoryboardFrame] = Field(description="Storyboard frames list")

# 2. Story-storyboard template builder (delegates to the central prompts package).
def create_story_storyboard_template(target_duration: int = 60, video_duration_per_clip: float = 8.0, creativity=None) -> ChatPromptTemplate:
    """Create the story-storyboard template (delegates to prompts pkg).

    Args:
        target_duration: Target total video duration in seconds (default: 60).
        video_duration_per_clip: Duration of each generated clip in seconds (default: 8.0).

    Returns:
        A ``ChatPromptTemplate`` configured for the target duration.
    """
    return build_story_storyboard_template(target_duration, video_duration_per_clip, creativity=creativity)

# Legacy static template (kept for backward compatibility; imported from prompts pkg).

# 3. Business component class
class StoryboardDesigner:
    """Storyboard design business component - self-contained node, template, structure"""
    
    # Input-output mapping configuration
    INPUT_MAPPING = {
        'story_content': ['story', 'story_content', 'story_text', 'content'],
        'scene_descriptions': ['scene', 'scene_descriptions', 'scenes', 'analyzed_scenes'],
        'visual_style': ['visual_style', 'visual_style_suggestion', 'style'],
        'target_duration': ['target_duration'],  # Target total video duration
        'video_duration_per_clip': ['video_duration_per_clip']  # Duration per video clip from model
    }
    
    OUTPUT_MAPPING = {
        'storyboard_frames': 'storyboard',  # Maintain compatibility
        'total_frames': 'frame_count',
        'overall_style': 'final_style'
    }
    
    @classmethod
    def create_node(cls, name: str, task_path: str, **config) -> ChatNode:
        """Factory method: create storyboard design node"""
        node = ChatNode(name, task_path)

        # Story creativity knob (faithful/balanced/bold, default balanced)
        story_creativity = config.get('story_creativity') or config.get('creativity')
        
        # Configure node (template will be created dynamically in custom_run)
        node.output_structure = StoryboardResult
        
        # Custom run logic
        def custom_run(inputs):
            # Input mapping processing
            story_content = cls._map_input(inputs, 'story_content')
            scene_descriptions = cls._map_input(inputs, 'scene_descriptions')
            visual_style = cls._map_input(inputs, 'visual_style')
            
            if not scene_descriptions:
                raise ValueError("No scene descriptions found in inputs")
            
            # Get target duration and video clip duration from inputs
            target_duration = cls._map_input(inputs, 'target_duration')
            if target_duration is None:
                target_duration = 60  # Default to 60 seconds
            else:
                try:
                    target_duration = int(target_duration)
                except (ValueError, TypeError):
                    target_duration = 60
            
            video_duration_per_clip = cls._map_input(inputs, 'video_duration_per_clip')
            if video_duration_per_clip is None:
                video_duration_per_clip = 8.0  # Default to 8 seconds
            else:
                try:
                    video_duration_per_clip = float(video_duration_per_clip)
                except (ValueError, TypeError):
                    video_duration_per_clip = 8.0
            
            # Create dynamic prompt template based on target duration and video clip duration
            dynamic_template = create_story_storyboard_template(target_duration, video_duration_per_clip, creativity=story_creativity)
            
            # Format scene descriptions
            if isinstance(scene_descriptions, list):
                scene_text = '\n'.join([f"{i+1}. {scene}" for i, scene in enumerate(scene_descriptions)])
            else:
                scene_text = str(scene_descriptions)
            
            # Call LLM with dynamic template, wrapped in a bounded, fail-safe reflection loop.
            structured_model = node.chat_model.with_structured_output(node.output_structure)
            prompt_inputs = {
                'story_content': story_content or 'Not provided',
                'scene_descriptions': scene_text,
                'visual_style': visual_style or 'Not specified'
            }

            def generate(feedback):
                inputs_for_call = dict(prompt_inputs)
                if feedback:
                    inputs_for_call['visual_style'] = (
                        f"{inputs_for_call['visual_style']}\n\nREVISION FEEDBACK:\n{feedback}"
                    )
                result = (dynamic_template | structured_model).invoke(inputs_for_call)
                return result.model_dump() if hasattr(result, 'model_dump') else result

            result = reflect_and_improve(
                kind='storyboard_design',
                generate=generate,
                chat_model=node.chat_model,
                context_text=(
                    f"Story: {story_content}\n"
                    f"Scenes:\n{scene_text}\n"
                    f"Target ~{target_duration}s"
                ),
            )

            # Output mapping processing
            output = cls._map_output(result)
            return output
        
        node.run = custom_run
        return node
    
    @classmethod
    def _map_input(cls, inputs: dict, target_field: str):
        """Input field mapping"""
        possible_fields = cls.INPUT_MAPPING.get(target_field, [target_field])
        for field in possible_fields:
            if field in inputs and inputs[field]:
                return inputs[field]
        return None
    
    @classmethod  
    def _map_output(cls, result: dict) -> dict:
        """Output field mapping"""
        mapped_result = {}
        for source_field, target_field in cls.OUTPUT_MAPPING.items():
            if source_field in result:
                mapped_result[target_field] = result[source_field]
        
        return {**result, **mapped_result} 


# ============================================================================
# LangChain Agent Tool Version
# ============================================================================

from langchain_core.tools import BaseTool
from langchain_core.callbacks import CallbackManagerForToolRun
from typing import Optional
import json

class StoryboardDesignInput(BaseModel):
    """Input parameters for storyboard design tool"""
    scene_descriptions: str = Field(description="Scene descriptions or story breakdown")
    visual_style: Optional[str] = Field(default=None, description="Visual style preference (optional)")

class StoryboardDesignerTool(BaseTool):
    """Storyboard design tool - Create detailed storyboards for video production"""
    
    name: str = "storyboard_designer"
    description: str = """
    Professional storyboard design tool for video production. Creates detailed storyboards with:
    - Frame-by-frame scene breakdowns
    - First and last frame image descriptions
    - Video action descriptions
    - Camera movement specifications
    - Duration estimates
    - Transition effects
    
    This tool converts story scenes into production-ready storyboards for image and video generation.
    """
    args_schema: type = StoryboardDesignInput
    
    def _run(
        self,
        scene_descriptions: str,
        visual_style: Optional[str] = None,
        run_manager: Optional[CallbackManagerForToolRun] = None,
    ) -> str:
        """Execute storyboard design"""
        try:
            print(f"🎬 [StoryboardDesignerTool] Starting storyboard design...")
            print(f"🎬 [StoryboardDesignerTool] Scene descriptions: {scene_descriptions[:100]}...")
            
            # Prepare input data
            input_data = {
                'scene_descriptions': scene_descriptions,
                'visual_style': visual_style or "Create freely based on story content"
            }
            
            # Create temporary node for storyboard design (reuse single node impl; no cache writes)
            designer = StoryboardDesigner()
            node = designer.create_node("temp_storyboard_designer", ".")
            node.enable_cache = False
            
            # Execute storyboard design
            result = node.run(input_data)
            
            # Format storyboard frames for better readability
            frames_summary = []
            if 'storyboard_frames' in result:
                for frame in result['storyboard_frames']:
                    if isinstance(frame, dict):
                        frame_text = f"Frame {frame.get('frame_id', '?')}: {frame.get('scene_summary', '')}"
                        frames_summary.append(frame_text)
                    else:
                        frames_summary.append(str(frame))
            
            # Format output for better readability
            formatted_result = {
                "storyboard_summary": f"Storyboard design completed with {result.get('total_frames', 0)} frames",
                "total_frames": result.get('total_frames', 0),
                "overall_style": result.get('overall_style', 'Not specified'),
                "frames_summary": frames_summary,
                "production_ready": "Yes - includes detailed image and video descriptions",
                "raw_data": result  # Full data for other tools to use
            }
            
            success_msg = f"✅ Storyboard design completed successfully!\n{json.dumps(formatted_result, indent=2, ensure_ascii=False)}"
            print(f"🎬 [StoryboardDesignerTool] Storyboard design completed")
            return success_msg
            
        except Exception as e:
            error_msg = f"❌ Error occurred during storyboard design: {str(e)}"
            print(f"🎬 [StoryboardDesignerTool] {error_msg}")
            return error_msg 