"""Desktop controls for live loopback captions."""
from __future__ import annotations
from whisper_local.system.platform_support import python_executable, IS_MAC
import json
import subprocess
import threading
import uuid
import tkinter as tk
from tkinter import ttk, messagebox
from whisper_local.core.engine import ROOT, NO_WINDOW
from whisper_local.recognition.asr import COMPUTE_OPTIONS
from whisper_local.subtitles.subtitle_overlay import SubtitleOverlay
from whisper_local.recognition.recognition_models import LANG_OPTIONS, LIVE_MODELS, model_hint
from whisper_local.live.realtime_events import LiveEventHandlers
from whisper_local.recognition.speech_preferences import LABELS as SPEECH_LABELS, HINTS as SPEECH_HINTS
from whisper_local.live.live_prompt import WHISPER_MODELS
from whisper_local.live.utterance_audio import MODES as SEGMENTATION_MODES, pause_duration, utterance_limit


class RealtimeControls(LiveEventHandlers):
    def init_realtime(self):
        self.live_window = None
        self.live_shortcut = None
        from whisper_local.system.global_hotkey import LABEL
        self.live_hotkey_hint = tk.StringVar(value=f"{LABEL}：停止・再開")
        self.live_hotkey_error = ""
        self.overlay = None
        self.live_devices = []
        self.live_screens = []
        self.live_targets_mode = None
        from whisper_local.live.recording_settings import load_settings, settings_for, processing_preferences
        self.live_record_settings_error = ""
        try:
            settings = load_settings()
        except (OSError, ValueError) as exc:
            settings = settings_for("audio", {})
            self.live_record_settings_error = f"前回の録画設定を読み込めませんでした：{exc}"
        self.live_saved_record_settings = settings
        self.live_overlay_settings = settings["overlay"]
        self.live_saved_audio_device = settings["audio_device"]
        self.live_device_notice = ""
        self.live_devices_loading = False
        self.live_model_warning = ""
        self.live_target_selections = dict(settings["targets"])
        self.live_capture_mode = tk.StringVar(value=settings["mode"])
        self.live_target_error = ""
        self.live_screen_name = tk.StringVar()
        self.live_record_status = tk.StringVar(value="録音と文字起こしを保存します。画面の映像は録画しません。")
        self.live_active_mode = "audio"
        self.live_screen_failed = False
        self.live_capture_mode.trace_add("write", self.change_live_recording_mode)
        self.live_stop_requested = False
        self.live_recording = False
        self.live_phase = ""
        self.live_device_name = tk.StringVar()
        model_label = next((label for label, value in LIVE_MODELS.items() if value == settings["model"]), None)
        if model_label is None:
            model_label = "速度優先・base"
            self.live_model_warning = "前回の認識モデルが使えないため「速度優先・base」に戻しました。"
        self.live_model = tk.StringVar(value=model_label)
        processing = processing_preferences(settings["processing"], context_default=self.context_auto_apply.get())
        self.live_chunk = tk.StringVar(value=str(processing["chunk_seconds"]))
        self.live_segmentation = tk.StringVar(value=next(k for k,v in SEGMENTATION_MODES.items() if v == processing['segmentation']))
        self.live_pause = tk.StringVar(value=f"{processing['pause_seconds']:.1f}")
        self.live_max_utterance = tk.StringVar(value=str(processing['max_utterance_seconds']))
        self.live_interval_label = tk.StringVar()
        self.live_boundary_hint = tk.StringVar()
        self.live_final_utterance = -1
        self.update_live_boundary_hint()
        self.live_diarize = tk.BooleanVar(value=processing["live_diarize"])
        self.live_overlap = tk.BooleanVar(value=processing['live_overlap'])
        self.live_context = tk.BooleanVar(value=processing["context_correct"])
        self.live_correct = tk.BooleanVar(value=processing["live_correct"])
        self.live_organize = tk.BooleanVar(value=processing['live_organize'])
        self.live_noise = tk.BooleanVar(value=processing['live_noise'] and not IS_MAC)
        self.live_previous_text = tk.BooleanVar(value=processing['live_previous_text'])
        self.live_sensitivity = tk.StringVar(value=next(label for label, key in SPEECH_LABELS.items()
                                                       if key == processing['speech_sensitivity']))
        self.live_speech_message = tk.StringVar(value=SPEECH_HINTS[processing['speech_sensitivity']])
        self.live_noise_message = tk.StringVar(value='ノイズ除去：準備前' if self.live_noise.get() else 'ノイズ除去：OFF（元の音声で認識）')
        self.live_context_message = tk.StringVar(value=self.live_text_processing_hint())
        self.live_show = tk.BooleanVar(value=settings["display"]["show"])
        self.live_lock = tk.BooleanVar(value=settings["display"]["locked"])
        self.live_overlay_preview = False
        self.live_overlay_hint = tk.StringVar(value="白文字・黒縁／表示・固定も自動保存。")
        self.live_font = tk.IntVar(value=self.live_overlay_settings["font_size"])
        self.live_width = tk.IntVar(value=self.live_overlay_settings["extent"] or min(1100, max(480, self.root.winfo_screenwidth() - 120)))
        from whisper_local.subtitles.vertical_subtitles import DIRECTIONS, POSITIONS, load_settings
        try:
            settings = load_settings()
        except (OSError, ValueError) as exc:
            settings = {"direction": "horizontal", "vertical_position": "right"}
            self.stage = f"字幕は標準設定で開始します：{exc}"
        direction = settings["direction"]
        self.vertical_position = settings["vertical_position"]
        self.caption_direction = tk.StringVar(value=next(k for k, v in DIRECTIONS.items() if v == direction))
        self.caption_position = tk.StringVar(value=next(k for k, v in POSITIONS.items() if v == self.vertical_position) if direction == "vertical" else "下中央")
        self.caption_direction.trace_add("write", self.change_caption_direction)
        self.caption_position.trace_add("write", self.change_caption_position)
        self.live_message = tk.StringVar(value="取り込む音声出力を選んでください。")
        self.live_level = tk.DoubleVar(value=0)
        self.live_preloader = None
        self.live_preload_phase = "idle"
        self.live_preload_key = None
        self.live_preload_token = None
        self.live_preload_text = ""
        self.live_preload_timer = None
        self.root.bind("<Destroy>", self.close_live_preloader, add="+")

    def ensure_live_preloader(self):
        from whisper_local.live.live_process import PersistentLiveProcess
        if self.live_preloader is None or not self.live_preloader.alive():
            if self.live_preloader:
                self.live_preloader.close(wait=False)
            self.live_preloader = PersistentLiveProcess(self.events)
        return self.live_preloader

    def live_model_settings(self):
        return {"model": LIVE_MODELS[self.live_model.get()],
                "compute": COMPUTE_OPTIONS[self.compute.get()], "live_diarize": self.live_diarize.get(),
                "live_correct": self.live_correct.get(), "live_noise": self.live_noise.get(),
                "live_organize": self.live_organize.get(),
                'speech_sensitivity': SPEECH_LABELS[self.live_sensitivity.get()]}

    def schedule_live_preload(self, *args):
        if self.proc or not self.live_window or not self.live_window.winfo_exists():
            return
        if self.live_preload_timer:
            self.root.after_cancel(self.live_preload_timer)
        self.live_preload_phase = "loading"
        self.live_preload_text = "選択したモデルを準備しています…"
        self.live_preload_token = None
        self.show_live_preload_status()
        self.update_live_controls()
        self.live_preload_timer = self.root.after(200, self.preload_live_models)

    def preload_live_models(self):
        if self.live_preload_timer:
            self.root.after_cancel(self.live_preload_timer)
        self.live_preload_timer = None
        if self.proc:
            return
        settings = self.live_model_settings()
        if (self.live_preloader and self.live_preloader.alive() and self.live_preload_key == settings
                and self.live_preload_phase == "ready"):
            self.show_live_preload_status()
            self.update_live_controls()
            return
        self.live_preload_phase = "loading"
        self.live_preload_text = "文字起こし・話者判別のモデルを先読みしています…"
        try:
            self.live_preload_key = settings
            self.live_preload_token = self.ensure_live_preloader().prepare(settings)
        except Exception as exc:
            self.live_preload_phase = "error"
            self.live_preload_text = str(exc)
        self.show_live_preload_status()
        self.update_live_controls()

    def show_live_preload_status(self):
        if self.proc:
            return
        tab = self.live_capture_mode.get() == "tab"
        if self.live_preload_phase == "ready":
            device = self.live_preloader.info.get("device", "") if self.live_preloader else ""
            message = f"モデル準備完了 / {device}。停止後も保持します。開始後「取り込み中」になったら動画を再生してください。"
            if tab:
                message = f"モデル準備完了 / {device}。「リアルタイム開始」を押すとChromeでタブを選べます。"
            elif self.live_device_notice:
                message = self.live_device_notice + "\nモデル準備完了。音声出力を選ぶと開始できます。"
            if self.live_preloader and self.live_preloader.info.get("speaker_warning"):
                message += " 話者判別の準備は開始時に再試行します。"
        elif self.live_preload_phase == "error":
            message = "モデルを準備できません。「準備を再試行」を押してください。 " + self.live_preload_text[:120]
        else:
            message = self.live_preload_text
        if not tab and self.live_device_notice and self.live_preload_phase != "ready":
            message = self.live_device_notice + "\n" + message
        if self.live_model_warning:
            message = self.live_model_warning + "\n" + message
        if self.live_hotkey_error:
            message = self.live_hotkey_error + "\n" + message
        self.live_message.set(message)

    def close_live_preloader(self, event):
        if event.widget is self.root:
            if self.live_preload_timer:
                self.root.after_cancel(self.live_preload_timer)
                self.live_preload_timer = None
            if self.live_preloader:
                self.live_preloader.close(wait=False)

    def build_live_button(self, parent):
        self.live_button = ttk.Button(parent, text="PC音声をリアルタイム…", command=self.open_live)
        self.live_button.pack(side="right")
        self.live_model.trace_add("write", self.change_live_model)
        self.live_noise.trace_add('write', self.change_live_noise)
        self.live_sensitivity.trace_add('write', self.change_live_sensitivity)
        self.compute.trace_add("write", self.schedule_live_preload)
        for variable in (self.live_diarize, self.live_overlap, self.live_correct, self.live_organize):
            variable.trace_add("write", lambda *args: self.change_live_processing(preload=True))
        for variable in (self.live_context, self.live_chunk, self.live_previous_text):
            variable.trace_add("write", lambda *args: self.change_live_processing(preload=False))
        self.live_segmentation.trace_add('write', self.change_live_segmentation)
        self.live_pause.trace_add('write', self.change_live_pause)
        self.live_max_utterance.trace_add('write', self.change_live_max_utterance)

    def update_live_controls(self):
        self.live_button.configure(state="normal" if not self.proc or self.operation == "realtime" else "disabled")
        if self.live_window and self.live_window.winfo_exists():
            busy = bool(self.proc)
            ready = self.live_preload_phase == "ready"
            retry = self.live_preload_phase == "error"
            tab = self.live_capture_mode.get() == "tab"
            has_source = tab or (not self.live_devices_loading and self.selected_live_audio_device())
            self.live_start_button.configure(
                state="normal" if not busy and (retry or (ready and has_source)) else "disabled",
                text="準備を再試行" if retry and not busy else "モデル準備中…" if not ready and not busy else "リアルタイム開始")
            if hasattr(self, "live_names_button"):
                self.live_names_button.configure(state="normal" if self.segments and (not busy or self.live_speaker_editable()) else "disabled")
            self.live_stop_button.configure(state="normal" if busy and self.operation == "realtime" else "disabled",
                                            text="処理を中止" if self.live_stop_requested else "停止して保存")
            self.live_devices_combo.configure(state="disabled" if tab or busy or self.live_devices_loading else "readonly")
            self.live_refresh.configure(state="disabled" if tab or busy or self.live_devices_loading else "normal")
            self.live_model_combo.configure(state="disabled" if busy else "readonly")
            self.live_chunk_combo.configure(state="disabled" if busy else "readonly")
            self.live_segmentation_combo.configure(state='disabled' if busy else 'readonly')
            boundary_state = ('readonly' if SEGMENTATION_MODES[self.live_segmentation.get()] == 'utterance'
                              and (not busy or self.operation == 'realtime') else 'disabled')
            self.live_pause_combo.configure(state=boundary_state)
            self.live_max_utterance_combo.configure(state=boundary_state)
            self.live_previous_check.configure(state='normal' if not busy and LIVE_MODELS[self.live_model.get()] in WHISPER_MODELS else 'disabled')
            self.update_screen_controls()
            for control in self.live_post_controls:
                control.configure(state="disabled" if busy else "normal")

    def open_live(self):
        if self.proc and self.operation != "realtime":
            return
        if self.live_window and self.live_window.winfo_exists():
            self.window_settings.show("realtime", self.live_window)
            if not self.proc:
                self.refresh_live_screens()
                self.refresh_live_devices()
                self.preload_live_models()
            return
        from whisper_local.live.realtime_settings_ui import build_live_settings
        win = self.live_window = tk.Toplevel(self.root)
        build_live_settings(self, win)
        self.window_settings.attach(win, "realtime")
        self.update_live_controls()
        self.refresh_live_screens()
        self.refresh_live_devices()
        self.preload_live_models()

    def update_screen_controls(self, *args):
        if not hasattr(self, "live_screen_combo") or not self.live_screen_combo.winfo_exists():
            return
        busy = bool(self.proc)
        mode = self.live_capture_mode.get()
        screen = mode in {"screen", "window"}
        for panel, visible in ((self.live_device_panel, mode != "tab"), (self.live_target_panel, screen)):
            if visible and not panel.winfo_manager():
                panel.pack(before=self.live_record_hint, fill="x", pady=(0, 4))
            elif not visible:
                panel.pack_forget()
        for button in self.live_record_buttons:
            button.configure(state="disabled" if busy else "normal")
        self.live_screen_combo.configure(state="readonly" if screen and not busy else "disabled")
        self.live_screen_refresh.configure(state="normal" if screen and not busy else "disabled")
        if not busy:
            if mode != self.live_targets_mode:self.refresh_live_screens()
            self.show_live_recording_hint()

    def remember_live_recording_target(self):
        if self.live_targets_mode not in {"screen", "window"} or not hasattr(self, "live_screen_combo"):
            return
        if not self.live_screen_combo.winfo_exists():return
        index = self.live_screen_combo.current()
        if 0 <= index < len(self.live_screens):
            self.live_target_selections[self.live_targets_mode] = dict(self.live_screens[index])

    def persist_live_recording_settings(self):
        if getattr(self, 'data_transfer_active', False):return
        from whisper_local.live.recording_settings import settings_for, save_settings
        try:
            data = settings_for(self.live_capture_mode.get(), self.live_target_selections,
                                LIVE_MODELS[self.live_model.get()], self.live_saved_audio_device, self.live_overlay_settings,
                                self.live_processing_settings(), {"show": self.live_show.get(), "locked": self.live_lock.get()},
                                {"visible": self.history_visible.get(), "limit": self.history_limit, "side": self.history_side})
            if data != self.live_saved_record_settings:
                save_settings(data)
                self.live_saved_record_settings = data
                self.live_record_settings_error = ""
        except (OSError, ValueError) as exc:
            self.live_record_settings_error = f"次回用の録画設定を保存できませんでした：{exc}"

    def change_live_recording_mode(self, *args):
        if self.proc:return
        was_tab = self.live_targets_mode == "tab"
        self.remember_live_recording_target()
        self.update_live_controls()
        if was_tab and self.live_capture_mode.get() != "tab":
            self.refresh_live_devices()
        self.show_live_preload_status()
        self.persist_live_recording_settings()
        self.show_live_recording_hint()

    def choose_live_recording_target(self, event=None):
        if self.proc:return
        self.remember_live_recording_target()
        self.persist_live_recording_settings()
        self.show_live_recording_hint()

    def show_live_recording_hint(self):
        mode = self.live_capture_mode.get()
        if self.live_record_settings_error:
            text = self.live_record_settings_error
        elif self.live_target_error:
            text = self.live_target_error
        elif mode == "tab":
            text = ("選んだタブの映像と音声だけを録画・文字起こしします。開始後、Chromeで「タブを選んで録画」を押し、"
                    "「タブの音声も共有」をオンにしてください。タブは毎回選びます。")
        elif mode == "audio":
            text = "録音と文字起こしを保存します。映像は録画しません。この設定は次回も復元します。"
        elif not hasattr(self, "live_screen_combo") or not self.live_screen_combo.winfo_exists() or self.live_screen_combo.current() < 0:
            name = "ウィンドウ" if mode == "window" else "画面"
            if self.live_target_selections.get(mode):
                text = f"前回の{name}を特定できません。「一覧を更新」または録画する対象を選び直してください。"
            else:
                text = f"録画する{name}を選んでください。選んだ設定は次回も復元します。"
        elif mode == "window":
            text = "選んだ設定は次回も復元します。最小化中は映像を保持し、閉じると停止。音声は出力先全体です。"
        else:
            text = "選んだ画面と設定は次回も復元します（最大1080p・15fps）。字幕は停止後に付けて保存できます。"
        self.live_record_status.set(text)

    def refresh_live_screens(self):
        if self.proc:return
        self.remember_live_recording_target()
        mode = self.live_capture_mode.get()
        self.live_targets_mode = mode
        previous = self.live_target_selections.get(mode, {})
        self.live_target_error = ""
        if mode == "tab":
            self.live_screens = []
            self.live_screen_combo.configure(values=[])
            self.live_screen_name.set("")
            self.show_live_recording_hint()
            return
        try:
            from whisper_local.capture.screen_capture import monitors
            from whisper_local.capture.window_capture import windows, window_state
            from whisper_local.live.recording_settings import match_target
            self.live_screens = windows() if mode == "window" else monitors() if mode == "screen" else []
            labels = [m["label"] for m in self.live_screens]
            self.live_screen_combo.configure(values=labels)
            reopened = bool(mode == "window" and previous and window_state(previous) == "closed")
            matched = match_target(mode, previous, self.live_screens, allow_reopened=reopened)
            if matched is not None:self.live_screen_combo.current(matched)
            else:self.live_screen_name.set("")
            self.remember_live_recording_target()
        except Exception as exc:
            self.live_screens = []
            self.live_screen_combo.configure(values=[]);self.live_screen_name.set("")
            self.live_target_error = f"録画対象の一覧を取得できませんでした：{exc}"
        self.persist_live_recording_settings()
        self.show_live_recording_hint()

    def refresh_live_devices(self):
        if self.proc or self.live_devices_loading or self.live_capture_mode.get() == "tab":
            return
        self.live_devices_loading = True
        self.live_device_notice = "音声出力を確認しています…"
        self.show_live_preload_status()
        self.update_live_controls()
        python = python_executable()
        def read():
            try:
                result = subprocess.run([str(python), "-X", "utf8", '-m', 'whisper_local.live.realtime', "--list-devices"], cwd=ROOT,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, creationflags=NO_WINDOW)
                parsed = json.loads(result.stdout.decode("utf-8"))
                self.events.put({"kind": "live_devices", **parsed})
            except Exception as exc:
                self.events.put({"kind": "live_devices", "error": str(exc)})
        threading.Thread(target=read, daemon=True).start()

    def selected_live_audio_device(self):
        combo = getattr(self, "live_devices_combo", None)
        if combo is None or not combo.winfo_exists():return None
        index = combo.current()
        return self.live_devices[index] if 0 <= index < len(self.live_devices) else None

    def choose_live_audio_device(self, event=None):
        if self.proc or self.live_devices_loading:return
        device = self.selected_live_audio_device()
        if device:
            from whisper_local.live.recording_settings import audio_preference
            self.live_saved_audio_device = audio_preference(device)
            self.live_device_notice = ""
            self.persist_live_recording_settings()
            self.show_live_recording_hint()
        self.show_live_preload_status()
        self.update_live_controls()

    def change_live_model(self, *args):
        if self.live_model.get() not in LIVE_MODELS:return
        self.live_model_warning = ""
        self.persist_live_recording_settings()
        self.show_live_recording_hint()
        if hasattr(self, "live_model_message"):
            self.live_model_message.set(model_hint(LIVE_MODELS[self.live_model.get()]))
        self.schedule_live_preload()

    def live_processing_settings(self):
        from whisper_local.live.recording_settings import processing_preferences
        return processing_preferences({"live_diarize": self.live_diarize.get(), "live_correct": self.live_correct.get(),
                                       'live_overlap': self.live_overlap.get(),
                                       'live_organize': self.live_organize.get(),
                                       "context_correct": self.live_context.get(), "chunk_seconds": int(self.live_chunk.get()),
                                       'live_noise': self.live_noise.get(),
                                       'live_previous_text': self.live_previous_text.get(),
                                       'segmentation': SEGMENTATION_MODES[self.live_segmentation.get()],
                                       'pause_seconds': float(self.live_pause.get()),
                                       'max_utterance_seconds': int(self.live_max_utterance.get()),
                                       'speech_sensitivity': SPEECH_LABELS[self.live_sensitivity.get()]})

    def update_live_boundary_hint(self):
        utterance = SEGMENTATION_MODES[self.live_segmentation.get()] == 'utterance'
        self.live_interval_label.set('字幕の更新間隔' if utterance else '音声を区切る間隔')
        self.live_boundary_hint.set(f'無音{self.live_pause.get()}秒／上限{self.live_max_utterance.get()}秒で確定。録音中も変更できます。\n'
                                    '途中は暫定字幕を更新。長い設定ほど確定までの時間と処理負荷が増えます。'
                                    if utterance else '設定した秒数、または短い無音で区切って認識します。')

    def change_live_segmentation(self, *args):
        self.update_live_boundary_hint()
        self.change_live_processing(preload=False)
        self.update_live_controls()

    def change_live_pause(self, *args):
        try:
            value = pause_duration(float(self.live_pause.get()))
        except ValueError:
            return
        self.persist_live_recording_settings()
        self.update_live_boundary_hint()
        if self.proc and self.operation == 'realtime':
            from whisper_local.corrections.context_ai import write_json
            try:
                write_json(self.job / 'pause-control.json', {'pause_seconds': value})
            except OSError as exc:
                self.live_boundary_hint.set('無音の長さの変更を送信できませんでした：' + str(exc))

    def change_live_max_utterance(self, *args):
        try:
            value = utterance_limit(int(self.live_max_utterance.get()))
        except ValueError:
            return
        self.persist_live_recording_settings()
        self.update_live_boundary_hint()
        if self.proc and self.operation == 'realtime':
            from whisper_local.corrections.context_ai import write_json
            try:
                write_json(self.job / 'utterance-control.json', {'max_utterance_seconds': value})
            except OSError as exc:
                self.live_boundary_hint.set('話し続けたときの上限の変更を送信できませんでした：' + str(exc))

    def change_live_sensitivity(self, *args):
        value = SPEECH_LABELS.get(self.live_sensitivity.get())
        if value is None:
            return
        self.persist_live_recording_settings()
        self.live_speech_message.set(SPEECH_HINTS[value])
        if self.proc and self.operation == 'realtime':
            from whisper_local.corrections.context_ai import write_json
            try:
                write_json(self.job / 'speech-control.json', {'sensitivity': value})
                self.live_speech_message.set('次の音声区間から反映します。' + SPEECH_HINTS[value])
            except OSError as exc:
                self.live_speech_message.set('感度の変更を送信できませんでした：' + str(exc))
        elif not self.proc:
            self.schedule_live_preload()

    def change_live_noise(self, *args):
        self.persist_live_recording_settings()
        if self.proc and self.operation == 'realtime':
            from whisper_local.corrections.context_ai import write_json
            try:
                write_json(self.job / 'noise-control.json', {'enabled': self.live_noise.get(), 'token': uuid.uuid4().hex})
                self.live_noise_message.set('ノイズ除去を次の音声区間から' + ('オンにします。準備中は元の音声で認識します。' if self.live_noise.get() else 'オフにします。'))
            except OSError as exc:
                self.live_noise_message.set('ノイズ除去の切り替えを送信できませんでした：' + str(exc))
        elif not self.proc:
            self.live_noise_message.set('ノイズ除去を準備しています…' if self.live_noise.get() else 'ノイズ除去：OFF（元の音声で認識）')
            self.schedule_live_preload()

    def change_live_processing(self, *, preload):
        self.persist_live_recording_settings()
        self.show_live_recording_hint()
        if not self.proc:
            self.live_context_message.set(self.live_text_processing_hint())
        if preload:self.schedule_live_preload()

    def live_text_processing_hint(self):
        if self.live_organize.get():
            return '字幕は先に表示し、直近の文章を後から整理します。単語・数字・話者は変えません。'
        return '字幕は先に表示し、校正できた部分を後から差し替えます。' if self.live_correct.get() else '字幕の自動修正：OFF'

    def ensure_overlay(self):
        if not self.overlay or self.overlay.closed:
            from whisper_local.subtitles.vertical_subtitles import DIRECTIONS
            self.overlay = SubtitleOverlay(self.root, self.live_font.get(), app=self, extent=self.live_width.get(),
                direction=DIRECTIONS[self.caption_direction.get()], vertical_position=self.vertical_position,
                positions=self.live_overlay_settings["positions"], on_change=self.save_live_overlay,
                visible=self.live_overlay_preview or self.live_show.get(), locked=False if self.live_overlay_preview else self.live_lock.get())
        return self.overlay

    def save_live_overlay(self, settings):
        self.live_overlay_settings = settings
        self.live_font.set(settings["font_size"])
        self.live_width.set(settings["extent"])
        self.persist_live_recording_settings()
        self.show_live_recording_hint()
        if self.live_record_settings_error:self.stage = self.live_record_settings_error

    def change_caption_direction(self, *args):
        from whisper_local.subtitles.vertical_subtitles import DIRECTIONS
        direction = DIRECTIONS.get(self.caption_direction.get())
        if not direction:
            return
        if self.overlay and not self.overlay.closed:
            self.overlay.set_direction(direction)
        self.sync_caption_position_controls()
        self.save_caption_settings()

    def sync_caption_position_controls(self):
        from whisper_local.subtitles.vertical_subtitles import POSITIONS
        vertical = self.caption_direction.get() == "縦書き"
        self.caption_position.set(next(k for k, v in POSITIONS.items() if v == self.vertical_position) if vertical else "下中央")
        for name in ("caption_position_combo", "live_position_combo"):
            combo = getattr(self, name, None)
            if combo is not None and combo.winfo_exists():
                combo.configure(values=list(POSITIONS) if vertical else ["下中央"], state="readonly" if vertical else "disabled")

    def change_caption_position(self, *args):
        from whisper_local.subtitles.vertical_subtitles import POSITIONS
        position = POSITIONS.get(self.caption_position.get())
        if self.caption_direction.get() != "縦書き" or not position or position == self.vertical_position:
            return
        self.vertical_position = position
        if self.overlay and not self.overlay.closed:
            self.overlay.set_vertical_position(position)
        self.save_caption_settings()

    def save_caption_settings(self):
        from whisper_local.subtitles.vertical_subtitles import DIRECTIONS, save_settings
        try:
            save_settings(DIRECTIONS[self.caption_direction.get()], self.vertical_position)
            self.stage = f"字幕を{self.caption_direction.get()}・{self.caption_position.get()}にしました。リアルタイム表示と次回のMP4出力に使います。"
        except OSError as exc:
            self.stage = f"字幕は切り替えましたが、設定を保存できません：{exc}"

    def preview_overlay(self):
        self.live_overlay_preview = True
        self.live_overlay_hint.set("位置調整中：一時的に表示・固定解除。")
        overlay = self.ensure_overlay()
        overlay.show(True)
        overlay.set_locked(False)
        if not self.live_recording:
            overlay.preview()

    def toggle_overlay(self):
        self.apply_live_overlay_display()
        self.persist_live_recording_settings()
        self.show_live_recording_hint()

    def lock_overlay(self):
        self.toggle_overlay()

    def apply_live_overlay_display(self):
        self.live_overlay_preview = False
        self.live_overlay_hint.set("白文字・黒縁／表示・固定も自動保存。")
        if self.live_show.get():self.ensure_overlay()
        if self.overlay and not self.overlay.closed:
            self.overlay.set_locked(self.live_lock.get())
            self.overlay.show(self.live_show.get())

    def resize_overlay(self):
        overlay = self.ensure_overlay()
        overlay.set_layout(self.live_font.get(), self.live_width.get())

    def start_live(self):
        tab = self.live_capture_mode.get() == "tab"
        if self.proc or (not tab and self.live_devices_loading):
            return
        if (self.live_preload_phase != "ready" or self.live_preload_key != self.live_model_settings()
                or not self.live_preloader or not self.live_preloader.alive()):
            self.preload_live_models()
            return
        device = None if tab else self.selected_live_audio_device()
        if not tab and device is None:
            messagebox.showerror("音声出力", "一覧を更新して音声の出力先を選んでください。", parent=self.live_window)
            return
        selected_screen = None
        if self.live_capture_mode.get() in {"screen", "window"}:
            try:
                screen_index = self.live_screen_combo.current()
                if screen_index < 0 or screen_index >= len(self.live_screens):
                    raise ValueError("一覧を更新して、録画する画面・ウィンドウを選んでください。")
                from whisper_local.capture.screen_capture import validate_target
                selected_screen = validate_target(self.live_screens[screen_index])
                if selected_screen.get("kind") != "window" and not self.ensure_overlay().capture_excluded:
                    raise RuntimeError("字幕を録画から除外できませんでした。Windowsを更新してアプリを起動し直してください。録音のみは利用できます。")
                if self.history_visible.get() and not self.ensure_history().capture_excluded:
                    raise RuntimeError("履歴を録画から除外できませんでした。「画面端に文字起こし履歴を表示」をオフにしてから録画してください。")
            except Exception as exc:
                messagebox.showerror("画面録画を開始できません", str(exc), parent=self.live_window)
                return
        if selected_screen:
            self.live_target_selections[self.live_capture_mode.get()] = dict(selected_screen)
        if device:
            from whisper_local.live.recording_settings import audio_preference
            self.live_saved_audio_device = audio_preference(device)
        self.persist_live_recording_settings()
        self.live_active_mode = "tab" if tab else "screen" if selected_screen else "audio"
        self.live_screen_failed = False
        review = getattr(self, "voice_review", None)
        if review and not review.closed:
            review.stop()
        self.persist_edits()
        self.live_stop_requested = False
        self.live_phase = "preparing"
        self.live_final_utterance = -1
        self.update_live_boundary_hint()
        self.live_recording = False
        self.live_level.set(0)
        self.live_context_message.set(self.live_text_processing_hint())
        self.live_message.set("準備中です。「取り込み中」と表示されたら動画を再生してください。")
        overlay = self.ensure_overlay()
        overlay.clear()
        self.apply_live_overlay_display()
        request = {"operation": "realtime", "device": device,
                   "recording_mode": self.live_active_mode, "screen_monitor": selected_screen,
                   "model": LIVE_MODELS[self.live_model.get()],
                   "language": LANG_OPTIONS[self.language.get()], "prompt": self.prompt.get("1.0", "end-1c").strip(),
                   "chunk_seconds": int(self.live_chunk.get()), "live_diarize": self.live_diarize.get(), "diarize": False,
                   "num_speakers": self.speaker_count(), "context_correct": self.live_context.get(),
                   "live_correct": self.live_correct.get(),
                   "live_organize": self.live_organize.get(),
                   'live_overlap': self.live_overlap.get(),
                   "live_noise": self.live_noise.get(),
                   'live_previous_text': self.live_previous_text.get(),
                   'segmentation': SEGMENTATION_MODES[self.live_segmentation.get()],
                   'pause_seconds': float(self.live_pause.get()),
                   'max_utterance_seconds': int(self.live_max_utterance.get()),
                   'speech_sensitivity': SPEECH_LABELS[self.live_sensitivity.get()],
                   "correction_rules": self.automatic_correction_rules(),
                   "speaker_memory_file": str(self.speaker_memory.path)}
        try:
            self.launch_worker(request)
            self.editor.configure(state="disabled")
            for button in self.export_buttons:
                button.configure(state="disabled")
        except Exception as exc:
            self.live_phase = ""
            messagebox.showerror("開始できません", str(exc), parent=self.live_window)
        else:
            if self.live_shortcut:self.live_shortcut.started()
            self.window_settings.hide("realtime")
            self.window_settings.remember("main", self.root)
            self.root.iconify()
        self.update_live_controls()

    def stop_live(self):
        if self.operation != "realtime" or not self.proc or self.live_stop_requested:
            return False
        self.live_stop_requested = True
        (self.job / "stop-live").touch()
        self.stage = "録画・録音を停止し、MP4と残りの認識結果を保存しています…" if self.live_active_mode in {"screen", "tab"} else "音声の取り込みを停止し、残りの認識結果を保存しています…"
        self.live_message.set(self.stage)
        self.cancel_button.configure(text="処理を中止", state="normal")
        self.update_live_controls()
        return True
