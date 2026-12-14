"""Clip the rendered timeline without modifying the source transcript."""
from dataclasses import dataclass
import math

from whisper_local.subtitles.caption_timing import checked_interval


@dataclass(frozen=True)
class ClipRange:
    start_cs: int
    end_cs: int

    @classmethod
    def checked(cls, value, duration):
        if not duration or not math.isfinite(duration) or duration <= 0:
            raise ValueError("動画の長さを確認できないため、切り抜きできません。")
        start, end = checked_interval(value)
        if end > round(duration * 100) / 100:
            raise ValueError("終了時刻は動画の長さ以内にしてください。")
        return cls(round(start * 100), round(end * 100))

    @property
    def seconds(self):
        return (self.end_cs - self.start_cs) / 100

    def times(self):
        return {"start": self.start_cs / 100, "end": self.end_cs / 100}

    def crop(self, cues):
        # Paginate first. Cutting a long utterance must not squeeze its other
        # pages into the fragment visible at either edge of the selection.
        return [
            {**cue, "start_cs": max(cue["start_cs"], self.start_cs) - self.start_cs,
             "end_cs": min(cue["end_cs"], self.end_cs) - self.start_cs}
            for cue in cues
            if cue["end_cs"] > self.start_cs and cue["start_cs"] < self.end_cs
        ]
