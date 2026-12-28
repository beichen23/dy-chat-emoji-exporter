"""Quality-vs-size policy tests using synthetic noisy images (no fixtures)."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import random
import shutil
import tempfile
import unittest

from PIL import Image

from exporter.converter import (
    COMPRESSION_CUSTOM,
    COMPRESSION_QUALITY,
    COMPRESSION_SIZE,
    CompressionPolicy,
    convert_bytes_to_files,
)


class CompressionPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = random.Random(20261228)
        frames = [
            Image.frombytes(
                "RGBA",
                (128, 128),
                bytes(rng.randrange(256) for _ in range(128 * 128 * 4)),
            )
            for _ in range(32)
        ]
        buffer = BytesIO()
        frames[0].save(
            buffer,
            "WEBP",
            save_all=True,
            append_images=frames[1:],
            duration=[70] * 32,
            loop=0,
            lossless=True,
            method=2,
        )
        cls.animated_bytes = buffer.getvalue()
        rng = random.Random(7)
        static = Image.frombytes(
            "RGBA", (256, 256), bytes(rng.randrange(256) for _ in range(256 * 256 * 4))
        )
        buffer = BytesIO()
        static.save(buffer, "PNG")
        cls.static_bytes = buffer.getvalue()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="emoji_policy_test_"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def _convert(self, raw, name, limit, **kwargs):
        out, result = convert_bytes_to_files(raw, self.tmp / name, max_bytes=limit, **kwargs)
        self.assertTrue(out.is_file())
        self.assertEqual(out.stat().st_size, result.size_bytes)
        return out, result

    def test_quality_first_fits_by_shrinking_only(self):
        _, result = self._convert(
            self.animated_bytes, "quality", 250_000, compression_strategy=COMPRESSION_QUALITY
        )
        self.assertTrue(result.within_limit)
        self.assertEqual(result.strategy, COMPRESSION_QUALITY)
        self.assertLess(result.size_bytes, 250_000)
        self.assertLess(max(result.width, result.height), 128)
        # Quality-first must never buy bytes by dropping frames or reducing GIF colours.
        self.assertEqual(result.frames, 32)
        self.assertEqual(result.colors, 256)
        self.assertIn("缩小至", result.note)
        self.assertNotIn("抽帧", result.note)
        self.assertNotIn("颜色数", result.note)

    def test_size_first_can_trade_detail_for_fitting(self):
        _, result = self._convert(
            self.animated_bytes, "size", 50_000, compression_strategy=COMPRESSION_SIZE
        )
        self.assertTrue(result.within_limit)
        self.assertEqual(result.strategy, COMPRESSION_SIZE)
        self.assertLess(result.size_bytes, 50_000)
        self.assertLess(result.frames, 32)
        self.assertLess(result.colors, 256)
        self.assertIn("抽帧", result.note)
        self.assertIn("颜色数", result.note)

    def test_quality_first_keeps_frames_when_ceiling_is_unreachable(self):
        _, result = self._convert(
            self.animated_bytes, "quality_tiny", 50_000, compression_strategy=COMPRESSION_QUALITY
        )
        self.assertFalse(result.within_limit)
        self.assertGreater(result.size_bytes, 50_000)
        self.assertEqual(result.frames, 32)
        self.assertEqual(result.colors, 256)
        self.assertIn("仍超过上限", result.note)

    def test_custom_without_shrinking_is_not_silently_reduced(self):
        _, result = self._convert(
            self.animated_bytes,
            "custom_no_resize",
            50_000,
            compression_strategy=COMPRESSION_CUSTOM,
            allow_resize=False,
        )
        self.assertFalse(result.within_limit)
        self.assertEqual(result.strategy, COMPRESSION_CUSTOM)
        self.assertEqual((result.width, result.height), (128, 128))
        self.assertEqual(result.frames, 32)
        self.assertEqual(result.colors, 256)
        self.assertIn("仍超过上限", result.note)

    def test_static_png_honours_quality_and_custom_resize_switch(self):
        _, shrunk = self._convert(
            self.static_bytes, "png_shrunk", 50_000, compression_strategy=COMPRESSION_QUALITY
        )
        self.assertTrue(shrunk.within_limit)
        self.assertLess(shrunk.width, 256)
        self.assertEqual(shrunk.kind, "png")
        _, kept = self._convert(
            self.static_bytes,
            "png_kept",
            50_000,
            compression_strategy=COMPRESSION_CUSTOM,
            allow_resize=False,
        )
        self.assertFalse(kept.within_limit)
        self.assertEqual((kept.width, kept.height), (256, 256))
        self.assertIn("超过上限", kept.note)
        self.assertIn("未启用缩小画面", kept.note)

    def test_policy_normalizes_strategy_switches(self):
        quality = CompressionPolicy("QUALITY", allow_drop_frames=True, allow_palette_reduce=True)
        self.assertFalse(quality.allow_drop_frames)
        self.assertFalse(quality.allow_palette_reduce)
        self.assertTrue(quality.allow_resize)
        size = CompressionPolicy("size", allow_resize=False)
        self.assertTrue(size.allow_resize and size.allow_drop_frames and size.allow_palette_reduce)
        custom = CompressionPolicy("custom", allow_resize=True, allow_drop_frames=False)
        self.assertTrue(custom.allow_resize)
        self.assertFalse(custom.allow_drop_frames)
        self.assertFalse(custom.allow_palette_reduce)
        self.assertEqual(CompressionPolicy("unknown").strategy, COMPRESSION_QUALITY)

    def test_small_input_is_not_needlessly_resampled(self):
        raw = self._static_png_without_noise()
        _, result = self._convert(
            raw, "png_already_small", 4_500_000, compression_strategy=COMPRESSION_QUALITY
        )
        self.assertTrue(result.within_limit)
        self.assertEqual((result.width, result.height), (32, 22))
        self.assertEqual(result.note, "")
        self.assertEqual(result.colors, 0)

    @staticmethod
    def _static_png_without_noise():
        im = Image.new("RGBA", (32, 22), (255, 120, 40, 255))
        buffer = BytesIO()
        im.save(buffer, "PNG")
        return buffer.getvalue()


if __name__ == "__main__":
    unittest.main(verbosity=2)
