"""Apply messages from live transcription to the editor, history and subtitle overlay."""
from whisper_local.system.platform_support import IS_MAC
from whisper_local.recognition.speech_preferences import LABELS as SPEECH_LABELS, HINTS as SPEECH_HINTS


def remember_rejection(data, record, row):
    """Checkpoint a rejected change so that the worker cannot reapply it."""
    record['status'] = 'reverted'
    data.setdefault('live_text_edits', {})[record['segment_id']] = {
        'text': row['text'], 'words': list(row.get('words') or [])}
    data.setdefault('live_context_review_states', {})[record['id']] = 'reverted'


def append_new_records(data, records):
    history = data.setdefault('context_review', [])
    if not records:
        return []
    known = {record['id'] for record in history}
    additions = []
    for record in records:
        if record['id'] not in known:
            additions.append(record)
            known.add(record['id'])
    history.extend(additions)
    return additions


def can_apply_correction(row, record, manual_edits):
    """An asynchronous correction belongs to the original text and speaker."""
    if row is None or row['text'] != record['before'] or record['segment_id'] in manual_edits:
        return False
    return (record.get('origin') != 'live_organization'
            or row.get('speaker', '') == record.get('speaker', ''))


class LiveEventHandlers:
    def handle_live_event(self, event):
        kind = event['kind']
        if self.live_shortcut and self.live_shortcut.handle(event):
            return True
        if kind == 'live_speech_status':
            value = event.get('sensitivity')
            if value == SPEECH_LABELS.get(self.live_sensitivity.get()):
                self.live_speech_message.set('設定を反映しました。' + SPEECH_HINTS[value])
        elif kind == 'live_noise_status':
            self.live_noise_message.set(event['text'])
        elif kind == 'live_recording_status':
            self.live_record_status.set(event["text"])
            if event["text"].startswith("画面録画が停止"):
                self.live_screen_failed = True
        elif kind in ('live_context_status', 'live_overlap_status'):
            self.live_context_message.set(event['text'])
        elif kind == 'live_overlap_patch':
            from whisper_local.overlap.overlap_ui import receive_patch
            receive_patch(self, event['record'])
        elif kind == 'live_corrections':
            self._receive_corrections(event['records'])
        elif kind.startswith('live_preload_'):
            self._receive_preload(event)
        elif kind == 'live_devices':
            self._receive_devices(event)
        elif kind == 'live_open_tab':
            if self.live_active_mode == 'tab' and self.proc and not self.live_stop_requested:
                from whisper_local.capture.chrome_tab import open_chrome
                self.live_message.set('Chromeで「タブを選んで録画」を押してください。')
                try:
                    open_chrome(event['port'], event['token'])
                except Exception:
                    from tkinter import messagebox
                    self.stop_live()
                    self.window_settings.show('main', self.root)
                    messagebox.showerror('Chromeタブを録画', 'Google Chromeを開けません。インストールを確認してください。', parent=self.root)
        elif kind == 'live_tab_cancelled':
            self.completed = True  # No new result. Leave the existing transcript and media intact.
            self.stage = event['message'] or 'タブの録画をキャンセルしました。'
            self.window_settings.show('main', self.root)
            self.window_settings.show('realtime', self.live_window)
            for button in self.export_buttons:
                button.configure(state='normal' if self.segments else 'disabled')
            if event['message']:
                from tkinter import messagebox
                self.failed = True
                messagebox.showerror('タブ録画を開始できません', self.stage, parent=self.live_window)
        elif kind == 'live_ready':
            self._capture_started(event)
        elif kind == 'live_meter':
            self._update_meter(event)
        elif kind == 'live_preview':
            self._preview_utterance(event)
        elif kind == 'live_segments':
            self._receive_segments(event)
        elif kind == 'live_stopped':
            self._capture_stopped()
        else:
            return False
        return True

    def _receive_preload(self, event):
        kind = event['kind']
        if (not self.live_preloader or event.get("service_id") != self.live_preloader.id
                or event.get("token") != self.live_preload_token):
            return
        if kind == "live_preload_ready":
            self.live_preload_phase = "ready"
            if event.get('noise'):
                self.live_noise_message.set(event['noise']['text'])
        elif kind == "live_preload_error":
            self.live_preload_phase = "error"
            self.live_preload_text = event["message"]
        else:
            self.live_preload_text = event["text"]
        self.show_live_preload_status()
        self.update_live_controls()

    def _receive_devices(self, event):
        self.live_devices_loading = False
        if self.proc or self.live_capture_mode.get() == 'tab':
            return
        self.live_devices = event.get("devices", [])
        if self.live_window and self.live_window.winfo_exists():
            from collections import Counter
            from whisper_local.live.recording_settings import match_audio_device, audio_preference
            totals = Counter(d["name"] for d in self.live_devices)
            labels = [d["name"] + ("（既定）" if d.get("default") else "") for d in self.live_devices]
            labels = [label + (f"（出力 {i + 1}）" if totals[self.live_devices[i]["name"]] > 1 else "")
                      for i, label in enumerate(labels)]
            self.live_devices_combo.configure(values=labels)
            matched = match_audio_device(self.live_saved_audio_device, self.live_devices)
            if matched is not None:
                self.live_devices_combo.current(matched)
                self.live_saved_audio_device = audio_preference(self.live_devices[matched])
                self.live_device_notice = ""
                self.persist_live_recording_settings()
            else:
                self.live_device_name.set("")
                if self.live_saved_audio_device:
                    self.live_device_notice = "前回の音声出力先が見つからないか、同名の候補が複数あります。接続して「一覧を更新」するか、出力先を選び直してください。"
                else:
                    self.live_device_notice = "音声出力を取得できません。スピーカー／ヘッドホンを接続して「一覧を更新」してください。"
                if IS_MAC and not self.live_devices:
                    self.live_device_notice = 'BlackHole 2chが見つかりません。「Macの音声設定手順を開く」を確認してから一覧を更新してください。'
                if event.get("error"):
                    self.live_device_notice += " " + str(event["error"])[:100]
            self.update_live_controls()
            self.show_live_preload_status()

    def _capture_started(self, event):
        self.display_result(event["result_path"])
        self.live_recording = True
        self.live_phase = "capturing"
        self.live_active_mode = event.get("recording_mode", "audio")
        label = "取り込み中・画面録画ON" if self.live_active_mode == "screen" else "取り込み中・録音のみ"
        if self.live_active_mode == 'tab':
            label = "取り込み中・Chromeタブを録画"
        self.stage = f"{label} / {event['device']} — 動画を再生してください。"
        self.live_message.set(self.stage)
        if self.history_visible.get():
            self.open_history()
        self.update_video_controls()

    def _update_meter(self, event):
        if 'segmentation_warning' in event:
            if event['segmentation_warning']:
                self.live_boundary_hint.set(event['segmentation_warning'])
            else:
                self.update_live_boundary_hint()
        self.live_level.set(event["level"])
        seconds = int(event["seconds"])
        if self.live_recording and not self.live_stop_requested:
            if self.live_active_mode == 'tab':
                self.live_message.set(f"録画中 {seconds // 60:02}:{seconds % 60:02}・選んだChromeタブの映像と音声のみ")
                return
            label = "画面録画停止・録音は継続" if self.live_screen_failed else "画面録画ON" if self.live_active_mode == "screen" else "録音のみ"
            self.live_message.set(f"取り込み中 {seconds // 60:02}:{seconds % 60:02}・{label} / 音量が動かないときは出力先を確認してください。")

    def _preview_utterance(self, event):
        if event['utterance'] <= self.live_final_utterance or not self.overlay:
            return
        names = {**self.speakers, **event.get('speakers', {})}
        for key in (self.result_data or {}).get('speaker_name_edits', {}):
            if key in self.speakers:
                names[key] = self.speakers[key]
        self.overlay.set_speakers(names)
        self.overlay.show_partial(event['utterance'], event['segments'])

    def _is_blocked(self, record, *, notify):
        from whisper_local.corrections.correction_memory import filter_change
        try:
            _, blocked = filter_change(record['before'], record['after'])
            return blocked
        except (OSError, ValueError):
            if notify:
                self.live_context_message.set('覚えた誤修正を読み込めないため、この自動修正を見送りました。')
            return True

    def _receive_corrections(self, records):
        self.commit()
        # Index once per batch instead of rescanning a long recording for every correction.
        by_id = {row.get('segment_id'): row for row in self.segments}
        protected = False
        for record in append_new_records(self.result_data, records):
            key = record['segment_id']
            row = by_id.get(key)
            if not can_apply_correction(row, record, self.result_data.get('live_text_edits', {})):
                continue
            if self._is_blocked(record, notify=True):
                remember_rejection(self.result_data, record, row)
                protected = True
                continue
            row.setdefault('live_asr_text', row['text'])
            row.update(text=record['after'], words=[])
            if self.overlay:
                self.overlay.update_text(key, row['text'])
        self.refresh_live_corrected_text()
        if protected:
            self._save_rejections('誤修正を見送りましたが、結果を保存できませんでした')
        self._refresh_context_window()

    def _receive_segments(self, event):
        learned = event.get('learned_records', [])
        protected = False
        if learned:
            by_id = {row['segment_id']: row for row in event['segments']}
            for record in learned:
                row = by_id.get(record['segment_id'])
                if row is not None and self._is_blocked(record, notify=False):
                    row.update(text=record['before'], words=record.get('words_before') or [])
                    remember_rejection(self.result_data, record, row)
                    protected = True
        manual_names = self.result_data.get("speaker_name_edits", {}) if self.result_data else {}
        for key, name in event.get("speakers", {}).items():
            if key not in manual_names:
                self.speakers[key] = name
        if self.result_data is not None:
            self.result_data["remembered_speakers"] = event.get("remembered_speakers", {})
            append_new_records(self.result_data, learned)
        for row in event["segments"]:
            index = len(self.segments)
            self.segments.append(row)
            self.table.insert("", "end", iid=str(index), values=self.row_values(row))
        if event["segments"]:
            self.table.see(str(len(self.segments) - 1))
        if self.overlay:
            self.overlay.set_speakers(self.speakers)
            if 'utterance' in event:
                self.overlay.commit_utterance(event['utterance'], event['segments'])
            elif event['segments']:
                self.overlay.push_segments(event["segments"])
        if 'utterance' in event:
            self.live_final_utterance = max(self.live_final_utterance, event['utterance'])
        self.refresh_speaker_rows()
        self.refresh_history()
        self.check_pending_memories()
        self.update_speaker_controls()
        self.update_live_controls()
        if protected:
            self._save_rejections('記憶による修正を取り消しましたが、保存できませんでした')
        self._refresh_context_window()

    def _save_rejections(self, message):
        try:
            self.persist_edits()
        except OSError as exc:
            self.stage = f'{message}：{exc}'

    def _refresh_context_window(self):
        if self.context_window and self.context_window.winfo_exists():
            self.context_window.refresh()

    def _capture_stopped(self):
        self.live_recording = False
        self.live_phase = "finishing"
        self.live_level.set(0)
        self.live_message.set("録音停止済み。結果を保存・整理しています。")
        if self.overlay:
            self.overlay.clear()
        self._refresh_context_window()

    def live_speaker_editable(self):
        return bool(self.proc and self.operation == "realtime" and self.live_phase == "capturing")

    def refresh_live_corrected_text(self):
        self.refresh_speaker_rows()
        self.refresh_history()
        if self.selected is not None:
            self.editor.configure(state="normal")
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", self.segments[int(self.selected)]["text"])
            self.editor.edit_reset()
            if self.proc:
                self.editor.configure(state="disabled")
        self.result_data["segments"] = self.segments

    def persist_live_speaker_edits(self):
        if not self.result_path or not self.result_data or self.result_data.get("mode") != "realtime":
            return
        if self.result_data.get("diarization", {}).get("engine") not in (None, "sherpa-onnx/streaming"):
            return
        from whisper_local.speakers.live_speakers import EDITS_FILE
        from whisper_local.corrections.context_ai import write_json
        assignments = {row.get("segment_id") or row.get("id"): row["speaker"] for row in self.segments
                       if row.get("speaker_manual") and (row.get("segment_id") or row.get("id"))}
        correction_fields = ("voice_correction_key", "voice_correction", "voice_learning_pending", "voice_rejected_profiles")
        corrections = {row.get("segment_id") or row.get("id"): {k: row[k] for k in correction_fields if k in row}
                       for row in self.segments if row.get("voice_correction_key")}
        write_json(self.result_path.parent / EDITS_FILE, {"version": 3,
            "names": self.result_data.get("speaker_name_edits", {}), "assignments": assignments,
            "memory_links": self.result_data.get("speaker_memory_links", {}), "voice_corrections": corrections,
            "texts": self.result_data.get("live_text_edits", {}),
            'overlap_states': self.result_data.get('live_overlap_states', {}),
            "review_states": self.result_data.get("live_context_review_states", {})})
        if self.overlay and not self.overlay.closed:
            self.overlay.set_speakers(self.speakers)
            for row in self.segments:
                if row.get("speaker_manual"):
                    self.overlay.update_assignment(row.get("segment_id") or row.get("id"), row["speaker"])

    def finish_live_ui(self):
        self.check_pending_memories()
        if self.result_path:
            folder = str(self.result_path.parent.resolve())
            for key, intent in list(self.memory_pending.items()):
                if key[0] == folder:
                    self.extract_memory_profile(key, intent)
        self.live_recording = False
        self.live_phase = ""
        self.live_level.set(0)
        self.live_message.set("停止しました。結果はメイン画面で確認・修正できます。")
        self.cancel_button.configure(text="停止")
        if self.overlay:
            self.overlay.clear()
        if self.live_overlay_preview:
            self.apply_live_overlay_display()
        self.update_live_controls()
        if self.live_preloader:
            self.preload_live_models()
        self._refresh_context_window()
