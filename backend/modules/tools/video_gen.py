# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

import requests
import json
import base64
import mimetypes
from modules.tools.utils import load_env, ProgressIndicator
import os
import time
from datetime import datetime
import replicate
from modules.infra import poll_until, PollTimeout, CircuitOpenError
from modules.tools.reliability import (
    make_abort_check,
    call_external,
    run_replicate_prediction,
)
from domain_components.prompts.video_prompts import enrich_video_prompt
try:
    import fal_client
except Exception:
    fal_client = None

load_env()

# Cache for models config
_MODELS_CONFIG_CACHE = None

def _get_model_input_schema(model_name):
    """Retrieve input schema for a model from models_config.json.

    W4: delegates to the shared ``modules.providers.keymap`` store so this loader
    is not duplicated across the tools. Thin wrapper kept for backward compat.
    """
    from modules.providers import keymap
    return keymap.get_input_schema(model_name)


def _get_model_input_schema_legacy(model_name):
    """(Deprecated) original in-file loader, retained for reference only."""
    global _MODELS_CONFIG_CACHE
    if _MODELS_CONFIG_CACHE is None:
        try:
            # Try standard path first
            config_path = os.path.join(os.getcwd(), 'config', 'models_config.json')
            if not os.path.exists(config_path):
                # Fallback: try relative to this file
                current_dir = os.path.dirname(os.path.abspath(__file__))
                config_path = os.path.join(current_dir, '..', '..', 'config', 'models_config.json')
            
            if os.path.exists(config_path):
                with open(config_path, 'r', encoding='utf-8') as f:
                    _MODELS_CONFIG_CACHE = json.load(f)
            else:
                _MODELS_CONFIG_CACHE = {}
        except Exception as e:
            print(f"⚠️ Warning: Failed to load models_config.json: {e}")
            _MODELS_CONFIG_CACHE = {}
            
    # Look up model in nested structure: models -> category -> model_name
    models_root = _MODELS_CONFIG_CACHE.get('models', {})
    if not models_root:
        return {}

    target_config = None
    
    # 1. Try exact match
    for category, models in models_root.items():
        if isinstance(models, dict) and model_name in models:
            target_config = models[model_name]
            break
    
    # 2. Try without version if exact match failed
    if not target_config:
        base_name = model_name.split(':')[0]
        for category, models in models_root.items():
            if isinstance(models, dict) and base_name in models:
                target_config = models[base_name]
                break
    
    if target_config:
        return target_config.get('input_keys', {})
        
    return {}


def get_base64_data(file_path):
    with open(file_path, "rb") as image_file:
        data = base64.b64encode(image_file.read()).decode('utf-8')
    return data


def _to_data_uri(file_path):
    """Convert a local file path to a data URI, leave URLs/data URIs untouched."""
    if not isinstance(file_path, str) or not file_path:
        return file_path
    if file_path.startswith(('data:', 'http://', 'https://')):
        return file_path
    if not os.path.exists(file_path):
        return file_path

    mime, _ = mimetypes.guess_type(file_path)
    if not mime:
        mime = 'application/octet-stream'

    with open(file_path, "rb") as input_file:
        data = base64.b64encode(input_file.read()).decode('utf-8')
    return f"data:{mime};base64,{data}"


def _serialize_local_file_inputs(inputs, input_keys):
    """Convert local file paths in model inputs to data URIs based on schema."""
    if not input_keys:
        return inputs

    serialized_inputs = dict(inputs)
    for key, value in list(serialized_inputs.items()):
        schema = input_keys.get(key, {})
        schema_type = schema.get('type')

        if schema_type == 'string' and isinstance(value, str):
            serialized_inputs[key] = _to_data_uri(value)
        elif schema_type in ('array', 'list[string]') and isinstance(value, (list, tuple)):
            serialized_inputs[key] = [_to_data_uri(item) for item in value]

    return serialized_inputs


def _kling_video_gen(prompt, start_image_path, end_image_path, model='kling-v1-5', *,
                     max_retries=None, should_abort=None):
    from modules.tools.kling_get_api_key import get_kling_image_api_key
    api_key = get_kling_image_api_key()

    # Validate and fill missing images
    valid_start = start_image_path if start_image_path and os.path.exists(start_image_path) else None
    valid_end = end_image_path if end_image_path and os.path.exists(end_image_path) else None
    
    if valid_start is None and valid_end is None:
        print(f"❌ [kling_video_gen] No valid images provided")
        return None
    
    # Fill missing image with the available one
    if valid_start is None:
        print(f"⚠️  [kling_video_gen] start_image missing, using end_image as fallback")
        valid_start = valid_end
    elif valid_end is None:
        print(f"⚠️  [kling_video_gen] end_image missing, using start_image as fallback")
        valid_end = valid_start

    # ------ request ------
    # model = "kling-v2"

    url = "https://api.klingai.com/v1/videos/image2video"
    data = {
        "model_name": model,  # kling-v1, kling-v1-5, kling-v1-6
        "prompt": prompt,  # max 2500
        # "negative_prompt": "",
        'mode': 'pro',
        'cfg_scale': 0.5,
        'duration': 5,
        "image": get_base64_data(valid_start),
        "image_tail": get_base64_data(valid_end),
        # todo: dynamic_masks, camera_control
    }
    # print(data['prompt'])
    payload = json.dumps(data)
    headers = {
        'Authorization': 'Bearer ' + api_key,
        'Content-Type': 'application/json',
    }

    # Create the generation task with retry + concurrency + breaker.
    def _create():
        resp = requests.request("POST", url, headers=headers, data=payload)
        print(resp.text)
        resp_json = resp.json()
        if 'data' not in resp_json or not resp_json['data'].get('task_id'):
            raise ConnectionError(f"Kling video create failed: {resp.text}")
        return resp_json['data']['task_id']

    try:
        task_id = call_external('kling', _create, max_retries=max_retries)
    except CircuitOpenError as e:
        print(f"\u26a0\ufe0f  [video_gen] Kling circuit open: {e}")
        return
    except Exception as e:
        print(f"\u274c [video_gen] Kling create request failed: {e}")
        return
    print("request succ, task id:" + task_id)

    # query
    query_url = f"https://api.klingai.com/v1/videos/image2video/{task_id}"
    query_headers = {
        'Authorization': 'Bearer ' + api_key,
        'Content-Type': 'application/json'
    }

    abort_check = make_abort_check(should_abort=should_abort)
    pi = ProgressIndicator(f'[video_gen] kling:{task_id}')

    def _poll():
        resp = requests.request("GET", query_url, headers=query_headers)
        return resp.json()

    def _status(rj):
        return rj.get('data', {}).get('task_status')

    def _done(rj):
        st = _status(rj)
        if st not in ('succeed', 'failed'):
            pi.next_print(f"status:{st}")
        return st == 'succeed'

    def _failed(rj):
        return _status(rj) == 'failed'

    try:
        response_json = poll_until(
            _poll,
            _done,
            is_failed=_failed,
            should_abort=abort_check,
            status_of=_status,
            max_wait=None,
            interval=0.5,
        )
    except PollTimeout as e:
        print(f"\n\u23f1\ufe0f  [video_gen] Kling polling timed out: {e}")
        return
    except RuntimeError as e:
        print(f"\n\u274c [video_gen] Kling generation aborted/failed: {e}")
        return

    print(f"\r[video_gen] {task_id} succ...")
    results = {d['id']: d['url'] for d in response_json['data']['task_result']['videos']}
    results = sorted(results.items(), key=lambda x: x[0])
    return [r[1] for r in results][0]  # single as default


def _replicate_gen(prompt, start_image_path, end_image_path, model, **kwargs):
    inputs = {'prompt': prompt, **kwargs}  # Include model parameters from kwargs

    # Get model-specific keys from config
    input_keys = _get_model_input_schema(model)
    
    start_key = None
    end_key = None
    
    if input_keys:
        # Strategy 1: Fuzzy match from config
        # First frame keywords (check both underscore and space versions)
        for key, definition in input_keys.items():
            key_lower = key.lower()
            desc_lower = definition.get('description', '').lower()
            # Check strict first frame keywords with both underscore and space versions
            keywords = ['first_frame', 'first frame', 'start_image', 'start image', 'start_frame', 'start frame', 'initial_image', 'initial image']
            if any(kw in key_lower or kw in desc_lower for kw in keywords):
                start_key = key
                break
        
        # If no strict match, try generic 'image' if it looks like a single-image-input model
        if not start_key:
            # Check specific known keys like 'image' or 'input_image'
            for key in ['input_image', 'image', 'source_image']:
                if key in input_keys:
                    start_key = key
                    break
            
        # Last frame keywords (check both underscore and space versions)
        for key, definition in input_keys.items():
            key_lower = key.lower()
            desc_lower = definition.get('description', '').lower()
            keywords = ['last_frame', 'last frame', 'end_image', 'end image', 'end_frame', 'end frame', 'tail_image', 'tail image']
            if any(kw in key_lower or kw in desc_lower for kw in keywords):
                end_key = key
                break
    else:
        # Strategy 2: Fallback heuristics (if config not found)
        # Just default to unified keys and hope the model (or API wrapper) understands
        start_key = 'first_frame'
        end_key = 'last_frame'

    # Inject images using the discovered keys
    if start_image_path and os.path.exists(start_image_path):
        if start_key:
            inputs[start_key] = _to_data_uri(start_image_path)
            # print(f"   Start image mapped to key: {start_key}")

    if end_image_path and os.path.exists(end_image_path):
        if end_key:
            inputs[end_key] = _to_data_uri(end_image_path)
            # print(f"   End image mapped to key: {end_key}")
        
    # Cleanup generic keys that might confuse the API
    # Only remove them if they are NOT the keys we just decided to use
    # Also avoid removing keys that are not file paths (e.g. booleans/ints)
    for generic in ['first_frame', 'last_frame', 'start_image', 'end_image', 'image', 'input_image']:
        if generic in inputs and generic != start_key and generic != end_key:
            val = inputs[generic]
            # Only remove if it holds a path string (heuristic to avoid deleting valid params)
            if isinstance(val, str) and (val.endswith('.png') or val.endswith('.jpg') or '/' in val):
                 inputs.pop(generic, None)

    inputs = _serialize_local_file_inputs(inputs, input_keys)

    try:
        return run_replicate_prediction(
            model,
            inputs,
            label='video_gen',
            max_retries=max_retries,
            should_abort=should_abort,
        )
    except CircuitOpenError as e:
        print(f"⚠️  [video_gen] Circuit open for replicate: {e}")
        return None


def _fal_extract_first_url(result) -> str:
    try:
        if isinstance(result, str):
            return result
        if isinstance(result, dict):
            if 'video' in result and isinstance(result['video'], dict) and 'url' in result['video']:
                return result['video']['url']
            if 'videos' in result and isinstance(result['videos'], list) and len(result['videos']) > 0:
                v0 = result['videos'][0]
                if isinstance(v0, dict) and 'url' in v0:
                    return v0['url']
                if isinstance(v0, str):
                    return v0
    except Exception:
        pass
    return None


def _fal_gen(prompt, start_image_path, end_image_path, model):
    if fal_client is None:
        print("⚠️ [video_gen] fal-client not installed; please add 'fal-client' to requirements and install.")
        return None
    arguments = {
        'prompt': prompt,
    }
    # Attach images as data URIs if present
    try:
        import mimetypes, base64
        def _to_data_uri(p):
            if not p or not os.path.exists(p):
                return None
            mime, _ = mimetypes.guess_type(p)
            if not mime:
                mime = 'image/png'
            with open(p, 'rb') as f:
                b64 = base64.b64encode(f.read()).decode('utf-8')
            return f"data:{mime};base64,{b64}"
        start_uri = _to_data_uri(start_image_path)
        end_uri = _to_data_uri(end_image_path)
        if start_uri and end_uri:
            arguments['images'] = [start_uri, end_uri]
        elif start_uri:
            arguments['image_url'] = start_uri
        elif end_uri:
            arguments['image_url'] = end_uri
    except Exception:
        pass

    def _on_update(update):
        try:
            if hasattr(update, 'logs'):
                for log in update.logs:
                    msg = log.get('message') if isinstance(log, dict) else None
                    if msg:
                        print(f"[fal:video] {msg}")
        except Exception:
            pass

    try:
        result = fal_client.subscribe(
            model,
            arguments=arguments,
            with_logs=True,
            on_queue_update=_on_update,
        )
        return _fal_extract_first_url(result)
    except Exception as e:
        print(f"❌ [video_gen] Fal generation failed: {str(e)}")
        return None

def generate_video(prompt, start_image_path, end_image_path, model='kwaivgi/kling-v1.6-pro', file_path=None, **kwargs):
    # Reliability controls (optional, backward compatible). ``max_retries``
    # threads the config's global_settings.max_retries; ``should_abort`` is a
    # cooperative-stop predicate. Popped so they never leak into model inputs.
    max_retries = kwargs.pop('max_retries', None)
    should_abort = kwargs.pop('should_abort', None)

    # V2: prompt-text construction is centralized in the prompts package. The
    # storyboard designer already authors the ambient-sound-only constraint into
    # ``video_description``; this optional, idempotent pass can reinforce it when a
    # caller opts in via ``ensure_ambient_audio=True``. It defaults to OFF so the
    # forwarded prompt is byte-for-byte unchanged for every existing call site.
    ensure_ambient_audio = kwargs.pop('ensure_ambient_audio', False)
    prompt = enrich_video_prompt(prompt, ensure_ambient=ensure_ambient_audio)

    # Check if converted keys are in kwargs (from key conversion)
    # If so, we don't need start_image_path/end_image_path parameters
    start_frame_keys = ['first_frame', 'start_image', 'image', 'first_frame_image']
    end_frame_keys = ['last_frame', 'end_image', 'last_frame_image', 'end_frame_image']
    has_converted_start = any(k in kwargs for k in start_frame_keys)
    has_converted_end = any(k in kwargs for k in end_frame_keys)
    
    # Validate that we have at least one image (either as parameters or in kwargs)
    if not start_image_path and not end_image_path and not has_converted_start and not has_converted_end:
        raise ValueError("At least one image (start_image_path or end_image_path) is required")
    
    # For models that only support single image, ensure we have at least one valid image
    if model == 'wavespeedai/wan-2.1-i2v-480p':
        # Use the available image (prefer start_image if both exist)
        # Prioritize kwargs if present (handled by _replicate_gen later, but we check here for validation)
        
        # Check if we have start image in kwargs
        has_start_in_kwargs = False
        for k in start_frame_keys:
            if k in kwargs and kwargs[k]:
                has_start_in_kwargs = True
                break
        
        # Check if we have end image in kwargs
        has_end_in_kwargs = False
        for k in end_frame_keys:
            if k in kwargs and kwargs[k]:
                has_end_in_kwargs = True
                break
                
        # Validation logic: check paths OR kwargs
        has_start = (start_image_path and os.path.exists(start_image_path)) or has_start_in_kwargs
        has_end = (end_image_path and os.path.exists(end_image_path)) or has_end_in_kwargs
        
        if has_start:
            pass # start image available
        elif has_end:
            # Only end image available, use it as start image if start_image_path is not set
            if not start_image_path and not has_start_in_kwargs:
                # If we have end_image_path but no start_image_path, swap
                # Note: If end image is in kwargs, _replicate_gen needs to handle it.
                # Here we just handle the positional arg case for simple calls.
                if end_image_path and os.path.exists(end_image_path):
                    start_image_path = end_image_path
        else:
            raise ValueError("No valid image file found for video generation")
    
    # W4: dispatch through the provider registry instead of a startswith chain.
    # The registry resolves model -> provider (kling/fal/replicate) with the same
    # ordering as before; each provider reuses W1's reliability layer
    # (call_external / run_replicate_prediction) and the explicit key mapping in
    # modules.providers.keymap. first_frame/last_frame either come in as
    # positional args or already-converted keys in kwargs (handled by the
    # provider's key mapping).
    from modules.providers import get_registry, GenerationRequest

    request = GenerationRequest(
        model=model,
        kind='video',
        prompt=prompt,
        first_frame=start_image_path,
        last_frame=end_image_path,
        params=dict(kwargs),
        max_retries=max_retries,
        should_abort=should_abort,
    )
    url = get_registry().generate(request)

    if url is not None:
        if file_path is None:
            path = '.'
            path = os.path.join(path, 'videos')
            os.makedirs(path, exist_ok=True)
            ts = datetime.utcnow().strftime("%Y%m%d%H%M%S")
            filename = f"video_{ts}.mp4"
            file_path = os.path.join(path, filename)

        data = requests.get(url, timeout=(10, 300)).content
        with open(file_path, "wb") as f:
            f.write(data)

        return file_path


if __name__ == '__main__':
    pass
