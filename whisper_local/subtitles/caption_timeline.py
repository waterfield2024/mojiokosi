"""Subtitle clips in the same centiseconds used by the MP4 renderer."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import math

from whisper_local.subtitles.caption_timing import can_overlap, timed_segments
from whisper_local.speakers.speakers import segment_text


@dataclass(frozen=True)
class Clip:
    index: int
    start: int
    end: int
    label: str
    lane: int


class CaptionTrack:
    """Keep source indices through sorting, hidden captions and simultaneous voices."""
    def __init__(self, result, duration):
        self.segments = result['segments']
        self.end = math.floor(duration * 100 + 1e-6)
        self.clips = {}
        self.lanes = [[]]
        for row in timed_segments(self.segments, duration):
            start = round(row['start'] * 100)
            end = min(self.end, round(row['end'] * 100))
            if end <= start:
                continue
            lane = next((i for i, items in enumerate(self.lanes)
                         if not items or items[-1].end <= start), len(self.lanes))
            if lane == len(self.lanes):
                self.lanes.append([])
            label = ' '.join(segment_text(row, result.get('speakers')).split())
            clip = Clip(row['_caption_index'], start, end, label, lane)
            self.lanes[lane].append(clip)
            self.clips[clip.index] = clip

    def visible(self, start, end):
        for lane in self.lanes:
            first = bisect_right(lane, start, key=lambda c: c.end)
            last = bisect_left(lane, end, key=lambda c: c.start)
            yield from lane[first:last]

    def limits(self, clip):
        """Find adjacent blocking subtitles once at the start of a drag."""
        low, high = 0, self.end
        for other in self.clips.values():
            if other.index == clip.index or can_overlap(self.segments[clip.index], self.segments[other.index]):
                continue
            if other.end <= clip.start:
                low = max(low, other.end)
            elif other.start >= clip.end:
                high = min(high, other.start)
        return low, high


def dragged_interval(clip, mode, delta, limits, minimum=1):
    """Translate or trim from the press position, never accumulating rounding error."""
    low, high = limits
    a, b = clip.start, clip.end
    minimum = min(b - a, max(1, minimum))
    if mode == 'start':
        return max(low, min(a + delta, b - minimum)), b
    if mode == 'end':
        return a, min(high, max(b + delta, a + minimum))
    if mode == 'move':
        shift = max(low - a, min(delta, high - b))
        return a + shift, b + shift
    raise ValueError('不明な字幕操作です。')
