"""Japanese desktop UI for local Whisper, with editable timestamped segments."""
from __future__ import annotations
from platform_support import IS_MAC, open_path

import ctypes
import json
import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

# Hold the installation lock before importing modules that an update can replace.
# A power loss during replacement is recovered before settings or models are read.
_installation_session = None
if __name__ == '__main__':
    import atexit
    from app_update import installation_lock, recover_pending
    try:
        _installation_session = installation_lock(Path(__file__).resolve().parent)
        _installation_session.__enter__()
        atexit.register(_installation_session.__exit__, None, None, None)
        recover_pending(Path(__file__).resolve().parent)
        if os.name == 'nt':
            from setup_local import read_state
            if read_state().get('device') == 'cpu':
                os.environ['CUDA_VISIBLE_DEVICES'] = '-1'
    except (OSError, ValueError) as exc:
        messagebox.showerror('Whisperを起動できません', str(exc))
        raise SystemExit(1)

from engine import ROOT, RESULTS, NO_WINDOW, subtitle_text, transcript_text, transcript_file_text, youtube_url

from app_jobs import EDITOR_LOCKING_JOBS, JobControls
from video_source_ui import VideoControls
from speaker_ui import SpeakerControls
from speaker_memory_ui import SpeakerMemoryControls
from correction_ui import CorrectionControls
from context_ui import ContextControls
from realtime_ui import RealtimeControls
from history_ui import HistoryControls
from comparison_ui import ComparisonControls
from file_segmentation_ui import FileSegmentationControls
from context_ai import ensure_segment_ids
from speakers import normalize_names
from asr import COMPUTE_OPTIONS, load_compute, save_compute
from ui_theme import (FONT, ThemeController, action_icon, brand, section_title, style_text, MainViewport, TranscriptTree,
                      THEME_OPTIONS, load_theme, save_theme)

from recognition_models import FILE_MODELS as MODEL_OPTIONS, LANG_OPTIONS, model_hint


class App(JobControls, VideoControls, SpeakerMemoryControls, SpeakerControls, CorrectionControls,
          ContextControls, RealtimeControls, ComparisonControls, HistoryControls, FileSegmentationControls):
    def __init__(self, root):
        from user_data import initialize
        initialize()
        if IS_MAC: os.environ['WHISPER_GUI_PID'] = str(os.getpid())
        self.root = root
        self.init_jobs()
        self.video_path = None
        self.video_preview = None
        self.segments = []
        self.speakers = {}
        self.selected = None
        self.result_path = None
        self.result_data = None
        from window_settings import WindowSettings
        root.withdraw()
        self.window_settings = WindowSettings(root, self.window_settings_error)
        self.init_corrections()
        self.init_context()
        self.init_realtime()
        self.init_history()
        self.init_comparison()
        self.init_speaker_memory()
        self.build()
        from update_ui import StartupUpdateCheck
        self.update_checker = StartupUpdateCheck(self, ROOT)
        root.after(250, self.resume_saved_voice_pools)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(120, self.poll)

    def build(self):
        r = self.root
        r.title("Whisper — リアルタイム字幕対応版")
        if os.name == "nt" and (ROOT / "whisper.ico").is_file():
            r.iconbitmap(str(ROOT / "whisper.ico"))
        width = min(1180, r.winfo_screenwidth() - 80)
        height = min(920, r.winfo_screenheight() - 100)
        r.geometry(f"{width}x{height}")
        r.minsize(min(900, width), min(800, height))
        mode = load_theme()
        self.theme_controller = ThemeController(r, mode)
        heading = ttk.Frame(r, padding=(22, 10), style="Mast.TFrame")
        heading.pack(fill="x")
        self.main_viewport = MainViewport(r)
        self.main_viewport.pack(fill="both", expand=True)
        outer = ttk.Frame(self.main_viewport.page, padding=(18, 12), style="App.TFrame")
        outer.grid(row=0, column=0, sticky="nsew")
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(4, weight=1)
        self._build_header(heading, mode)
        source_box = self._build_input(outer)
        controls = self._build_actions(outer)
        progress_area = self._build_progress(outer)
        result_box = self._build_results(outer)
        output_box = self._build_exports(outer)
        footer = self._build_footer(outer)

        def fit_spacing(event):
            # Use the available height for transcript rows before adding margins.
            gap = max(5, min(12, (event.height - 670) // 10))
            outer.configure(padding=(18, gap))
            source_box.configure(padding=(16, gap))
            result_box.configure(padding=(16, gap))
            output_box.configure(padding=(16, min(8, gap)))
            controls.grid_configure(pady=(min(10, gap), 0))
            progress_area.grid_configure(pady=(min(8, gap), min(9, gap)))
            output_box.grid_configure(pady=(min(10, gap), 0))
            footer.grid_configure(pady=(min(8, gap), 0))

        self.main_viewport.bind("<Configure>", fit_spacing, add="+")
        r.update_idletasks()
        r.geometry(f"{width}x{height}+{max(0, (r.winfo_screenwidth() - width) // 2)}+{max(0, (r.winfo_screenheight() - height) // 3)}")
        self.window_settings.attach(r, "main")


    def _build_header(self, heading, mode):
        heading.columnconfigure(0, weight=1)
        brand(heading).grid(row=0, column=0, rowspan=2, sticky="w")
        self.appearance = tk.StringVar(value=next(k for k, v in THEME_OPTIONS.items() if v == mode))
        self.appearance_combo = ttk.Combobox(heading, textvariable=self.appearance,
                                            values=list(THEME_OPTIONS), state="readonly", width=19, style="Mast.TCombobox")
        self.appearance_combo.grid(row=0, column=4, sticky="ew", padx=(8, 0))
        self.appearance_combo.bind("<<ComboboxSelected>>", lambda event: self.change_appearance())
        ttk.Label(heading, text="外観", style="Mast.Sub.TLabel").grid(row=0, column=3, padx=(14, 0))
        from transcript_library_ui import open_library
        self.open_button = ttk.Button(heading, text="保存した記録", style="Mast.TButton", command=lambda: open_library(self))
        self.open_button.grid(row=1, column=4, sticky="ew", padx=(8, 0), pady=(4, 0))
        self.research_button = ttk.Button(heading, text="過去の発言・記事を調べる…", style="Mast.TButton",
                                          command=lambda: open_library(self, research=True))
        self.research_button.grid(row=1, column=1, columnspan=3, sticky="e", pady=(4, 0))
        value = load_compute()
        self.compute = tk.StringVar(value=next(k for k, v in COMPUTE_OPTIONS.items() if v == value))
        self.compute_combo = ttk.Combobox(heading, textvariable=self.compute,
                                          values=list(COMPUTE_OPTIONS), state="readonly", width=10, style="Mast.TCombobox")
        self.compute_combo.grid(row=0, column=2)
        self.compute_combo.bind("<<ComboboxSelected>>", lambda event: self.save_compute_choice())
        ttk.Label(heading, text="処理方式", style="Mast.Sub.TLabel").grid(row=0, column=1, padx=(14, 8))

    def _build_input(self, outer):
        source_box = ttk.Frame(outer, style="Card.TFrame", padding=(16, 12))
        source_box.grid(row=1, column=0, sticky="ew")
        source_heading = section_title(source_box, "01", "動画・音声を選ぶ")
        source_heading.pack(fill="x", pady=(0, 9))
        self.mode = tk.StringVar(value="youtube")
        radios = ttk.Frame(source_heading)
        radios.pack(side="right")
        ttk.Radiobutton(radios, text="YouTubeのURL", variable=self.mode, value="youtube", style="Source.TRadiobutton",
                        command=self.change_mode).pack(side="left", padx=(0, 4))
        ttk.Radiobutton(radios, text="PCの音声・動画", variable=self.mode, value="file", style="Source.TRadiobutton",
                        command=self.change_mode).pack(side="left")
        row = ttk.Frame(source_box)
        row.pack(fill="x")
        self.source = tk.StringVar()
        self.entry = ttk.Entry(row, textvariable=self.source, font=(FONT, 11))
        self.entry.pack(side="left", fill="x", expand=True)
        self.browse_button = ttk.Button(row, text="ファイルを選ぶ", command=self.browse, state="disabled")
        self.browse_button.pack(side="left", padx=(8, 0))
        settings = ttk.Frame(source_box)
        settings.pack(fill="x", pady=(9, 8))
        for column, label in enumerate(("言語", "認識モデル", "話者数", "話題・専門用語（任意）")):
            ttk.Label(settings, text=label, style="Sub.TLabel").grid(row=0, column=column, sticky="w", pady=(0, 3))
        settings.columnconfigure(3, weight=1)
        self.language = tk.StringVar(value="日本語")
        ttk.Combobox(settings, textvariable=self.language, values=list(LANG_OPTIONS), state="readonly",
                     width=10).grid(row=1, column=0, sticky="ew", padx=(0, 14))
        self.model = tk.StringVar(value="軽量・base")
        self.model_combo = ttk.Combobox(settings, textvariable=self.model, values=list(MODEL_OPTIONS), state="readonly", width=24)
        self.model_combo.grid(row=1, column=1, sticky="ew", padx=(0, 14))
        self.build_speaker_options(settings)
        self.prompt = tk.Text(settings, height=1, width=15, wrap="word", font=(FONT, 10))
        style_text(self.prompt)
        self.prompt.grid(row=1, column=3, sticky="ew")
        self.model_message = tk.StringVar(value=model_hint(MODEL_OPTIONS[self.model.get()]))
        self.model_combo.bind("<<ComboboxSelected>>",lambda event:self.model_message.set(model_hint(MODEL_OPTIONS[self.model.get()])))
        ttk.Label(source_box,textvariable=self.model_message,style="Sub.TLabel",wraplength=800).pack(anchor="w")
        self.build_file_segmentation(source_box)
        return source_box

    def _build_actions(self, outer):
        controls = ttk.Frame(outer, style="App.TFrame")
        controls.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        transcription_controls = ttk.Frame(controls, style="App.TFrame")
        transcription_controls.pack(side="left", anchor="s")
        self.start_button = ttk.Button(transcription_controls, text="話者判別・文字起こしを開始", style="Action.Accent.TButton", command=self.start)
        self.start_button.pack(side="left", fill="y")
        self.cancel_button = ttk.Button(transcription_controls, text="停止", style="Action.TButton", command=self.cancel, state="disabled")
        self.cancel_button.pack(side="left", fill="y", padx=(8, 0))
        self.compare_button = ttk.Button(transcription_controls,text="2モデルで比較…",style="Action.TButton",command=self.open_comparison)
        self.compare_button.pack(side="left",fill="y",padx=(8,0))
        self.build_live_button(transcription_controls)
        self.live_button.configure(style="Action.Soft.TButton")
        self.live_button.pack_configure(side="left", fill="y", padx=(8, 0))
        for button, symbol in ((self.start_button, 'play'), (self.cancel_button, 'stop'),
                               (self.compare_button, 'compare'), (self.live_button, 'wave')):
            action_icon(button, symbol)
        return controls

    def _build_progress(self, outer):
        progress_area = ttk.Frame(outer, style="App.TFrame")
        progress_area.grid(row=3, column=0, sticky="ew", pady=(8, 9))
        self.status = tk.StringVar(value=self.stage)
        status_label = ttk.Label(progress_area, textvariable=self.status, style="App.Sub.TLabel", wraplength=1080)
        status_label.pack(fill="x")
        status_label.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(300, e.width-8)))
        progress_track = ttk.Frame(progress_area, height=4, style="App.TFrame")
        progress_track.pack(fill="x", pady=(5, 0))
        progress_track.pack_propagate(False)
        self.progress = ttk.Progressbar(progress_track, mode="determinate")
        self.progress.pack(fill="both", expand=True)
        return progress_area

    def _build_results(self, outer):
        result_box = ttk.Frame(outer, style="Card.TFrame", padding=(16, 12))
        result_box.grid(row=4, column=0, sticky="nsew")
        result_heading = section_title(result_box, "02", "確認・修正する")
        result_heading.pack(fill="x", pady=(0, 8))
        self.reanalyze_button = ttk.Button(result_heading, text="話者を再判別", command=self.analyze_saved, state="disabled")
        self.reanalyze_button.pack(side="right")
        ttk.Button(result_heading, text="履歴・検索", command=self.open_history).pack(side="right", padx=(0, 6))
        from overlap_ui import open_review
        ttk.Button(result_heading, text='声の重なり', command=lambda: open_review(self)).pack(side='right', padx=(0, 6))
        table_frame = ttk.Frame(result_box)
        table_frame.pack(fill="both", expand=True)
        self.table = TranscriptTree(table_frame, columns=("start", "end", "speaker", "text"),
                                    displaycolumns=("speaker", "start", "end", "text"), show="headings", selectmode="browse", height=3)
        for key, title, col_width in (("start", "開始", 80), ("end", "終了", 80), ("speaker", "話者（？は要確認）", 160), ("text", "文字起こし結果", 540)):
            self.table.heading(key, text=title, anchor="w")
            self.table.column(key, width=col_width, minwidth=70, stretch=key == "text")
        scroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.table.show_empty("文字起こしの結果がここに表示されます", "動画を選んで開始するか、以前の結果を開いてください。")
        self.table.bind("<<TreeviewSelect>>", self.select)
        editor_hint = self.build_speaker_editor(result_box, table_frame)
        self.editor = tk.Text(result_box, height=2, wrap="word", font=(FONT, 11), undo=True)
        style_text(self.editor)
        self.editor.pack(side="bottom", fill="x", before=editor_hint, pady=(7, 0))
        self.editor.configure(state="disabled")
        self.manual_memory_status = tk.StringVar(value="手動で直した誤変換は、行の切替・保存時に覚えます。")
        self.editor.bind("<FocusIn>", lambda e: self.memory_status.set(self.manual_memory_status.get()), add="+")
        self.build_correction_controls(result_box, table_frame, toolbar=result_heading)
        self.build_context_controls(result_heading, inline=True)
        return result_box

    def _build_exports(self, outer):
        output_box = ttk.Frame(outer, style="Card.TFrame", padding=(16, 8))
        output_box.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        output_heading = section_title(output_box, "03", "書き出し")
        output_heading.pack(fill="x", pady=(0, 6))
        self.caption_position_combo = ttk.Combobox(output_heading, textvariable=self.caption_position, width=6, state="readonly")
        self.caption_position_combo.pack(side="right", padx=(6, 14))
        ttk.Label(output_heading, text="位置").pack(side="right")
        self.caption_direction_combo = ttk.Combobox(output_heading, textvariable=self.caption_direction,
                                                   values=["横書き", "縦書き"], width=7, state="readonly")
        self.caption_direction_combo.pack(side="right", padx=(6, 14))
        ttk.Label(output_heading, text="字幕の向き").pack(side="right")
        self.sync_caption_position_controls()
        actions = ttk.Frame(output_box)
        actions.pack(fill="x")
        self.export_buttons = []
        for label, command in (("全文をコピー", self.copy), ("TXTで保存", lambda: self.export("txt")), ("字幕SRTで保存", lambda: self.export("srt"))):
            button = ttk.Button(actions, text=label, command=command, state="disabled")
            button.pack(side="left", padx=(0, 8))
            self.export_buttons.append(button)
        self.video_button = ttk.Button(actions, text="字幕付きMP4を保存", style="Accent.TButton", command=self.export_video, state="disabled")
        self.video_button.pack(side="left", padx=(8, 0))
        self.play_button = ttk.Button(actions, text="出力したMP4を再生", command=self.play_video, state="disabled")
        self.play_button.pack(side="right")
        return output_box

    def _build_footer(self, outer):
        footer = ttk.Frame(outer, style="App.TFrame")
        footer.grid(row=6, column=0, sticky="ew", pady=(8, 0))
        from data_backup_ui import open_backup
        ttk.Button(footer, text="保存フォルダー", command=self.open_folder).pack(side="left")
        self.backup_button = ttk.Button(footer, text="バックアップ・復元", command=lambda: open_backup(self))
        self.backup_button.pack(side="left", padx=6)
        ttk.Button(footer, text="使い方", command=self.help).pack(side="left")
        from update_ui import open_update
        self.update_button = ttk.Button(footer, text="アプリを更新…", command=lambda: open_update(self))
        self.update_button.pack(side="right")
        self.update_notice = tk.StringVar()
        ttk.Label(footer, textvariable=self.update_notice, style="App.Sub.TLabel").pack(side="right", padx=(0, 12))
        return footer

    def window_settings_error(self, message):
        self.stage = message
        if hasattr(self, "status"):self.status.set(message)

    def change_appearance(self):
        mode = THEME_OPTIONS[self.appearance.get()]
        self.theme_controller.set_mode(mode)
        try:
            save_theme(mode)
        except OSError as exc:
            messagebox.showerror("外観を保存できません",
                                 f"外観は切り替わりましたが、次回の起動用に保存できませんでした。\n{exc}",
                                 parent=self.root)

    def save_compute_choice(self):
        try:
            save_compute(COMPUTE_OPTIONS[self.compute.get()])
        except OSError as exc:
            messagebox.showerror("設定を保存できません", str(exc))

    def change_mode(self):
        self.source.set("")
        self.browse_button.configure(state="normal" if self.mode.get() == "file" else "disabled")

    def browse(self):
        name = filedialog.askopenfilename(title="音声・動画ファイルを選ぶ", filetypes=[
            ("音声・動画", "*.mp3 *.wav *.m4a *.mp4 *.mov *.mkv *.webm *.ogg *.flac *.aac *.wma"),
            ("すべてのファイル", "*.*")])
        if name:
            self.source.set(name)

    def commit(self):
        if self.selected is None or not self.segments:
            return
        row = self.segments[int(self.selected)]
        text = self.editor.get("1.0", "end-1c").strip()
        old = row["text"]
        changed = old != text
        if changed:
            row.update(text=text, words=[], text_manual=True)
        if not self.proc and (changed or row.get("manual_memory_pending")):
            from manual_corrections import learn_edit
            try:
                count = learn_edit(row, old, text, history=self.context_history() if changed else ())
                self.manual_memory_status.set(
                    f"手動修正を{count}か所覚えました。同じ文脈で次回から反映します。" if count else
                    "文章を修正しました。数字・追加・削除・大きな言い換えは自動で覚えません。")
            except (OSError, ValueError) as exc:
                self.manual_memory_status.set(f"文章は修正済みですが、記憶は未保存です。保存時に再試行します：{exc}")
            self.memory_status.set(self.manual_memory_status.get())
        self.table.item(self.selected, values=self.row_values(row))
        if changed:
            self.refresh_history()

    def select(self, event=None):
        selected = self.table.selection()
        if not selected or selected[0] == self.selected:
            return
        self.commit()
        self.selected = selected[0]
        self.editor.configure(state="normal")
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", self.segments[int(self.selected)]["text"])
        self.editor.edit_reset()
        self.refresh_speaker_choices()
        if self.proc and self.operation in EDITOR_LOCKING_JOBS:
            self.editor.configure(state="disabled")

    def display_result(self, path):
        from transcript_library import read_transcript
        data = read_transcript(path)
        clean = []
        for s in data["segments"]:
            clean.append({**s, "start": max(0, float(s["start"])), "end": float(s["end"]), "text": str(s["text"])})
        if self.history_window:self.history_window.stop_audio()
        self.persist_edits()
        self.selected = None
        self.validate_saved_learning(clean, Path(path).parent)
        self.segments = data["segments"] = clean
        ensure_segment_ids(self.segments)
        self.replacement_undo = []
        self.speakers = normalize_names(clean, data.get("speakers"))
        self.result_data = data
        self.result_path = Path(path)
        from screen_capture import recorded_video
        self.video_path = recorded_video(data, self.result_path.parent)
        self.play_button.configure(state="disabled", text="録画したMP4を再生" if self.video_path else "出力したMP4を再生")
        self.table.delete(*self.table.get_children())
        self.editor.configure(state="normal")
        self.editor.delete("1.0", "end")
        self.editor.configure(state="disabled")
        for i, segment in enumerate(clean):
            self.table.insert("", "end", iid=str(i), values=self.row_values(segment))
        for button in self.export_buttons:
            button.configure(state="normal" if clean else "disabled")
        if clean:
            self.table.selection_set("0")
            self.select()
        self.root.title(f"Whisper（話者対応） — {data.get('title', '文字起こし結果')}")
        self.update_video_controls()
        self.refresh_history()
        if self.context_window and self.context_window.winfo_exists():
            self.context_window.refresh()

    def update_video_controls(self):
        self.video_button.configure(state="normal" if self.segments and not self.proc else "disabled")
        self.play_button.configure(state="normal" if self.video_path and self.video_path.is_file() else "disabled")
        self.update_speaker_controls()
        self.update_correction_controls()
        self.update_context_controls()
        self.update_live_controls()
        self.update_comparison_controls()
        self.update_file_segmentation_controls()

    def start(self):
        if self.proc:
            return
        self.commit()
        source = self.source.get().strip().strip('"')
        try:
            if self.mode.get() == "youtube":
                source = youtube_url(source)
            elif not Path(source).is_file():
                raise ValueError("音声・動画ファイルを選んでください。")
            prompt = self.prompt.get("1.0", "end-1c").strip()
            if len(prompt) > 1000:
                raise ValueError("話題・専門用語は1000文字以内で入力してください。")
            req = {"source": source, "mode": self.mode.get(), "model": MODEL_OPTIONS[self.model.get()],
                   "language": LANG_OPTIONS[self.language.get()], "prompt": prompt,
                   "file_segmentation": self.file_segmentation_settings(),
                   "diarize": True, "num_speakers": self.speaker_count(),
                   "correction_rules": self.automatic_correction_rules(),
                   "context_correct": self.context_auto_apply.get()}
            self.launch_worker(req)
        except Exception as exc:
            messagebox.showerror("開始できません", str(exc))

    def export(self, extension):
        self.commit()
        if not self.segments:
            return
        folder = self.result_path.parent if self.result_path else RESULTS
        name = filedialog.asksaveasfilename(title="修正した結果を保存", initialdir=str(folder),
            initialfile=f"edited.{extension}", defaultextension=f".{extension}",
            filetypes=[("テキスト" if extension == "txt" else "字幕SRT", f"*.{extension}")])
        if not name:
            return
        try:
            text = transcript_file_text(self.segments, self.speakers) if extension == "txt" else subtitle_text(self.segments, self.speakers)
            Path(name).write_text(text, encoding="utf-8-sig")
            # Persist edits alongside the original, keeping the original untouched.
            self.persist_edits()
            self.stage = "保存しました: " + Path(name).name
        except Exception as exc:
            messagebox.showerror("保存できません", str(exc))

    def persist_edits(self):
        self.commit()
        self.persist_live_speaker_edits()
        if self.result_path and self.result_data is not None:
            self.result_data["segments"] = self.segments
            self.result_data["speakers"] = self.speakers
            edited = self.result_path.parent / "edited.json"
            from context_ai import write_json
            write_json(edited, self.result_data)
        self.refresh_history()

    def copy(self):
        self.commit()
        self.root.clipboard_clear()
        self.root.clipboard_append(transcript_text(self.segments, self.speakers))
        self.stage = "全文をクリップボードにコピーしました。"

    def open_folder(self):
        folder = self.result_path.parent if self.result_path else RESULTS
        folder.mkdir(parents=True, exist_ok=True)
        open_path(folder)

    def load_saved(self, parent=None):
        self.commit()
        name = filedialog.askopenfilename(parent=parent or self.root, title="保存済みの結果・比較結果（comparison.json）を開く",
                                         initialdir=str(RESULTS), filetypes=[("文字起こし結果", "*.json")])
        if name:
            try:
                data = json.loads(Path(name).read_text("utf-8"))
                if isinstance(data,dict) and data.get("kind") == "model_comparison":
                    self.open_saved_comparison(name)
                    self.stage = "保存済みの比較結果を開きました。"
                else:
                    self.display_result(name)
                    self.stage = "保存済みの結果を開きました。"
                return True
            except Exception as exc:
                messagebox.showerror("開けません", str(exc), parent=parent or self.root)
        return False

    def help(self):
        try:
            instructions = (ROOT / 'docs' / 'quickstart.txt').read_text(encoding='utf-8').rstrip()
        except OSError as exc:
            messagebox.showerror('使い方を開けません', str(exc), parent=self.root)
            return
        messagebox.showinfo('使い方', instructions)

    def close(self):
        updater = getattr(self, 'update_dialog', None)
        if updater:
            if updater.busy:
                messagebox.showinfo('アプリの更新', '更新の準備が終わるまでお待ちください。', parent=updater)
                return
            updater.close()
        if getattr(self, 'data_transfer_active', False):
            dialog = getattr(self, 'backup_dialog', None)
            if dialog and dialog.busy:
                messagebox.showinfo('バックアップ・復元', '処理が終わるまでお待ちください。', parent=dialog)
                return
            if dialog: dialog.close()
        self.window_settings.flush_all()
        self.commit()
        if self.proc:
            if not messagebox.askyesno("終了", "実行中の処理を停止して閉じますか？"):
                return
            self.cancel()
        # Keep current edits even if the window is closed without exporting.
        if self.result_path and self.segments:
            try:
                self.persist_edits()
            except OSError as exc:
                if not messagebox.askyesno("修正内容を保存できません", f"{exc}\n\n保存せず終了しますか？"):
                    return
        if self.live_shortcut:self.live_shortcut.close()
        if self.proc:
            self.root.after(250, self.wait_close)
        else:
            self._close_windows()

    def wait_close(self):
        if self.proc and self.proc.poll() is None:
            self.root.after(250, self.wait_close)
            return
        self.window_settings.flush_all()
        self._close_windows()

    def _close_windows(self):
        if self.overlay:
            self.overlay.close()
        review = getattr(self, "voice_review", None)
        if review:
            review.close()
        self.root.destroy()


def main():
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("WhisperDesktop.Local")
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    root.withdraw()
    from data_storage import application_session
    from user_data import data_root
    app = None
    try:
        with application_session(data_root()):
            app = App(root)
            from live_shortcut import LiveShortcut
            app.live_shortcut = LiveShortcut(app)
            if "--smoke-test" in sys.argv:
                root.after(800, root.destroy)
            elif __name__ == '__main__':
                from layout_upgrade import take_update_request
                if take_update_request(ROOT):
                    from update_ui import open_update
                    root.after_idle(lambda: open_update(app, continue_update=True))
            root.mainloop()
    except (OSError, ValueError) as exc:
        messagebox.showerror("保存データを読み込めません", f"{exc}\n\n元のデータはそのまま残しています。保存先を確認して起動し直してください。", parent=root)
        root.destroy()
        raise SystemExit(1)
    if _installation_session:
        _installation_session.__exit__(None, None, None)
        atexit.unregister(_installation_session.__exit__)
    if app and getattr(app, '_pending_app_update', None):
        from app_update import launch_helper
        try:
            launch_helper(ROOT, app._pending_app_update)
        except (OSError, ValueError) as exc:
            messagebox.showerror('更新を開始できません', f'プログラムと保存データは変更していません。\n{exc}\nstart.cmdで起動して更新を再試行してください。')
    elif app and getattr(app, '_restart_after_restore', False):
        python = Path(sys.executable).with_name('pythonw.exe')
        try:
            subprocess.Popen([str(python if python.is_file() else Path(sys.executable)), '-X', 'utf8', str(ROOT / 'app.py')],
                             cwd=ROOT, env=os.environ.copy(), creationflags=NO_WINDOW)
        except OSError:
            messagebox.showerror('復元しました', 'データは復元済みです。start.command（Windowsはstart.cmd）から起動してください。')


if __name__ == "__main__":
    main()
