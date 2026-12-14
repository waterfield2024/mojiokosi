"""Authorized single-file downloads. These tests do not contact external services."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from whisper_local.core.engine import get_youtube_media
from whisper_local.video import media_download as media
from whisper_local.video.download_job import DownloadJob, file_stem, publish


class MediaDownloadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.direct = "https://media.example.com/movie.mp4?token=very_private"
        self.youtube = "https://youtu.be/abcdefghijk?t=20&list=other"
        self.request = dict(url=self.direct, authorized=True, format="mp4", quality=720)

    def test_permission_and_valid_format_required_before_contacting_sources(self):
        with patch.object(media, "fetch_file") as fetch, patch.object(media, "get_youtube_media") as youtube:
            for change in (dict(authorized=False), dict(authorized=False, url=self.youtube),
                           dict(format="exe"), dict(format="mp3"), dict(quality=-1), dict(quality=False)):
                with self.subTest(change), self.assertRaises(ValueError):
                    media.prepare_download({**self.request, **change}, self.folder)
            with self.assertRaises(ValueError):
                DownloadJob(self.youtube, self.folder, "", "mp4", 1080, False)
            fetch.assert_not_called()
            youtube.assert_not_called()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_url_routing_and_unsupported_targets(self):
        self.assertEqual(media.download_source(self.youtube),
                         ("youtube", "https://www.youtube.com/watch?v=abcdefghijk"))
        self.assertEqual(media.download_source(self.direct + "#unused"), ("direct", self.direct))
        for value in ("file:///C:/video.mp4", "ftp://site.test/movie", "https://user:password@example.org/clip",
                      "https://youtube.com/playlist?list=x", "https://x.googlevideo.com/videoplayback",
                      "https://example.com/live.m3u8", "http://example.com:70000/video", r"\\share\movie.mp4",
                      "https://a.test/file.mp4\nhttps://b.test/file.mp4"):
            with self.subTest(value), self.assertRaises(ValueError):
                media.download_source(value)
        self.assertEqual(media.checked_redirect(self.direct, "/new.mp4"), "https://media.example.com/new.mp4")
        for destination in ("http://media.example.com/movie.mp4", "file:///C:/private.mp4",
                            "https://127.0.0.1/secret", self.youtube):
            with self.subTest(destination), self.assertRaises(ValueError):
                media.checked_redirect(self.direct, destination)

    @patch("whisper_local.video.media_download.emit")
    @patch("requests.Session")
    def test_direct_stream_no_auth_no_query_in_name_or_progress(self, session, emit):
        client = session.return_value.__enter__.return_value
        response = client.get.return_value.__enter__.return_value
        response.is_redirect = False
        response.status_code = 200
        response.headers = {"Content-Type": "video/mp4", "Content-Length": "6"}
        response.iter_content.return_value = [b"abc", b"def"]
        path, title = media.fetch_file(self.direct, self.folder)
        self.assertEqual(path.read_bytes(), b"abcdef")
        self.assertEqual(title, "movie")
        self.assertFalse(client.trust_env)
        self.assertFalse(client.get.call_args.kwargs["allow_redirects"])
        self.assertNotIn("very_private", str(emit.call_args_list))

    @patch("whisper_local.video.media_download.emit")
    @patch("requests.Session")
    def test_login_page_http_error_and_incomplete_input_do_not_convert(self, session, emit):
        response = session.return_value.__enter__.return_value.get.return_value.__enter__.return_value
        response.is_redirect = False
        for code, mime in ((403, "video/mp4"), (200, "text/html"), (200, "application/vnd.apple.mpegurl"),
                           (200, "video/mp4")):
            response.status_code = code
            response.headers = {"Content-Type": mime, "Content-Length": "1000"}
            response.iter_content.return_value = [b"short"]
            with self.subTest(code=code, mime=mime), self.assertRaises(ValueError) as error:
                media.fetch_file(self.direct, self.folder)
            self.assertNotIn("very_private", str(error.exception))

    @patch("whisper_local.core.engine.emit")
    def test_youtube_single_video_quality_and_restrictions(self, emit):
        ydl = MagicMock()
        factory = ydl.YoutubeDL
        downloader = factory.return_value.__enter__.return_value
        path = self.folder / "source.mkv"
        path.write_bytes(b"clip")
        downloader.extract_info.return_value = dict(title="テスト", filepath=str(path), availability="unlisted")
        with patch.dict(sys.modules, {"yt_dlp": ydl}):
            found, title = get_youtube_media(self.youtube, self.folder, video=True, save_quality=720)
            self.assertEqual((found, title), (path, "テスト"))
            opts = factory.call_args.args[0]
            self.assertTrue(opts["noplaylist"])
            self.assertIn("res:720", opts["format_sort"])
            self.assertFalse(opts["allow_unplayable_formats"])
            self.assertEqual(downloader.extract_info.call_args.args, ("https://www.youtube.com/watch?v=abcdefghijk",))
            check = opts["match_filter"]
            for info in ({"is_live": True}, {"availability": "subscriber_only"}, {"availability": "private"},
                         {"has_drm": True}, {"live_status": "is_upcoming"}, {"age_limit": 18}):
                with self.subTest(info):
                    self.assertTrue(check(info, incomplete=False))
            get_youtube_media(self.youtube, self.folder, video=False, save_quality=128)
            self.assertEqual(factory.call_args.args[0]["format"], "ba/b")
            get_youtube_media(self.youtube, self.folder, video=True)
            self.assertIn("height<=1080", factory.call_args.args[0]["format"])

    def test_copy_only_compatible_video_and_scale_by_shorter_side(self):
        for size in ("1280x720", "720x1280"):
            video = "h264 (High), yuv420p, " + size
            high = media.encoding_options("mp4", 1080, video, "aac (LC)")
            self.assertNotIn("-vf", high)
            self.assertIn("copy", high)
            low = media.encoding_options("mp4", 480, video, "opus")
            self.assertIn(media.video_filter(480), low)
            self.assertIn("aac", low)
            self.assertIn("libx264", media.encoding_options("mp4", 0, "vp9, yuv420p, " + size, ""))
        audio = media.encoding_options("mp3", 192, "", "aac")
        self.assertIn("-vn", audio)
        self.assertIn("192k", audio)
        with self.assertRaisesRegex(ValueError, "音声"):
            media.encoding_options("mp3", 128, "h264", "")
        with self.assertRaisesRegex(ValueError, "映像"):
            media.encoding_options("mp4", 480, "", "mp3")

    def test_unique_names_only_inside_destination_and_cleanup_on_failure(self):
        self.assertEqual(file_stem("NUL.mp3"), "ダウンロード")
        self.assertLessEqual(len(file_stem("動画" * 120).encode()), 200)
        ready = self.folder / "ready.mp4"
        ready.write_bytes(b"new")
        existing = self.folder / "会議.mp4"
        existing.write_bytes(b"original")
        saved = publish(self.folder, ready, "会議.MP4")
        self.assertEqual(saved.name, "会議 (1).mp4")
        self.assertEqual(existing.read_bytes(), b"original")
        self.assertEqual(saved.read_bytes(), b"new")
        ready.write_bytes(b"next")
        with patch.object(Path, "replace", side_effect=OSError("busy")), self.assertRaises(OSError):
            publish(self.folder, ready, "会議")
        self.assertFalse((self.folder / "会議 (2).mp4").exists())
        self.assertEqual(publish(self.folder, ready, r"../..\悪い:名前?").parent, self.folder)
