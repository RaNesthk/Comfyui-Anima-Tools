import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from anima_character_previews import cache_path, compress_to_webp, save_cached_preview


class FakeImage:
    def __init__(self):
        self.saved_options = None
        self.thumbnail_size = None
        self.mode = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def getbands(self):
        return ("R", "G", "B")

    def convert(self, mode):
        self.mode = mode
        return self

    def thumbnail(self, size, resample):
        self.thumbnail_size = (size, resample)

    def save(self, output, **options):
        self.saved_options = options
        output.write(b"RIFFxxxxWEBPcompressed")


class CharacterPreviewCacheTests(unittest.TestCase):
    def test_compresses_to_bounded_lossy_webp(self):
        image = FakeImage()
        image_module = types.ModuleType("PIL.Image")
        image_module.open = lambda _: image
        image_module.Resampling = types.SimpleNamespace(LANCZOS="lanczos")
        image_ops_module = types.ModuleType("PIL.ImageOps")
        image_ops_module.exif_transpose = lambda source: source
        pil_module = types.ModuleType("PIL")
        pil_module.Image = image_module
        pil_module.ImageOps = image_ops_module

        with patch.dict(sys.modules, {
            "PIL": pil_module,
            "PIL.Image": image_module,
            "PIL.ImageOps": image_ops_module,
        }):
            result = compress_to_webp(b"source image")

        self.assertTrue(result.startswith(b"RIFF"))
        self.assertEqual(result[8:12], b"WEBP")
        self.assertEqual(image.mode, "RGB")
        self.assertEqual(image.thumbnail_size, ((512, 512), "lanczos"))
        self.assertEqual(image.saved_options, {"format": "WEBP", "quality": 72, "method": 6})

    def test_persists_webp_by_hashed_key_and_prunes_oldest_when_over_limit(self):
        with tempfile.TemporaryDirectory() as temporary:
            cache_dir = Path(temporary)
            first = save_cached_preview(cache_dir, "character||series", b"RIFFxxxxWEBPfirst", max_bytes=1024)
            second = save_cached_preview(cache_dir, "another||series", b"RIFFxxxxWEBPsecond", max_bytes=1024)
            first.touch()
            os.utime(first, (1, 1))
            third = save_cached_preview(cache_dir, "third||series", b"RIFFxxxxWEBPthird", max_bytes=20)

            self.assertFalse(first.exists())
            self.assertFalse(second.exists())
            self.assertTrue(third.exists())
            self.assertEqual(second, cache_path(cache_dir, "another||series"))
            self.assertNotIn("another", second.name)

    def test_rejects_non_webp_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(ValueError, "only WebP"):
                save_cached_preview(Path(temporary), "key", b"not an image")


if __name__ == "__main__":
    unittest.main()
