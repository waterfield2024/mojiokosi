"""Application workflows exercised without the graphical shell or real user data."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from whisper_local.ui.app_jobs import JobControls, completion_status, should_review
from whisper_local.corrections.manual_corrections import prepare_edit, learn_edit
from whisper_local.live.realtime_events import LiveEventHandlers
from whisper_local.video.video_source_ui import choose_mp4_output, preview_source, standalone_source


class JobTests(unittest.TestCase):
    def test_completion_summary_and_review_policy(self):
        data = dict(segments=[dict(speaker='a'), dict(speaker='a'), dict(speaker='unknown')],
                    device='CPU', backend_fallbacks=['cuda'], remembered_speakers={'a': '田中'},
                    context_last_run=dict(changed_rows=0))
        self.assertIn('3行 / 話者1人 / 登録名1人 / CPU（GPU利用不可のため切替）', completion_status('transcribe', data))
        self.assertTrue(should_review('context', data))
        self.assertFalse(should_review('transcribe', data))
        data['context_last_run']['changed_rows'] = 1
        self.assertTrue(should_review('realtime', data))
        self.assertFalse(should_review('compare', data))

    def test_recording_reports_incomplete_capture_before_success(self):
        data = dict(segments=[], screen_recording={'complete': True})
        self.assertIn('録画MP4', completion_status('realtime', data))
        data['live_error'] = 'interrupted'
        self.assertIn('取り込みを中断', completion_status('realtime', data))
        data['speaker_error'] = 'failed'
        self.assertIn('話者判別は未完了', completion_status('realtime', data))

    def test_cancel_reopens_checkpoint_only_if_not_already_completed(self):
        app = JobControls()
        app.init_jobs()
        app.display_result = Mock()
        app.handle_live_event = app.handle_comparison_event = Mock(return_value=False)
        app.handle_worker_event(dict(kind='checkpoint', result_path='result.json'))
        app.cancelled = True
        app._recover_incomplete_result()
        app.display_result.assert_called_once_with(Path('result.json'))
        app.completed = True
        app._recover_incomplete_result()
        app.display_result.assert_called_once()

    def test_video_source_requires_a_new_choice_for_unselected_external_media(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'record'
            folder.mkdir()
            media = Path(temp) / 'whisper_local.video.video.mp4'
            media.touch()
            result = {'source': str(media)}
            with patch('whisper_local.video.video_source_ui.choose_video_source', return_value=None) as choose:
                self.assertIsNone(preview_source(None, result, folder, ''))
                draft, selected = preview_source(None, result, folder, str(media))
            choose.assert_called_once()
            self.assertEqual(draft['video_source'], selected)
            self.assertNotIn('video_source', result)

    def test_output_dialog_rejects_original_and_accepts_cancel(self):
        preview = SimpleNamespace(result={}, folder=Path.cwd(), source=Path.cwd() / 'original.mp4')
        with patch('whisper_local.video.video_source_ui.filedialog.asksaveasfilename', side_effect=['', str(preview.source)]):
            self.assertIsNone(choose_mp4_output(preview))
            with self.assertRaisesRegex(ValueError, '元動画'):
                choose_mp4_output(preview)

    def test_open_selected_video_or_pick_file_without_transcribing(self):
        with tempfile.TemporaryDirectory() as temp:
            video = Path(temp) / '映像.MP4'
            video.touch()
            with patch('tkinter.filedialog.askopenfilename', side_effect=[str(video), '']) as choose:
                data, selected = standalone_source(None, 'file', str(video))
                choose.assert_not_called()
                self.assertEqual(data['segments'], [])
                self.assertEqual(selected, str(video.resolve()))
                self.assertEqual(standalone_source(None, 'youtube', ''), (data, selected))
                self.assertIsNone(standalone_source(None, 'file', ''))
            with self.assertRaises(ValueError):
                standalone_source(None, 'file', str(video.with_suffix('.wav')))
            with self.assertRaises(ValueError):
                standalone_source(None, 'youtube', 'https://example.com/watch?v=abcdefghijk')

    def test_manual_youtube_projects_reuse_download_without_sharing_edits(self):
        from whisper_local.video.video import get_source
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def download(url, cache, video):
                self.assertEqual(url, 'https://www.youtube.com/watch?v=abcdefghijk')
                self.assertTrue(video)
                media = cache / 'source.mp4'
                media.write_bytes(b'video')
                return media, 'テスト映像'
            with patch('whisper_local.core.engine.RESULTS', root), \
                    patch('whisper_local.video.video.get_youtube_media', side_effect=download) as fetch:
                first, selected = standalone_source(None, 'youtube', 'https://youtu.be/abcdefghijk?t=10')
                self.assertIsNone(selected)
                media = get_source(first, root / 'first')
                first['segments'].append({'text': '先の字幕'})
                second, _ = standalone_source(None, 'youtube', 'https://youtube.com/shorts/abcdefghijk')
                self.assertEqual(get_source(second, root / 'second'), media)
                self.assertEqual(second['title'], 'テスト映像')
                self.assertEqual(second['segments'], [])
                fetch.assert_called_once()


class LiveEditsTests(unittest.TestCase):
    def setUp(self):
        self.row = {'segment_id': 'one', 'speaker': 'a', 'text': '政党な理由', 'words': ['政党']}
        self.change = dict(id='edit', segment_id='one', speaker='a', origin='live_organization',
                           before='政党な理由', after='正当な理由')
        self.app = LiveEventHandlers()
        self.app.segments = [self.row]
        self.app.result_data = {}
        self.app.live_shortcut = self.app.context_window = None
        self.app.commit = Mock()
        self.app.persist_edits = Mock()
        self.app.refresh_live_corrected_text = Mock()
        self.app.overlay = Mock()

    def send(self):
        self.assertTrue(self.app.handle_live_event({'kind': 'live_corrections', 'records': [self.change]}))

    def test_async_changes_never_replace_manual_edits_or_a_different_speaker(self):
        with patch('whisper_local.corrections.correction_memory.filter_change') as check:
            self.app.result_data['live_text_edits'] = {'one': {'text': self.row['text']}}
            self.send()
            self.app.result_data = {}
            self.row['speaker'] = 'b'
            self.send()
        check.assert_not_called()
        self.assertEqual(self.row['text'], '政党な理由')

    def test_undo_protection_is_saved_and_duplicate_reply_is_ignored(self):
        with patch('whisper_local.corrections.correction_memory.filter_change', return_value=('', True)):
            self.send()
            self.send()
        self.app.persist_edits.assert_called_once()
        self.assertEqual(self.app.result_data['live_text_edits']['one']['words'], ['政党'])
        self.assertEqual(self.app.result_data['live_context_review_states'], {'edit': 'reverted'})
        self.assertEqual(len(self.app.result_data['context_review']), 1)
        self.app.overlay.update_text.assert_not_called()

    def test_accepted_correction_updates_subtitles_and_keeps_original(self):
        with patch('whisper_local.corrections.correction_memory.filter_change', return_value=('', False)):
            self.send()
        self.assertEqual(self.row['live_asr_text'], '政党な理由')
        self.assertEqual(self.row['text'], '正当な理由')
        self.app.overlay.update_text.assert_called_once_with('one', '正当な理由')

    def test_editor_and_preview_retry_learning_against_the_same_original(self):
        history = [{**self.change, 'origin': 'manual_memory'}]
        for preview in (False, True):
            row = dict(self.row)
            with self.subTest(preview=preview), patch('whisper_local.corrections.correction_memory.learn_manual', side_effect=[OSError(), 1]) as learn:
                old, text = self.change['after'], '正当な事由'
                if preview:
                    prepare_edit(row, old, text, history=history)
                    old = text
                with self.assertRaises(OSError):
                    learn_edit(row, old, text, history=history)
                self.assertTrue(row['manual_memory_pending'])
                self.assertEqual(learn_edit(row, text, text), 1)
                learn.assert_called_with(self.change['before'], text, 'one')
                self.assertNotIn('manual_memory_pending', row)
