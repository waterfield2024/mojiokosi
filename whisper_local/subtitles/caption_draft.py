"""Non-destructive preview changes. History can share unchanged rows and audio metadata."""
import math
import uuid

from whisper_local.subtitles.caption_timing import timed_segments, validate_change


def draft_copy(result, index=None):
    draft = dict(result, segments=list(result["segments"]))
    if index is not None:
        draft["segments"][index] = dict(draft["segments"][index])
        for key in ("speakers", "speaker_name_edits", "speaker_memory_links"):
            if key in draft:
                draft[key] = dict(draft[key])
    return draft


def remove_caption(result, index, duration):
    draft = draft_copy(result)
    rows = draft["segments"]
    rows.pop(index)
    # The renderer clips overlapping recognition results at the next start.
    # Preserve those boundaries instead of letting a neighbour fill the gap.
    before = {s["_caption_index"]: s["end"] for s in timed_segments(result["segments"], duration)}
    for cue in timed_segments(rows, duration):
        i = cue["_caption_index"]
        old_end = before.get(i if i < index else i + 1)
        if old_end is not None and cue["end"] > old_end:
            rows[i] = dict(rows[i], caption_timing={"start": cue["start"], "end": old_end})
    return draft


def caption_slot(result, position, duration):
    """Find up to three seconds of free space starting at or after the playhead."""
    start = max(0, round(position * 100))
    end = math.floor(duration * 100 + 1e-6)
    for row in timed_segments(result["segments"], duration):
        left, right = round(row["start"] * 100), round(row["end"] * 100)
        if right <= start:
            continue
        if left > start:
            end = min(end, left)
            break
        start = right
    if start >= end:
        raise ValueError("ここから先に空きがありません。字幕のない位置を選ぶか、字幕バーを短くしてください。")
    return start / 100, min(start + 300, end) / 100


def insert_caption(result, start, end, text, duration):
    text = text.strip()
    if not text:
        raise ValueError("字幕の文章を入力してください。")
    rows = result["segments"]
    timing = validate_change(rows, None, start, end, duration)
    position = next((row["_caption_index"] for row in timed_segments(rows, duration)
                     if row["start"] >= timing["end"]), len(rows))
    draft = draft_copy(result)
    # A neighbouring caption may have been moved away from its old speech time.
    # Keep the new interval independent of those old recognition boundaries.
    draft["segments"].insert(position, dict(**timing, caption_timing=timing, text=text, words=[], text_manual=True,
                                             segment_id=uuid.uuid4().hex, speaker=""))
    return draft, position
