"""fal.ai image-to-3D adapter (default: ``fal-ai/trellis``).

Uploads the source image to fal.ai storage, invokes the configured image-to-3D
endpoint, downloads the resulting GLB mesh, and verifies its binary header.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import fal_client
import httpx

from config import get_settings
from inference.base import ProviderConfigError, ProviderError, validate_glb_file

_PLACEHOLDER_KEYS = {"", "your_fal_api_key_here"}


def _extract_mesh_url(result: Any) -> str | None:
    """Extract the GLB download URL from fal.ai image-to-3D responses."""
    if not isinstance(result, dict):
        return None

    for key in ("model_mesh", "mesh", "glb", "model"):
        entry = result.get(key)
        if isinstance(entry, dict) and isinstance(entry.get("url"), str):
            return entry["url"]
        if isinstance(entry, str) and entry.startswith(("http://", "https://")):
            return entry
    return None


class FalTrellisAdapter:
    """Provider adapter for fal.ai image-to-3D models such as ``fal-ai/trellis``."""

    name = "fal_trellis"

    def generate_glb(self, image_path: Path, output_path: Path) -> Path:
        settings = get_settings()
        if settings.fal_key in _PLACEHOLDER_KEYS:
            raise ProviderConfigError(
                "FAL_KEY is not configured. Set a valid fal.ai API key in backend/.env."
            )

        # Ensure fal_client picks up the key loaded from backend/.env.
        os.environ["FAL_KEY"] = settings.fal_key

        try:
            image_url = fal_client.upload_file(str(image_path))
            result = fal_client.subscribe(
                settings.fal_model,
                arguments={"image_url": image_url},
                with_logs=False,
            )
        except Exception as exc:
            raise ProviderError(
                f"fal.ai inference failed for model '{settings.fal_model}': {exc}"
            ) from exc

        mesh_url = _extract_mesh_url(result)
        if not mesh_url:
            raise ProviderError(
                f"fal.ai response did not include a GLB mesh URL. Payload: {result!r}"
            )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = output_path.with_suffix(".glb.part")

        try:
            with httpx.stream("GET", mesh_url, follow_redirects=True, timeout=120.0) as resp:
                resp.raise_for_status()
                with temp_path.open("wb") as handle:
                    for chunk in resp.iter_bytes():
                        handle.write(chunk)
            temp_path.replace(output_path)
        except Exception as exc:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)
            raise ProviderError(
                f"Failed to download generated GLB from fal.ai ({mesh_url}): {exc}"
            ) from exc

        validate_glb_file(output_path)
        return output_path
