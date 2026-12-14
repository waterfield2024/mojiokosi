"""Commit the preview draft when the user saves edits or confirms MP4 export."""
from copy import deepcopy
from whisper_local.corrections.context_ai import write_json
from whisper_local.corrections.manual_corrections import prepare_edit, learn_edit
from whisper_local.speakers.speakers import normalize_names
from whisper_local.video.preview_speakers import TARGET, memory_links, validated_links


def save_preview_edits(app, preview, layout):
    edited_rows = preview.result["segments"]
    standalone = getattr(preview, "standalone", False)
    original = [] if standalone else app.segments
    original_ids = tuple(s.get("segment_id") for s in original)
    edited_ids = tuple(s.get("segment_id") for s in edited_rows)
    if (original_ids != getattr(preview, "original_segment_ids", edited_ids)
            or not all(edited_ids) or len(set(edited_ids)) != len(edited_ids)):
        raise ValueError("字幕の一覧が変わりました。プレビューを開き直してください。")
    links = validated_links(preview.result, app.speaker_memory)
    if standalone:
        data = {key: preview.result[key] for key in ("title", "source", "mode")}
        data["manual_subtitles"] = True
        old_names = {}
    else:
        data = deepcopy(app.result_data)
        old_names = app.speakers
    original_links = memory_links(data)
    by_id = {s["segment_id"]: s for s in original}
    rows = []
    for removed in by_id.keys() - set(edited_ids):
        data.get("live_text_edits", {}).pop(removed, None)
    changed_text, assignments = [], []
    for index, edited in enumerate(edited_rows):
        original_row = by_id.get(edited["segment_id"])
        if original_row is None:
            # Handwritten subtitles are not corrections of a recognition result.
            row = deepcopy(edited)
            row.pop(TARGET, None)
            rows.append(row)
            continue
        row = deepcopy(original_row)
        rows.append(row)
        if "caption_timing" in edited:row["caption_timing"] = dict(edited["caption_timing"])
        else:row.pop("caption_timing",None)
        text = str(edited["text"])
        if row["text"] != text:
            prepare_edit(row, row["text"], text, history=data.get("context_review", []))
            row.update(text=text,words=[],text_manual=True);changed_text.append(index)
            if data.get("mode")=="realtime" or row["segment_id"] in data.get("live_text_edits",{}):
                data.setdefault("live_text_edits",{})[row["segment_id"]] = {"text":text,"words":[]}
        speaker = edited.get("speaker","")
        if row.get("speaker","") != speaker or edited.get(TARGET):
            assignments.append((index,row.get("speaker","")))
            row.update(speaker=speaker,speaker_manual=True,speaker_review=False)
    # Discard unused identities created by intermediate dropdown choices.
    used = set(old_names) | {row.get("speaker") for row in rows}
    names = normalize_names(rows,{key:value for key,value in preview.result.get("speakers",{}).items() if key in used})
    if links:data.setdefault("speaker_memory_links",{}).update(links)
    changed_names = [(key,value) for key,value in names.items() if value != old_names.get(key)]
    for key,value in changed_names:data.setdefault("speaker_name_edits",{})[key] = value
    data.update(segments=rows,speakers=names,video_source=preview.result["video_source"],video_caption_layout=layout)
    data["video_export_mode"] = preview.result.get("video_export_mode", "source_video")

    # Keep the app and the learning stores untouched if the result cannot be saved.
    path = preview.folder / "edited.json"
    if standalone:
        # The main window may be showing the very record used for the import.
        # Preserve actual pending edits, but do not rewrite an untouched source.
        app.commit()
        if app.pending_text_edits:
            app.persist_edits()
    write_json(path, data)
    if standalone or original_ids != edited_ids:
        if app.history_window:
            app.history_window.stop_audio()
        selected = getattr(preview.timing, "index", None) or 0
        app.show_result_data(data, path, selected)
    else:
        app.result_data = data
        app.segments = rows
        app.speakers = names
        if app.selected is not None:
            app.editor.configure(state="normal");app.editor.delete("1.0","end")
            app.editor.insert("1.0",rows[int(app.selected)]["text"]);app.editor.edit_reset()
        app.refresh_speaker_rows()
    app.persist_live_speaker_edits()

    # Learn only the final saved edits, never intermediate preview changes or undo.
    count=0;errors=[]
    for index in changed_text:
        row=rows[index]
        try:count+=learn_edit(row,row["text"],row["text"])
        except (OSError,ValueError) as exc:errors.append(str(exc))
    if changed_text:
        app.manual_memory_status.set(f"プレビューの手動修正を{count}か所覚えました。" if not errors else
                                    "文章は保存済みです。手動修正の記憶は再試行が必要です："+errors[0])
        app.memory_status.set(app.manual_memory_status.get())
    # Rename linked profiles first. Learning an assignment reads the profile's
    # current name back into the subtitles. New speakers are enrolled only once.
    assigned = {rows[index].get("speaker") for index, _ in assignments}
    recorded = {row.get("speaker") for row in rows if row["segment_id"] in by_id}
    for key, name in changed_names:
        if key not in recorded or (key in assigned and key not in original_links):
            continue
        try:
            app.remember_named_speaker(key, name)
        except Exception as exc:
            app.memory_status.set(f"話者名は保存済みです。声の記憶を更新できませんでした：{exc}")
    for index,previous in assignments:
        try:app.learn_corrected_speaker(rows[index],previous)
        except Exception as exc:app.memory_status.set(f"話者は保存済みです。声の記憶を更新できませんでした：{exc}")
    app.persist_edits()
    if app.context_window and app.context_window.winfo_exists():app.context_window.refresh()
