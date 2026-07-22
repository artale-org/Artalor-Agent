# -----------------------------------------------------------------------------
# © 2026 Artalor
# Artalor Project — All rights reserved.
# Licensed for personal and educational use only.
# Commercial use or redistribution prohibited.
# See LICENSE.md for full terms.
# -----------------------------------------------------------------------------

"""OpenAI Images provider (W4 / Direction E).

Handles ``dall-e*`` / ``gpt*`` image models via the OpenAI SDK. The generation
call is wrapped in W1's :func:`modules.tools.reliability.call_external` (breaker +
concurrency slot + retry) rather than a bespoke loop; content-policy retry with a
filtered prompt is preserved from the old ``_gpt_gen``.
"""

from __future__ import annotations

from typing import Optional

from modules.infra import CircuitOpenError
from modules.tools.reliability import call_external
from modules.tools.utils import filter_description
from modules.providers.base import GenerationRequest, Kind, Provider


class OpenAIImagesProvider(Provider):
    """Image generation/edit via the OpenAI Images API."""

    name = "openai"

    def supports(self, model: str, kind: Kind) -> bool:
        """Own ``dall-e*`` / ``gpt*`` models for the image kind."""
        if kind != "image":
            return False
        m = (model or "").lower()
        return m.startswith("dall-e") or m.startswith("gpt")

    def generate(self, request: GenerationRequest) -> Optional[str]:
        """Return a generated image URL, or ``None`` on failure."""
        from openai import OpenAI, BadRequestError

        model = request.model
        prompt = request.prompt or ""
        ref_paths = self._as_list(request.reference_images)
        client = OpenAI()

        if ref_paths:
            consistency_instruction = (
                " Maintain EXACT product consistency with reference image: "
                "same shape, colors, materials, distinctive features, brand elements. "
                "Do NOT modify the product appearance."
            )
            filtered_prompt = (
                filter_description(prompt + consistency_instruction)
                + " based on the reference image"
            )
            handles = [open(p, "rb") for p in ref_paths]
            image_arg = handles[0] if len(handles) == 1 else handles
            try:
                resp = call_external(
                    self.name,
                    client.images.edit,
                    model=model,
                    image=image_arg,
                    prompt=filtered_prompt,
                    n=1,
                    size="1024x1024",
                    max_retries=request.max_retries,
                )
                return resp.data[0].url
            except CircuitOpenError as e:
                print(f"⚠️  [OpenAIImagesProvider] circuit open: {e}")
                return None
            except BadRequestError as e:
                print(f"❌ [OpenAIImagesProvider] edit failed: {e}")
                return None
            except Exception as e:
                print(f"❌ [OpenAIImagesProvider] edit error: {e}")
                return None
            finally:
                for h in handles:
                    try:
                        h.close()
                    except Exception:
                        pass

        # No reference image: plain generation with content-policy fallback.
        def _gen(p):
            return client.images.generate(
                model=model, prompt=p, n=1, size="1024x1024", response_format="url"
            )

        try:
            resp = call_external(self.name, _gen, prompt, max_retries=request.max_retries)
            return resp.data[0].url
        except CircuitOpenError as e:
            print(f"⚠️  [OpenAIImagesProvider] circuit open: {e}")
            return None
        except BadRequestError as e:
            print(f"⚠️  [OpenAIImagesProvider] content policy violation: {e}")
            safe_prompt = filter_description(prompt)
            try:
                resp = call_external(self.name, _gen, safe_prompt, max_retries=request.max_retries)
                return resp.data[0].url
            except Exception as e2:
                print(f"❌ [OpenAIImagesProvider] safe-prompt retry failed: {e2}")
                return None
        except Exception as e:
            print(f"❌ [OpenAIImagesProvider] error: {e}")
            return None


__all__ = ["OpenAIImagesProvider"]
