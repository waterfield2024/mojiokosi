"""The preview edits only its draft until the user confirms a save."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from whisper_local.speakers.speakers import UNKNOWN
from whisper_local.video.preview_edits import save_preview_edits
from whisper_local.video.preview_speakers import (
    NEW_SPEAKER, TARGET, edit_speaker, speaker_choices, validated_links,
)


class PreviewEditsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.profiles = {'person-1': {'name': '鈴木'}, 'person-2': {'name': '佐藤'}}
        data = dict(video_source='clip.mp4', speakers={'a': '田中', 'b': '佐藤'},
                    segments=[dict(segment_id=str(i), speaker=who, text='発言です。', words=['発言'])
                              for i, who in enumerate(('a', 'a', 'b'))])
        self.app = Mock(result_data=data, speakers=data['speakers'], segments=data['segments'],
                        selected=None, context_window=None)
        self.app.speaker_memory.load.return_value = self.profiles
        self.draft = deepcopy(data)
        self.preview = SimpleNamespace(folder=self.folder, result=self.draft)

    def change(self, index, choice, name=''):
        edit_speaker(self.draft, index, choice, name, self.profiles)
        return self.draft['segments'][index]

    def test_assign_one_caption_and_rename_shared_speaker(self):
        self.app.result_data['speaker_memory_links'] = {'b': 'person-2'}
        row = self.change(0, ('video', 'b'), '佐藤さん')
        self.assertEqual(row['speaker'], 'b')
        self.assertEqual(self.app.segments[0]['speaker'], 'a')
        self.assertEqual(self.app.speakers['b'], '佐藤')
        order = []
        self.app.remember_named_speaker.side_effect = lambda *args: order.append('rename')
        self.app.learn_corrected_speaker.side_effect = lambda *args: order.append('learn')
        save_preview_edits(self.app, self.preview, {})
        self.assertEqual([self.app.speakers[s['speaker']] for s in self.app.segments],
                         ['佐藤さん', '田中', '佐藤さん'])
        self.assertEqual(order, ['rename', 'learn'])
        self.app.remember_named_speaker.assert_called_once_with('b', '佐藤さん')
        self.app.learn_corrected_speaker.assert_called_once_with(self.app.segments[0], 'a')

    def test_new_speaker_and_unassigned_caption_do_not_rename_others(self):
        for invalid in ('', '   ', '佐\n藤', '名' * 31):
            with self.assertRaises(ValueError):
                self.change(0, NEW_SPEAKER, invalid)
        self.assertEqual(self.app.result_data, self.draft)
        first = self.change(0, NEW_SPEAKER, ' 山本 ')
        self.assertEqual(self.draft['speakers'][first['speaker']], '山本')
        self.assertEqual(self.draft['speakers']['a'], '田中')
        self.assertEqual(self.draft['segments'][1]['speaker'], 'a')
        self.assertEqual(self.change(1, ('video', ''))['speaker'], '')
        self.draft['segments'][2]['speaker'] = UNKNOWN
        last = self.change(2, ('video', UNKNOWN), '高橋')
        self.assertNotIn(last['speaker'], (UNKNOWN, first['speaker']))
        self.assertEqual(self.draft['speakers'][last['speaker']], '高橋')

    def test_choices_distinguish_duplicate_names_and_skip_represented_profiles(self):
        self.draft['speakers']['a'] = '佐藤'
        self.draft['remembered_speakers'] = {'b': {'id': 'person-2'}}
        self.profiles['other-1'] = {'name': '鈴木'}
        options = speaker_choices(self.draft, self.profiles)
        self.assertNotEqual(options['video', 'a'], options['video', 'b'])
        self.assertNotEqual(options['registered', 'person-1'], options['registered', 'other-1'])
        self.assertNotIn(('registered', 'person-2'), options)

    def test_switch_away_from_registered_speaker_and_save_only_final_assignment(self):
        temporary = self.change(0, ('registered', 'person-1'))['speaker']
        row = self.change(0, ('video', 'b'), '佐藤')
        self.assertNotIn(TARGET, row)
        options = speaker_choices(self.draft, self.profiles, self.app.speakers)
        self.assertNotIn(('video', temporary), options)
        self.assertIn(('registered', 'person-1'), options)
        save_preview_edits(self.app, self.preview, {})
        self.assertNotIn(temporary, self.app.speakers)
        self.assertNotIn('speaker_memory_links', self.app.result_data)
        self.app.learn_corrected_speaker.assert_called_once_with(self.app.segments[0], 'a')
        self.app.remember_named_speaker.assert_not_called()

    def test_registration_rechecked_before_save_and_private_marker_removed(self):
        row = self.change(0, ('registered', 'person-1'))
        self.app.speaker_memory.load.return_value = {}
        with self.assertRaises(ValueError):
            save_preview_edits(self.app, self.preview, {})
        self.assertFalse((self.folder / 'edited.json').exists())
        self.app.learn_corrected_speaker.assert_not_called()
        self.app.speaker_memory.load.return_value = {'person-1': {'name': '別の名前'}}
        with self.assertRaises(ValueError):
            validated_links(self.draft, self.app.speaker_memory)
        self.app.speaker_memory.load.return_value = self.profiles
        save_preview_edits(self.app, self.preview, {})
        saved = json.loads((self.folder / 'edited.json').read_text('utf8'))
        self.assertEqual(saved['speaker_memory_links'], {row['speaker']: 'person-1'})
        self.assertNotIn(TARGET, saved['segments'][0])

    def test_delete_and_insert_commit_by_id_and_leave_original_untouched(self):
        from whisper_local.subtitles.caption_draft import insert_caption, remove_caption
        for i, row in enumerate(self.app.segments):
            row.update(start=i * 2, end=i * 2 + 1)
        self.app.result_data.update(mode='realtime', live_text_edits={'1': {'text': '削除対象'}})
        before = deepcopy(self.app.result_data)
        self.preview.original_segment_ids = ('0', '1', '2')
        self.preview.timing = SimpleNamespace(index=1)
        draft = remove_caption(before, 1, 6)
        self.preview.result, _ = insert_caption(draft, 1.25, 3, '追加分', 6)
        save_preview_edits(self.app, self.preview, {})
        saved = json.loads((self.folder / 'edited.json').read_text('utf8'))
        self.assertEqual(saved['segments'][0], before['segments'][0])
        self.assertEqual(saved['segments'][1]['text'], '追加分')
        self.assertEqual(saved['segments'][2], before['segments'][2])
        self.assertEqual(saved['live_text_edits'], {})
        self.assertEqual(self.app.result_data, before)
        self.app.show_result_data.assert_called_once()
        self.app.learn_corrected_speaker.assert_not_called()

    def test_changed_original_rejected_even_when_draft_deletes_all_rows(self):
        self.preview.original_segment_ids = ('0', '1', '2')
        self.preview.result['segments'].clear()
        self.app.segments.pop()
        with self.assertRaisesRegex(ValueError, '一覧が変わりました'):
            save_preview_edits(self.app, self.preview, {})
        self.assertFalse((self.folder / 'edited.json').exists())

    @patch('whisper_local.video.preview_edits.learn_edit', return_value=1)
    def test_failed_save_leaves_text_and_memory_untouched_then_retry_updates_realtime(self, learn):
        self.app.result_data['mode'] = 'realtime'
        self.change(0, NEW_SPEAKER, '山本')['text'] = '発言を直しました。'
        before = deepcopy(self.app.result_data)
        with patch('whisper_local.video.preview_edits.write_json', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                save_preview_edits(self.app, self.preview, {})
        self.assertEqual(self.app.result_data, before)
        learn.assert_not_called()
        self.app.learn_corrected_speaker.assert_not_called()
        save_preview_edits(self.app, self.preview, {})
        self.assertTrue(self.app.segments[0]['text_manual'])
        self.assertEqual(self.app.result_data['live_text_edits'], {'0': {'text': '発言を直しました。', 'words': []}})
        learn.assert_called_once()
