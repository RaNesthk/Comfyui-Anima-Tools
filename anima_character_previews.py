from __future__ import annotations

import hashlib
import io
import os
import tempfile
from pathlib import Path


PREVIEW_MAX_DIMENSION = 512
PREVIEW_WEBP_QUALITY = 72
PREVIEW_CACHE_MAX_BYTES = 512 * 1024 * 1024


def cache_path(cache_dir: Path, key: str) -> Path:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return cache_dir / f"{digest}.webp"


def compress_to_webp(data: bytes) -> bytes:
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as source:
        if getattr(source, "is_animated", False):
            source.seek(0)
        image = ImageOps.exif_transpose(source)
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        image.thumbnail(
            (PREVIEW_MAX_DIMENSION, PREVIEW_MAX_DIMENSION),
            Image.Resampling.LANCZOS,
        )
        output = io.BytesIO()
        image.save(
            output,
            format="WEBP",
            quality=PREVIEW_WEBP_QUALITY,
            method=6,
        )
    return output.getvalue()


def _prune_cache(cache_dir: Path, keep: Path, max_bytes: int) -> None:
    entries = []
    total_bytes = 0
    for path in cache_dir.glob("*.webp"):
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        total_bytes += stat.st_size
        if path != keep:
            entries.append((stat.st_mtime, path, stat.st_size))

    for _, path, size in sorted(entries):
        if total_bytes <= max_bytes:
            break
        try:
            path.unlink()
            total_bytes -= size
        except FileNotFoundError:
            pass


def save_cached_preview(cache_dir: Path, key: str, data: bytes, max_bytes: int = PREVIEW_CACHE_MAX_BYTES) -> Path:
    if not data.startswith(b"RIFF") or data[8:12] != b"WEBP":
        raise ValueError("Preview cache accepts only WebP image data")

    cache_dir.mkdir(parents=True, exist_ok=True)
    destination = cache_path(cache_dir, key)
    descriptor, temporary_name = tempfile.mkstemp(prefix=".preview-", suffix=".tmp", dir=cache_dir)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    _prune_cache(cache_dir, destination, max_bytes)
    return destination
