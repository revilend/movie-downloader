"""Tarmoqsiz tekshiruvlar: URL tekshiruvi va ffmpeg HLS oqimi."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from bot.ffmpeg import (
    download_stream,
    ffmpeg_bin,
    parse_duration,
    split_video,
    stream_duration,
)
from bot.utils import UserError, extract_url, normalize_url, run_cmd, safe_name


class UtilsTest(unittest.TestCase):
    def test_adds_scheme(self) -> None:
        self.assertEqual(
            normalize_url("example.com/video"), "https://example.com/video"
        )

    def test_drops_fragment(self) -> None:
        self.assertEqual(
            normalize_url("https://example.com/v#t=10"), "https://example.com/v"
        )

    def test_rejects_ftp(self) -> None:
        with self.assertRaises(UserError):
            normalize_url("ftp://example.com/a.mp4")

    def test_rejects_localhost(self) -> None:
        with self.assertRaises(UserError):
            normalize_url("http://localhost:8080/a")

    def test_rejects_space(self) -> None:
        with self.assertRaises(UserError):
            normalize_url("https://example.com/a b")

    def test_extract_url_from_forwarded_text(self) -> None:
        text = (
            "www.bilibili.tv\nThe Promise (2016) English Full Movie HD | "
            "bilibili\nhttps://www.bilibili.tv/en/video/2048439"
        )
        self.assertEqual(
            extract_url(text), "https://www.bilibili.tv/en/video/2048439"
        )

    def test_extract_url_strips_punctuation(self) -> None:
        self.assertEqual(
            extract_url("Mana: https://share.google/abc123)."),
            "https://share.google/abc123",
        )

    def test_extract_url_schemeless_token(self) -> None:
        self.assertEqual(
            extract_url("shu yerdan www.bilibili.tv/en/video/9"),
            "www.bilibili.tv/en/video/9",
        )

    def test_extract_url_ignores_invisible_chars(self) -> None:
        self.assertEqual(
            normalize_url(extract_url("https://example.com/v\u200b\ufeff")),
            "https://example.com/v",
        )

    def test_safe_name(self) -> None:
        self.assertEqual(safe_name('a/b:c*"d?'), "a b c d")
        self.assertEqual(safe_name("   "), "video")
        self.assertEqual(len(safe_name("x" * 300)), 90)

    def test_parse_duration(self) -> None:
        self.assertAlmostEqual(
            parse_duration("  Duration: 00:01:23.50, start: 0"), 83.5
        )
        self.assertIsNone(parse_duration("no duration here"))


class FfmpegTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    async def asyncTearDown(self) -> None:
        self._tmp.cleanup()

    async def _make_clip(
        self, path: Path, duration: int = 4, gop: int = 10
    ) -> None:
        code, _, err = await run_cmd(
            [
                ffmpeg_bin(),
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"testsrc=size=320x240:rate=25:duration={duration}",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=440:duration={duration}",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-g",
                str(gop),
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(path),
            ],
            timeout=180,
        )
        self.assertEqual(code, 0, err)

    async def test_split_video(self) -> None:
        source = self.tmp / "clip.mp4"
        await self._make_clip(source, duration=6, gop=10)
        budget = int(source.stat().st_size * 0.55)
        parts = await split_video(
            source, self.tmp / "parts", max_bytes=budget
        )
        self.assertGreater(len(parts), 1)
        total = 0.0
        for part in parts:
            self.assertLessEqual(part.stat().st_size, budget)
            seconds = await stream_duration(part) or 0
            self.assertGreater(seconds, 0.2)
            total += seconds
        self.assertAlmostEqual(total, 6.0, delta=1.0)

    async def test_split_video_single_part(self) -> None:
        source = self.tmp / "small.mp4"
        await self._make_clip(source, duration=2)
        parts = await split_video(
            source, self.tmp / "parts2", max_bytes=source.stat().st_size
        )
        self.assertEqual(parts, [source])

    async def test_hls_roundtrip(self) -> None:
        source = self.tmp / "src.mp4"
        code, _, err = await run_cmd(
            [
                ffmpeg_bin(),
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=320x240:rate=25:duration=4",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=4",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(source),
            ],
            timeout=180,
        )
        self.assertEqual(code, 0, err)

        playlist = self.tmp / "hls" / "index.m3u8"
        playlist.parent.mkdir()
        code, _, err = await run_cmd(
            [
                ffmpeg_bin(),
                "-y",
                "-i",
                str(source),
                "-c",
                "copy",
                "-f",
                "hls",
                "-hls_time",
                "1",
                "-hls_list_size",
                "0",
                str(playlist),
            ],
            timeout=180,
        )
        self.assertEqual(code, 0, err)

        self.assertAlmostEqual(await stream_duration(source) or 0, 4.0, delta=0.5)

        out = self.tmp / "out.mp4"
        duration = await download_stream(
            playlist.as_uri(), out, max_seconds=30
        )
        self.assertIsNotNone(duration)
        assert duration is not None
        self.assertGreater(duration, 2.0)
        self.assertTrue(out.exists())
        self.assertGreater(out.stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
