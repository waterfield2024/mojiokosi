"""Import only timed subtitles into an independently selected video."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from whisper_local.core.engine import save_result
from whisper_local.speakers.live_speakers import EDITS_FILE
from whisper_local.subtitles.caption_import import read_captions
from whisper_local.subtitles.caption_timeline import CaptionTrack
from whisper_local.video.preview_speakers import TARGET


class CaptionImportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.source = dict(title="収録", mode="file", source="other.mp4", video_source="old.mp4",
                           speakers={"a": "山田", "b": "鈴木"}, speaker_memory_links={"a": "profile"},
                           segments=[dict(start=.2, end=2., caption_timing={"start": 1., "end": 2.2},
                                          text="こんにちは。", speaker="a", segment_id="original", words=["旧"],
                                          separated_audio="voice.wav", voice_correction_key="private"),
                                     dict(start=3., end=5., speaker="b", text="はい、どうぞ。")])
        save_result(self.source, self.folder)

    def test_json_uses_adjusted_times_and_keeps_only_caption_fields(self):
        video = dict(title="映像", source="current.mov", video_source="current.mov", mode="file",
                     speakers={"a": "前の人"}, speaker_memory_links={"a": "old"},
                     segments=[{"text": "入れ替え前", TARGET: "old"}])
        before = deepcopy(video)
        imported = read_captions(self.folder / "result.json", 6)
        combined = imported.apply_to(video)
        self.assertEqual(video, before)
        self.assertEqual(combined["video_source"], "current.mov")
        self.assertEqual(combined["title"], "映像")
        self.assertEqual(combined["speakers"], self.source["speakers"])
        self.assertNotIn("speaker_memory_links", combined)
        first, second = combined["segments"]
        self.assertEqual(first["caption_timing"], {"start": 1., "end": 2.2})
        self.assertNotEqual(first["segment_id"], "original")
        self.assertNotEqual(first["segment_id"], second["segment_id"])
        self.assertEqual(first["words"], [])
        self.assertNotIn("voice_correction_key", first)
        self.assertNotIn("separated_audio", first)
        self.assertEqual(CaptionTrack(combined, 6).clips[0].label, "山田：こんにちは。")

    def test_saved_realtime_corrections_are_applied(self):
        self.source["mode"] = "realtime"
        save_result(self.source, self.folder)
        edits = {"names": {"b": "佐藤"}, "assignments": {"original": "b"},
                 "texts": {"original": {"text": "修正しました。"}}}
        (self.folder / EDITS_FILE).write_text(json.dumps(edits), encoding="utf8")
        loaded = read_captions(self.folder / "result.json", 6)
        self.assertEqual(loaded.segments[0]["text"], "修正しました。")
        self.assertEqual(loaded.speakers[loaded.segments[0]["speaker"]], "佐藤")

    def test_app_srt_and_txt_round_trip_their_own_export_times(self):
        for name, start in (("transcript.srt", 1.), ("transcript.txt", .2)):
            with self.subTest(name=name):
                loaded = read_captions(self.folder / name, 6)
                first, second = loaded.segments
                self.assertEqual(first["start"], start)
                self.assertEqual(first["text"], "こんにちは。")
                self.assertEqual(loaded.speakers[first["speaker"]], "山田")
                self.assertEqual(second["text"], "はい、どうぞ。")

    def test_multiline_srt_without_speaker_and_boundaries(self):
        path = self.folder / "字幕.SRT"
        path.write_text("1\n00:00:02,500 --> 00:00:04,000\n一行目\n二行目\n\n"
                        "2\n00:00:05,000 --> 00:00:07,500\n最後\n", encoding="utf-8-sig")
        loaded = read_captions(path, 3.5)
        self.assertEqual((loaded.skipped, loaded.shortened), (1, 1))
        self.assertEqual(loaded.segments[0]["text"], "一行目\n二行目")
        self.assertEqual(loaded.segments[0]["speaker"], "")
        self.assertEqual(loaded.segments[0]["end"], 3.5)
        with self.assertRaisesRegex(ValueError, "動画の終了後"):
            read_captions(path, 2.)

    def test_simultaneous_speakers_survive_json_and_srt_import(self):
        for row in self.source["segments"]:
            row.update(start=1., end=3., overlap_group="group", overlap_separated=True)
            row.pop("caption_timing", None)
        save_result(self.source, self.folder)
        for filename in ("result.json", "transcript.srt", "transcript.txt"):
            with self.subTest(filename=filename):
                loaded = read_captions(self.folder / filename, 6)
                track = CaptionTrack(loaded.apply_to({}), 6)
                self.assertEqual(len(track.lanes), 2)
                self.assertEqual(track.clips[0].end, 300)
                self.assertEqual(track.clips[1].start, 100)

    def test_bad_data_does_not_produce_a_partial_import(self):
        for filename, content in [
            ("no-times.txt", "時刻なしの文章"),
            ("bad.srt", "1\n00:00:02,000 --> 00:00:01,000\n順序が逆"),
            ("bad.json", '{"segments":[{"start":0,"end":1,"text":"ok"},{"start":1,"end":NaN,"text":"bad"}]}'),
            ("empty.json", '{"segments":[]}'),
            ("other.json", '{"source":"video.mp4"}'),
        ]:
            with self.subTest(filename=filename):
                path = self.folder / filename
                path.write_text(content, encoding="utf8")
                with self.assertRaises(ValueError):
                    read_captions(path, 6)
