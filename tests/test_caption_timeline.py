from copy import deepcopy
import unittest

from whisper_local.subtitles.caption_timeline import CaptionTrack, dragged_interval
from whisper_local.subtitles.caption_draft import caption_slot, draft_copy, insert_caption, remove_caption
from whisper_local.subtitles.caption_timing import validate_change
from whisper_local.core.engine import subtitle_text, transcript_file_text


def row(a, b, text='発言', **extra):
    return dict(start=a, end=b, text=text, **extra)


class CaptionTimelineTests(unittest.TestCase):
    def test_removing_a_caption_does_not_extend_the_previous_line(self):
        data = dict(segments=[row(0, 4, '先'), row(2, 3, '削除'), row(4, 5, '後')])
        before = deepcopy(data)
        edited = remove_caption(data, 1, 5)
        self.assertEqual(CaptionTrack(edited, 5).clips[0].end, 200)
        self.assertEqual(edited['segments'][0]['end'], 4)
        self.assertNotIn('削除', subtitle_text(edited['segments']))
        self.assertNotIn('削除', transcript_file_text(edited['segments']))
        self.assertEqual(data, before)

    def test_add_caption_at_playhead_bounded_by_adjacent_speech_and_media_end(self):
        data = dict(segments=[row(2, 4), row(4, 4.5)])
        self.assertEqual(caption_slot(data, .75, 6), (.75, 2.))
        self.assertEqual(caption_slot(data, 3, 6), (4.5, 6.))
        self.assertEqual(caption_slot({'segments': []}, 0, 15), (0., 3.))
        with self.assertRaises(ValueError):
            caption_slot(data, 2, 4.5)
        for start, end, text in ((1, 3, '重なる'), (0, 2, '  '), (4.5, 6.01, '長い')):
            with self.assertRaises(ValueError):
                insert_caption(data, start, end, text, 6)
        inserted, index = insert_caption(data, .75, 2, ' 最初 ', 6)
        self.assertEqual(index, 0)
        self.assertEqual(inserted['segments'][0]['text'], '最初')
        self.assertTrue(inserted['segments'][0]['segment_id'])
        self.assertEqual(remove_caption(inserted, index, 6), data)
        moved = dict(segments=[row(1, 2, '後', caption_timing=dict(start=5, end=6))])
        added, index = insert_caption(moved, .5, 3.5, '前', 6)
        self.assertEqual(CaptionTrack(added, 6).clips[index].end, 350)

    def test_history_keeps_speaker_names_and_deleting_one_of_two_overlapping_voices(self):
        original = dict(segments=[row(0, 2, '甲', speaker='a', overlap_group='g', overlap_separated=True),
                                  row(0, 2, '乙', speaker='b', overlap_group='g', overlap_separated=True)],
                        speakers={'a': '田中', 'b': '三浦'}, speaker_memory_links={'b': 'old'})
        edited = draft_copy(original, 1)
        edited['speakers']['b'] = '山田'
        edited['speaker_memory_links']['b'] = 'new'
        edited['segments'][1]['text'] = 'こんにちは'
        one = remove_caption(edited, 0, 5)
        self.assertEqual(CaptionTrack(one, 5).clips[0].label, '山田：こんにちは')
        self.assertEqual(CaptionTrack(original, 5).clips[1].label, '三浦：乙')
        self.assertEqual(original['speaker_memory_links']['b'], 'old')
        self.assertEqual(remove_caption(one, 0, 5)['segments'], [])

    def test_trim_and_move_obey_neighbors_and_preserve_duration(self):
        data = dict(segments=[row(0, 1.25), row(2, 3), row(3.45, 6)])
        track = CaptionTrack(data, 5)
        clip = track.clips[1]
        limits = track.limits(clip)
        for mode, delta, expected in [('start', -500, (125, 300)), ('end', 500, (200, 345)),
                                      ('move', -500, (125, 225)), ('move', 500, (245, 345)),
                                      ('start', 500, (299, 300)), ('end', -500, (200, 201))]:
            with self.subTest(mode=mode, delta=delta):
                a, b = dragged_interval(clip, mode, delta, limits)
                self.assertEqual((a, b), expected)
                validate_change(data['segments'], 1, a/100, b/100, 5)
        self.assertEqual(dragged_interval(clip, 'end', -200, limits, minimum=4), (200, 204))
        self.assertEqual(track.clips[2].end, 500)

    def test_bars_follow_saved_subtitle_times_not_original_speech_order(self):
        data = dict(segments=[row(1, 2, '後', caption_timing=dict(start=6, end=8)),
                              row(2, 3, ''), row(3, 5, '先', speaker='a'), row(9, 10)],
                    speakers={'a': '田中'})
        track = CaptionTrack(data, 8)
        self.assertEqual([c.index for c in track.visible(0, 800)], [2, 0])
        self.assertEqual([c.label for c in track.visible(400, 600)], ['田中：先'])
        self.assertEqual(list(track.visible(500, 600)), [])
        self.assertEqual(track.limits(track.clips[0]), (500, 800))

    def test_separated_voices_have_independent_handles_and_retain_speech_times(self):
        data = dict(segments=[row(0, 1), row(1, 4, '甲', speaker='a', overlap_group='g', overlap_separated=True),
                              row(1, 4, '乙', speaker='b', overlap_group='g', overlap_separated=True), row(5, 6)])
        source = deepcopy(data)
        track = CaptionTrack(data, 6)
        self.assertNotEqual(track.clips[1].lane, track.clips[2].lane)
        clip = track.clips[2]
        a, b = dragged_interval(clip, 'move', 35, track.limits(clip))
        data['segments'][2]['caption_timing'] = validate_change(data['segments'], 2, a/100, b/100, 6)
        self.assertIn('00:00:01,350 --> 00:00:04,350', subtitle_text(data['segments']))
        self.assertIn('00:00:01,000 --> 00:00:04,000', subtitle_text(data['segments']))
        self.assertEqual(transcript_file_text(data['segments']), transcript_file_text(source['segments']))
        self.assertEqual(data['segments'][1], source['segments'][1])

    def test_endpoints_and_source_overlap_use_the_rendered_interval(self):
        segments = [row(0, 4), row(2.1, 3), row(3.7, 9)]
        track = CaptionTrack(dict(segments=segments), 5.5)
        self.assertEqual(track.clips[0].end, 210)
        self.assertEqual(track.limits(track.clips[1]), (210, 370))
        self.assertEqual(track.limits(track.clips[2]), (300, 550))
        with self.assertRaises(ValueError):
            validate_change(segments, 1, 2.09, 3, 5.5)
        with self.assertRaises(ValueError):
            validate_change(segments, 2, 4, 5.51, 5.5)
