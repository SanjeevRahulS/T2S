"""Swappable 3D inference provider package.

Exports ``generate_glb(image_path: str) -> str`` and selects the active adapter
from the ``PROVIDER`` setting in ``backend/.env``.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Callable

from config import get_settings
from inference.base import ProviderAdapter, ProviderConfigError, ProviderError
from inference.fal_trellis import FalTrellisAdapter
from inference.hf_space import HfSpaceAdapter

# Register one adapter factory per provider here to swap backends via .env.
PROVIDERS: dict[str, Callable[[], ProviderAdapter]] = {
    "fal_trellis": FalTrellisAdapter,
    "hf_space": HfSpaceAdapter,
}


def get_active_provider_name() -> str:
    """Return the configured ``PROVIDER`` identifier from ``.env``."""
    return get_settings().provider


def get_provider_adapter() -> ProviderAdapter:
    """Instantiate the provider adapter selected by ``PROVIDER`` in ``.env``."""
    provider_name = get_active_provider_name()
    factory = PROVIDERS.get(provider_name)
    if factory is None:
        supported = ", ".join(sorted(PROVIDERS))
        raise ProviderConfigError(
            f"Unsupported PROVIDER={provider_name!r}. Supported providers: {supported}"
        )
    return factory()


def generate_glb(image_path: str) -> str:
    """Convert an input object image into a GLB file and return its saved path.

    Args:
        image_path: Path to a PNG/JPG image on disk.

    Returns:
        Absolute string path to the generated ``.glb`` file inside ``backend/storage/``.

    Raises:
        FileNotFoundError: If ``image_path`` does not exist.
        ProviderConfigError: If ``PROVIDER`` or its API key is missing/invalid.
        ProviderError: If the upstream provider fails or returns an invalid GLB.
    """
    src_path = Path(image_path).resolve()
    if not src_path.is_file():
        raise FileNotFoundError(f"Input image not found: {src_path}")

    settings = get_settings()
    models_dir = settings.storage_dir / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    output_path = models_dir / f"{uuid.uuid4().hex}.glb"

    adapter = get_provider_adapter()
    saved_path = adapter.generate_glb(src_path, output_path)
    return str(saved_path)


__all__ = [
    "PROVIDERS",
    "ProviderConfigError",
    "ProviderError",
    "generate_glb",
    "get_active_provider_name",
    "get_provider_adapter",
]
