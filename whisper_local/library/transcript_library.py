"""Read portable transcript records and match Japanese nouns between sessions."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
import json
import math
from pathlib import Path
import re
import stat

from whisper_local.core.result_media import result_file
from whisper_local.library.history_audio import playback_target
from whisper_local.speakers.speakers import speaker_name
from whisper_local.library.noun_search import kana, noun_key, query_reading, same_written_stem, spelling, spelling_variant, synonyms, token_reading


@dataclass(frozen=True)
class Utterance:
    start: float
    speaker: str
    text: str
    end: float | None
    separated_audio: str | None
    separated_offset: float


@dataclass(frozen=True)
class Record:
    path: Path
    session: Path
    date: datetime
    title: str
    lines: tuple
    media: dict


def record_playback_target(root, record, row_index):
    folder = record.path.parent
    if not result_file(root, record.path.relative_to(root), {'.json'}):
        raise FileNotFoundError('記録が移動または削除されています。保存した記録を開き直してください。')
    line = record.lines[row_index]
    row = {'start': line.start, 'end': line.end, 'separated_audio': line.separated_audio,
           'separated_offset': line.separated_offset}
    try:
        return playback_target(record.media, folder, row)
    except FileNotFoundError:
        if folder == record.session:
            raise
        # A model comparison may keep its only copy of the recording in the parent.
        return playback_target({}, record.session, {'start': line.start, 'end': line.end})


def plain_directory(path):
    info = path.lstat()
    return stat.S_ISDIR(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def record_date(folder, original, chosen):
    for name in (folder.name, folder.parent.name):
        match = re.match(r'^(?:リアルタイム_|merged_)?(\d{8}_\d{6})(?:_|$)', name)
        if match:
            try:
                return datetime.strptime(match[1], '%Y%m%d_%H%M%S')
            except ValueError:
                pass
    return datetime.fromtimestamp((original or chosen).stat().st_mtime)


def read_transcript(path):
    path = Path(path)
    data = json.loads(path.read_text('utf-8-sig'))
    if not isinstance(data, dict) or not isinstance(data.get('segments'), list):
        raise ValueError('このアプリの結果ファイルではありません。')
    if (data.get('mode') == 'realtime' and path.name in {'result.json', 'edited.json'}
            and data.get('diarization', {}).get('engine') in (None, 'sherpa-onnx/streaming')):
        from whisper_local.speakers.live_speakers import apply_live_edits
        apply_live_edits(data, path.parent)
    return data


def read_record(root, folder, session):
    relative = folder.relative_to(root)
    original = result_file(root, relative / 'result.json', {'.json'})
    edited = result_file(root, relative / 'edited.json', {'.json'})
    candidates = sorted((p for p in (edited, original) if p),
                        key=lambda p: p.stat().st_mtime_ns, reverse=True)
    fallback = None
    failed = False
    for path in candidates:
        try:
            data = read_transcript(path)
            names = data.get('speakers') or {}
            lines = []
            for row in data['segments']:
                start = float(row['start'])
                if not math.isfinite(start * 1000) or not isinstance(row['text'], str):
                    raise ValueError('発言の形式が正しくありません。')
                lines.append(Utterance(max(0., start), speaker_name(row.get('speaker'), names),
                                       ' '.join(row['text'].splitlines()), row.get('end'),
                                       row.get('separated_audio'), row.get('separated_offset', 0)))
            title = str(data.get('title') or session.name)
            if folder != session and folder.name in ('whisper', 'granite'):
                title += f'（{folder.name.title()}）'
            media = {k: data[k] for k in ('audio_file', 'mode', 'recording_complete', 'source', 'source_mode') if k in data}
            record = Record(path, session, record_date(folder, original, path), title, tuple(lines), media)
            # The editor can save a live checkpoint just as the worker finishes writing the full recording.
            if path == edited and original and data.get('mode') == 'realtime' and data.get('live_incomplete'):
                fallback = record
                continue
            if fallback and data.get('live_incomplete'):
                return fallback, failed
            return record, failed
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
            failed = True
    return fallback, failed


def load_records(root, cancelled=lambda: False):
    root = Path(root)
    records = []
    skipped = 0
    try:
        if not plain_directory(root):
            raise ValueError('記録の保存先を読み込めません。')
    except FileNotFoundError:
        return [], 0
    for session in root.iterdir():
        if cancelled():
            break
        try:
            if not plain_directory(session):
                continue
            folders = [session]
            if result_file(root, session.relative_to(root) / 'comparison.json', {'.json'}):
                folders += [p for p in session.iterdir()
                            if (p.name in ('whisper', 'granite') or p.name.startswith('merged_')) and plain_directory(p)]
            for folder in folders:
                record, failed = read_record(root, folder, session)
                if record is not None:
                    records.append(record)
                skipped += int(failed)
        except OSError:
            skipped += 1
    return sorted(records, key=lambda r: (r.date, str(r.path)), reverse=True), skipped


# Normalize full-width Latin letters before tokenization without shifting character offsets.
_WIDTH = str.maketrans({code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)})
_NOUN_TYPES = {'固有名詞', '一般', 'サ変接続', '形容動詞語幹', '副詞可能', 'ナイ形容詞語幹'}


def noun_spans(text, tokenizer):
    source = text.translate(_WIDTH)
    starts = []
    end = 0
    for token in tokenizer.tokenize(source):
        start = source.find(token.surface, end)
        if start < 0:
            starts.clear()
            continue
        if start != end:
            starts.clear()
        end = start + len(token.surface)
        pos, subtype, *_ = token.part_of_speech.split(',')
        standalone = pos == '名詞' and subtype in _NOUN_TYPES and any(c.isalpha() for c in token.surface)
        if not standalone and not (pos == '名詞' and subtype == '接尾' and starts):
            starts.clear()
            continue
        reading = token_reading(token)
        prefixes = starts[-3:] if standalone else starts
        starts = [(first, previous + reading if previous and reading else '') for first, previous in prefixes]
        if standalone:
            starts.append((start, reading))
        for first, pronunciation in starts:
            yield first, end, text[first:end], pronunciation


@dataclass
class NounIndex:
    labels: dict
    rows: dict
    spans: list
    forms: dict
    readings: dict

    def at(self, row, offset, shared=()):
        matches = [(key in shared, end - start, key) for start, end, key in self.spans[row] if start <= offset < end]
        return max(matches)[2] if matches else None


def index_nouns(record, tokenizer, cancelled=lambda: False):
    labels, rows, spans = {}, defaultdict(list), []
    forms, readings = defaultdict(set), defaultdict(set)
    for number, line in enumerate(record.lines):
        if cancelled():
            return None
        found = []
        for start, end, surface, reading in noun_spans(line.text, tokenizer):
            key = noun_key(surface)
            if key not in labels:
                labels[key] = surface
                forms[spelling_variant(key)].add(key)
            if reading:
                readings[reading].add(key)
            if not rows[key] or rows[key][-1] != number:
                rows[key].append(number)
            found.append((start, end, key))
        spans.append(found)
    return NounIndex(labels, dict(rows), spans, dict(forms), dict(readings))


@dataclass(frozen=True)
class NounHit:
    record: int
    row: int
    key: str
    reason: str


def related_rows(records, indexes, selected, key):
    for number, record in enumerate(records):
        if record.session != records[selected].session and number in indexes:
            for row in indexes[number].rows.get(key, ()):
                yield number, row


def search_nouns(records, indexes, selected, key, *, include_near=False, synsets=None):
    key = noun_key(key.strip())
    if not key or not indexes:
        return []
    if not include_near:
        return [NounHit(i, row, key, '完全一致') for i, row in related_rows(records, indexes, selected, key)]
    form = spelling(key)
    variant = spelling_variant(key)
    reading = query_reading(key) if len(key) <= 128 else ''
    equivalents = {spelling_variant(word) for word in synonyms(key, synsets or {})}
    reasons = ('完全一致', '表記違い', '同じ読み', '類義語')
    ranked = [[] for _ in reasons]
    for number, record in enumerate(records):
        if record.session == records[selected].session or number not in indexes:
            continue
        index = indexes[number]
        candidates = {key: 0}
        for word in index.forms.get(variant, ()):
            candidates.setdefault(word, 1)
        for word in index.readings.get(reading, ()):
            if kana(form) or kana(spelling(word)) or same_written_stem(key, word):
                candidates.setdefault(word, 2)
        for equivalent in equivalents:
            for word in index.forms.get(equivalent, ()):
                candidates.setdefault(word, 3)
        best = {}
        for word, rank in sorted(candidates.items(), key=lambda item: (item[1], item[0])):
            for row in index.rows.get(word, ()):
                best.setdefault(row, (rank, word))
        for row in sorted(best):
            rank, word = best[row]
            ranked[rank].append(NounHit(number, row, word, reasons[rank]))
    return [hit for group in ranked for hit in group]
