from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from unittest.mock import MagicMock

from comfy_updater import civitai_client
from comfy_updater.civitai_client import CivitaiClient


def _client_streaming(chunks: list[bytes]) -> CivitaiClient:
    client = CivitaiClient(api_key="", timeout_seconds=5, max_retries=0)
    response = MagicMock()
    response.ok = True
    response.iter_content.return_value = iter(chunks)
    response.__enter__.return_value = response
    client.session = MagicMock()
    client.session.get.return_value = response
    return client


class DownloadFileTruncationTests(unittest.TestCase):
    def test_oversized_download_is_rejected_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "preview.png"
            client = _client_streaming([b"a" * 6, b"b" * 6])

            self.assertFalse(client.download_file("https://image.civitai.com/x", target, max_bytes=8))
            self.assertFalse(target.exists())
            self.assertFalse(target.with_suffix(".png.tmp").exists())

    def test_truncated_head_is_kept_when_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "preview.mp4"
            client = _client_streaming([b"a" * 6, b"b" * 6])

            self.assertTrue(
                client.download_file(
                    "https://image.civitai.com/x", target, max_bytes=8, allow_truncated=True
                )
            )
            self.assertEqual(b"aaaaaabb", target.read_bytes())

    def test_complete_download_within_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "preview.png"
            client = _client_streaming([b"a" * 6, b"b" * 6])

            self.assertTrue(client.download_file("https://image.civitai.com/x", target, max_bytes=64))
            self.assertEqual(b"a" * 6 + b"b" * 6, target.read_bytes())


@unittest.skipIf(civitai_client.Image is None, "needs Pillow")
class PreviewFormatTests(unittest.TestCase):
    def save(self, format_name: str, target: Path) -> bool:
        data = io.BytesIO()
        civitai_client.Image.new("RGB", (8, 8)).save(data, format_name)
        return _client_streaming([data.getvalue()]).download_image_as_png("https://image.civitai.com/x", target)

    def test_a_preview_never_starts_ghostscript(self) -> None:
        # Pillow reads PostScript by starting Ghostscript, whatever the address ends in.
        from PIL import EpsImagePlugin

        picture = civitai_client.Image.new("RGB", (8, 8)).im
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "x.preview.png"
            with mock.patch.object(EpsImagePlugin, "Ghostscript", return_value=picture) as started:
                self.assertFalse(self.save("EPS", target))
            started.assert_not_called()
            self.assertEqual([], list(Path(tmpdir).iterdir()))

    def test_the_formats_civitai_serves_are_saved_as_png(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            for format_name in ("PNG", "JPEG", "WEBP", "GIF"):
                target = Path(tmpdir) / f"{format_name}.preview.png"
                self.assertTrue(self.save(format_name, target), format_name)
                self.assertTrue(target.read_bytes().startswith(b"\x89PNG"), format_name)


class PreviewAuthTests(unittest.TestCase):
    def test_a_preview_is_asked_for_only_at_civitai_over_https(self) -> None:
        # So the API key, which goes with every request, reaches no other host.
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "preview.png"
            for url, asked in (
                ("https://image.civitai.com/x/preview.jpeg", True),
                ("https://civitai.red/api/download/1", True),
                ("http://image.civitai.com/x/preview.jpeg", False),
                ("https://example.com/preview.png", False),
                ("https://civitai.com.example.com/preview.png", False),
            ):
                for fetch in ("download_file", "download_image_as_png"):
                    with self.subTest(url=url, fetch=fetch):
                        client = _client_streaming([b"png"])
                        client.default_headers["Authorization"] = "Bearer secret"
                        getattr(client, fetch)(url, target)
                        self.assertEqual(asked, client.session.get.called)
                        self.assertEqual(int(asked), client.request_count)


if __name__ == "__main__":
    unittest.main()
