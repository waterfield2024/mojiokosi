"""Time and file safety rules used by preview, playback and export."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from whisper_local.video.clip_range import ClipRange
from whisper_local.video.video import run_render_job
from whisper_local.video.video_source_ui import choose_mp4_output


class ClipRangeTests(unittest.TestCase):
    def test_long_video_and_centisecond_edges(self):
        clip = ClipRange.checked({'start': 3600.29, 'end': 3601.71}, 3601.71)
        self.assertEqual(clip, ClipRange(360029, 360171))
        self.assertEqual(clip.seconds, 1.42)
        self.assertEqual(ClipRange.checked(clip.times(), 3601.71), clip)

    def test_invalid_or_unknown_times_rejected(self):
        for times in (None, {}, {'start': 1}, {'start': True, 'end': 2},
                      {'start': -1, 'end': 1}, {'start': 0, 'end': float('inf')},
                      {'start': float('nan'), 'end': 2}, {'start': 2, 'end': 1},
                      {'start': 1, 'end': 1.001}, {'start': 0, 'end': 5.01}):
            with self.subTest(times=times), self.assertRaises(ValueError):
                ClipRange.checked(times, 5)
        for duration in (0, None, -2, float('nan'), float('inf')):
            with self.subTest(duration=duration), self.assertRaises(ValueError):
                ClipRange.checked({'start': 0, 'end': 1}, duration)

    def test_cuts_only_intersecting_caption_pages_and_keeps_speakers(self):
        cues = [
            dict(start_cs=0, end_cs=100, lines=['前のページ']),
            dict(start_cs=100, end_cs=155, lines=['続き'], segment_index=0),
            dict(start_cs=180, end_cs=240, lines=['A', 'B'], segment_indices=(1, 2)),
            dict(start_cs=260, end_cs=390, lines=['最後']),
            dict(start_cs=390, end_cs=400, lines=['次のページ']),
        ]
        original = deepcopy(cues)
        clip = ClipRange(120, 300)
        self.assertEqual(clip.crop(cues), [
            dict(start_cs=0, end_cs=35, lines=['続き'], segment_index=0),
            dict(start_cs=60, end_cs=120, lines=['A', 'B'], segment_indices=(1, 2)),
            dict(start_cs=140, end_cs=180, lines=['最後']),
        ])
        self.assertEqual(ClipRange(155, 180).crop(cues), [])
        self.assertEqual(ClipRange(100, 390).crop(cues)[-1]['end_cs'], 290)
        self.assertEqual(cues, original)

    def test_cancel_suggested_name_and_protection_against_overwrite(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            source = folder / 'source.mp4'
            source.write_bytes(b'original')
            preview = SimpleNamespace(folder=folder, source=source, result={})
            clip = ClipRange(50, 110)
            with patch('tkinter.filedialog.asksaveasfilename', side_effect=['', str(source)]) as ask:
                self.assertIsNone(choose_mp4_output(preview, clip))
                self.assertEqual(ask.call_args.kwargs['initialfile'], '切り抜き_00-00-00.50_00-00-01.10.mp4')
                with self.assertRaisesRegex(ValueError, '元動画'):
                    choose_mp4_output(preview, clip)
            request = dict(output=str(source), result_folder=temp, prepared_video=str(source),
                           result={'segments': []}, clip=clip.times())
            with self.assertRaisesRegex(ValueError, '元動画'):
                run_render_job(request, folder)
            request['prepared_video'] = str(folder / 'missing.mp4')
            with self.assertRaises(FileNotFoundError):
                run_render_job(request, folder)
            self.assertEqual(source.read_bytes(), b'original')
