"""Read subtitle content for a new video without importing the recording or voice data."""
from dataclasses import dataclass
import math
from pathlib import Path
import re

from whisper_local.corrections.context_ai import ensure_segment_ids
from whisper_local.library.transcript_library import read_transcript
from whisper_local.speakers.speakers import speaker_name
from whisper_local.subtitles.caption_timing import checked_interval, timed_segments


_CLOCK = r"[0-9]{2,}:[0-5][0-9]:[0-5][0-9](?:[.,][0-9]{1,3})?"
_SRT_TIME = re.compile(rf"({_CLOCK})\s*-->\s*({_CLOCK})(?:\s+.*)?")
_TXT_LINE = re.compile(rf"(.*?)、({_CLOCK})[〜～]({_CLOCK})、(.*)")


@dataclass
class ImportedCaptions:
    segments: list
    speakers: dict
    skipped: int
    shortened: int

    def apply_to(self, video):
        # The outgoing draft may have its own registered speaker selections.
        # Keep it unchanged for Undo and never carry those links into the new rows.
        draft = dict(video, segments=self.segments, speakers=self.speakers)
        for key in ("speaker_memory_links", "speaker_name_edits", "remembered_speakers"):
            draft.pop(key, None)
        return draft


def _seconds(clock):
    hours, minutes, seconds = clock.replace(",", ".").split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _read_srt(text):
    for number, block in enumerate(re.split(r"\n[ \t]*\n+", text.strip()), 1):
        lines = block.strip().splitlines()
        if lines and lines[0].strip().isdigit():
            lines.pop(0)
        match = _SRT_TIME.fullmatch(lines[0].strip()) if lines else None
        if not match or len(lines) < 2:
            raise ValueError(f"SRTの{number}件目の開始・終了時刻と文章を確認してください。")
        body = "\n".join(lines[1:]).strip()
        # The application's SRT exporter writes a full-width colon after the name.
        prefix, sep, speech = body.partition("：")
        name = ""
        if sep and 0 < len(prefix) <= 30 and "\n" not in prefix and speech.strip():
            name, body = prefix.strip(), speech.strip()
        yield _seconds(match[1]), _seconds(match[2]), name, body


def _read_txt(text):
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        match = _TXT_LINE.fullmatch(line.strip())
        if not match:
            raise ValueError(f"TXTの{number}行目に表示時刻が見つかりません。"
                             "このアプリの「TXTで保存」で書き出した、話者・時刻・文章付きのファイルを選んでください。")
        name = match[1].strip()
        yield _seconds(match[2]), _seconds(match[3]), "" if name == "未設定" else name, match[4]


def _read_text_file(path):
    text = path.read_text(encoding="utf-8-sig")
    entries = _read_srt(text) if path.suffix.lower() == ".srt" else _read_txt(text)
    ids, segments = {}, []
    for start, end, name, body in entries:
        key = ids.setdefault(name, f"speaker_{len(ids):02d}") if name else ""
        segments.append(dict(start=start, end=end, speaker=key, text=body))
    # Text exports have no overlap metadata. Keep simultaneous speakers on
    # separate lines instead of losing the first line to a zero-length cue.
    segments.sort(key=lambda row: row["start"])
    for previous, current in zip(segments, segments[1:]):
        if (previous["start"] == current["start"] and previous["speaker"] != current["speaker"]
                and previous["speaker"] and current["speaker"]):
            for row in (previous, current):
                row.update(overlap_separated=True, overlap_group=f"import_{row['start']}")
    return {"segments": segments, "speakers": {key: name for name, key in ids.items()}}


def read_captions(path, duration):
    """Keep effective caption times, including saved timing edits and simultaneous speakers."""
    path = Path(path)
    if path.suffix.lower() == ".json":
        data = read_transcript(path)
    elif path.suffix.lower() in {".srt", ".txt"}:
        data = _read_text_file(path)
    else:
        raise ValueError("文字起こし結果のJSON、SRT、または時刻付きTXTを選んでください。")
    names = data.get("speakers") or {}
    if not isinstance(names, dict):
        raise ValueError("話者名の形式を確認してください。")
    end_cs = math.floor(duration * 100 + 1e-6) if duration is not None else None
    rows, speakers = [], {}
    skipped = shortened = 0
    for number, source in enumerate(data["segments"], 1):
        if not isinstance(source, dict) or not isinstance(source.get("text"), str) or "\x00" in source["text"]:
            raise ValueError(f"{number}件目の文章を確認してください。")
        text = source["text"].strip()
        if not text:
            continue
        try:
            start, end = checked_interval(source.get("caption_timing", source))
        except ValueError as exc:
            raise ValueError(f"{number}件目の表示時刻が不正です。{exc}") from exc
        if end_cs is not None:
            if round(start * 100) >= end_cs:
                skipped += 1
                continue
            if round(end * 100) > end_cs:
                shortened += 1
                end = end_cs / 100
        key = source.get("speaker") or ""
        if (not isinstance(key, str) or not isinstance(names.get(key, ""), str)
                or "\x00" in key or "\x00" in names.get(key, "")):
            raise ValueError(f"{number}件目の話者名を確認してください。")
        if key:
            speakers[key] = speaker_name(key, names)
        row = dict(start=start, end=end, text=text, speaker=key, words=[], text_manual=True)
        if source.get("overlap_separated") and source.get("overlap_group"):
            row.update(overlap_separated=True, overlap_group=str(source["overlap_group"]))
        rows.append(row)
    if not rows:
        if skipped:
            raise ValueError("すべての字幕が動画の終了後に始まります。動画と記録の組み合わせを確認してください。")
        raise ValueError("この記録には字幕に使える文章がありません。")
    # Use the same overlap resolution as the preview, then fix the imported
    # intervals so later deletions cannot lengthen a neighbouring subtitle.
    segments = []
    for cue in timed_segments(rows):
        row = rows[cue["_caption_index"]]
        row["caption_timing"] = {"start": cue["start"], "end": cue["end"]}
        segments.append(row)
    skipped += len(rows) - len(segments)
    ensure_segment_ids(segments)
    return ImportedCaptions(segments, speakers, skipped, shortened)
