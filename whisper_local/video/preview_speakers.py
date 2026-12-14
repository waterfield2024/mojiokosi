"""Speaker choices and edits in the private MP4 preview draft."""
from collections import Counter

from whisper_local.speakers.speakers import UNKNOWN, default_name, normalize_names, speaker_name

TARGET = "_preview_registered_target"
NEW_SPEAKER = ("new", "")


def memory_links(result):
    links = {key: value["id"] for key, value in result.get("remembered_speakers", {}).items() if value.get("id")}
    links.update(result.get("speaker_memory_links", {}))
    return links


def speaker_choices(result, profiles, original_speakers=()):
    """Keep video and memory IDs distinct even when their display names coincide."""
    rows = result["segments"]
    names = normalize_names(rows, result.get("speakers"))
    # Preserve the video's original speakers even after reassigning their last
    # line. Never offer a temporary registered identity as an editable local one.
    links = memory_links(result)
    video_ids = set(original_speakers) | {row.get("speaker") for row in rows if not row.get(TARGET)}
    local = {key: name for key, name in names.items() if key and (key in video_ids or key not in links)}
    represented = {links[key] for key, name in local.items()
                   if key in links and profiles.get(links[key], {}).get("name") == name}
    counts = Counter(local.values())
    choices = {("video", ""): "未設定"}
    for key, name in local.items():
        choices[("video", key)] = name if counts[name] == 1 else f"{name}（{default_name(key)}）"
    choices[NEW_SPEAKER] = "＋ 新しい話者"
    counts = Counter(profile["name"] for profile in profiles.values())
    suffixes = Counter((profile["name"], key[-6:]) for key, profile in profiles.items())
    for key, profile in sorted(profiles.items(), key=lambda pair: (pair[1]["name"], pair[0])):
        if key in represented:
            continue
        name = profile["name"]
        short = key[-6:] if suffixes[name, key[-6:]] == 1 else key
        suffix = f"（{short}）" if counts[name] > 1 else ""
        choices[("registered", key)] = f"登録済み　{name}{suffix}"
    return choices


def _new_id(result):
    used = set(result.get("speakers", {})) | set(memory_links(result))
    used.update(row.get("speaker") for row in result["segments"])
    number = 0
    while f"speaker_{number:02d}" in used:
        number += 1
    return f"speaker_{number:02d}"


def edit_speaker(result, index, choice, name, profiles):
    """Selecting a person affects one caption. Renaming a video speaker is shared."""
    kind, speaker = choice
    if kind == "registered":
        assign_registered(result, index, speaker, profiles)
        return
    name = name.strip()
    row = result["segments"][index]
    if (not name and (speaker or choice == NEW_SPEAKER)) or len(name) > 30 or any(ord(c) < 32 for c in name):
        raise ValueError("話者名は改行を含まない1〜30文字で入力してください。")
    previous_name = speaker_name(speaker, result.get("speakers"))
    if choice == NEW_SPEAKER or (speaker in ("", UNKNOWN) and name != previous_name):
        speaker = _new_id(result)
    if row.get("speaker", "") != speaker or TARGET in row:
        row.update(speaker=speaker, speaker_manual=True, speaker_review=False)
        row.pop(TARGET, None)
    if speaker and name != previous_name:
        result.setdefault("speakers", {})[speaker] = name
        result.setdefault("speaker_name_edits", {})[speaker] = name


def assign_registered(result, index, target, profiles):
    profile = profiles.get(target)
    if profile is None:
        raise ValueError("選んだ登録済みの話者は削除されています。一覧から選び直してください。")
    name = profile["name"]
    links = memory_links(result)
    # Reuse an identity only when its displayed name also matches. Never rebind
    # the old session speaker: other captions may still correctly belong to it.
    speaker = next((key for key, value in links.items() if value == target
                    and key not in ("", UNKNOWN) and speaker_name(key, result.get("speakers")) == name), None)
    if speaker is None:
        speaker = _new_id(result)
    result["segments"][index].update(speaker=speaker, speaker_manual=True, speaker_review=False)
    result["segments"][index][TARGET] = target
    result.setdefault("speakers", {})[speaker] = name
    result.setdefault("speaker_name_edits", {})[speaker] = name
    result.setdefault("speaker_memory_links", {})[speaker] = target


def validated_links(result, store):
    """Recheck selected identities before saving or touching learning stores."""
    selected = [row for row in result["segments"] if row.get(TARGET)]
    if not selected:return {}
    profiles = store.load()
    links = memory_links(result)
    required = {}
    for row in selected:
        target, speaker = row[TARGET], row["speaker"]
        if target not in profiles:
            raise ValueError("選んだ登録済みの話者は削除されています。「この字幕の話者」で選び直してください。")
        if profiles[target]["name"] != speaker_name(speaker, result.get("speakers")):
            raise ValueError("登録済みの話者名が変更されています。「この字幕の話者」で選び直して反映してください。")
        if links.get(speaker) != target:
            raise ValueError("話者の登録内容が変わりました。プレビューを開き直してください。")
        required[speaker] = target
    return required
