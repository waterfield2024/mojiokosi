"""Edit a selected utterance without interrupting playback or changing the original."""
import tkinter as tk
from tkinter import simpledialog, ttk

from whisper_local.core.engine import timestamp
from whisper_local.speakers.speakers import speaker_name, UNKNOWN
from whisper_local.subtitles.caption_draft import caption_slot, draft_copy, insert_caption, remove_caption
from whisper_local.subtitles.caption_timing import timed_segments, validate_change, CaptionProblem
from whisper_local.ui.ui_theme import FONT, style_text
from whisper_local.video.preview_speakers import TARGET, NEW_SPEAKER, edit_speaker, speaker_choices
from whisper_local.video.video_layout import CaptionLayout


class CaptionTimingEditor(ttk.Frame):
    def __init__(self, parent, dialog):
        super().__init__(parent, padding=(12, 0, 0, 0))
        self.dialog = dialog
        self.index = None
        self.history = []
        self.future = []
        self.loaded = None
        self.start = tk.StringVar()
        self.end = tk.StringVar()
        self.name = tk.StringVar()
        self.speaker = ("video", "")
        self.choices = []
        self.profiles = {}
        self.feedback = tk.StringVar(value="字幕を準備しています…")
        self.indices = []
        self.snapshot = None
        self.list_values = {}
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        header = ttk.Frame(self)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        ttk.Label(header, text="話者・文字起こし", style="Step.TLabel").pack(side="left")
        self.current_button = ttk.Button(header, text="表示中を選ぶ", command=self.select_current, state="disabled")
        self.current_button.pack(side="right")

        listing = ttk.Frame(self)
        listing.grid(row=1, column=0, sticky="nsew")
        self.listing = ttk.Treeview(listing, columns=("time", "line"), show="", selectmode="browse", height=1)
        self.listing.column("time", width=69, minwidth=60, stretch=False, anchor="center")
        self.listing.column("line", width=236, minwidth=100)
        scroll = ttk.Scrollbar(listing, orient="vertical", command=self.listing.yview)
        scroll.pack(side="right", fill="y")
        self.listing.configure(yscrollcommand=scroll.set)
        self.listing.pack(side="left", expand=True, fill="both")
        self.listing.bind("<<TreeviewSelect>>", self.choose)
        self.listing.bind("<ButtonPress-1>", self.replay_selected)
        self.listing.bind("<Return>", self.edit_text)
        self.listing.bind("<Double-Button-1>", self.edit_text)

        identity = ttk.Frame(self)
        identity.grid(row=2, column=0, sticky="ew", pady=(8, 4))
        identity.columnconfigure((0, 1), weight=1, uniform="speaker")
        ttk.Label(identity, text="この字幕の話者").grid(row=0, column=0, sticky="w")
        self.scope = ttk.Label(identity, text="話者名")
        self.scope.grid(row=0, column=1, sticky="w", padx=(4, 0))
        self.registered = ttk.Combobox(identity, state="disabled", width=12, postcommand=self.refresh_profiles)
        self.registered.grid(row=1, column=0, sticky="ew", padx=(0, 4))
        self.registered.bind("<<ComboboxSelected>>", self.choose_speaker)
        self.name_entry = ttk.Entry(identity, textvariable=self.name, width=12, state="disabled")
        self.name_entry.grid(row=1, column=1, sticky="ew", padx=(4, 0))
        self.name_entry.bind("<Return>", self.apply_shortcut)
        self.text_label = ttk.Label(self, text="文字起こし")
        self.text_label.grid(row=3, column=0, sticky="w", pady=(2, 2))
        content = ttk.Frame(self)
        content.grid(row=4, column=0, sticky="nsew")
        self.text = tk.Text(content, height=3, width=15, wrap="char", font=(FONT, 11),
                            undo=True, state="disabled", padx=6, pady=4)
        style_text(self.text)
        scroll = ttk.Scrollbar(content, orient="vertical", command=self.text.yview)
        scroll.pack(side="right", fill="y")
        self.text.configure(yscrollcommand=scroll.set)
        self.text.pack(side="left", fill="both", expand=True)
        self.text.bind("<Control-Return>", self.apply_shortcut)
        if self.tk.call("tk", "windowingsystem") == "aqua":
            self.text.bind("<Command-Return>", self.apply_shortcut)
        footer = ttk.Frame(self)
        footer.grid(row=5, column=0, sticky="ew", pady=(5, 0))
        self.apply_button = ttk.Button(footer, text="反映", width=6, style="Soft.TButton",
                                       command=self.apply_pending, state="disabled")
        self.apply_button.pack(side="right", padx=(5, 0))
        feedback = ttk.Label(footer, textvariable=self.feedback, style="Sub.TLabel", wraplength=218, width=1)
        feedback.pack(side="left", fill="x", expand=True)
        feedback.bind("<Configure>", lambda event: feedback.configure(wraplength=max(100, event.width)))

        self.text.bind("<<Modified>>", self.text_modified)
        self.bind("<Configure>", self.fit_editor)
        for value in (self.start, self.end, self.name):
            value.trace_add("write", self.modified)

    def fit_editor(self, event):
        # Leave room for multiple list rows when the timeline has more than one lane.
        available = event.height - 5 * self.name_entry.winfo_reqheight()
        lines = 1 if available < 110 else 2 if available < 185 else 3 if available < 320 else 4
        if available < 150:
            self.text_label.grid_remove()
        elif not self.text_label.winfo_manager():
            self.text_label.grid()
        if self.text.cget("height") != lines:
            self.text.configure(height=lines)

    def time_controls(self, parent):
        controls = ttk.Frame(parent)
        self.entries = []
        for label, variable, edge in (("開始（秒）", self.start, "start"), ("終了（秒）", self.end, "end")):
            ttk.Label(controls, text=label).pack(side="left")
            entry = ttk.Spinbox(controls, textvariable=variable, from_=0, to=9999999, increment=.1,
                                width=8, format="%.2f", command=self.apply_pending, state="disabled")
            entry.pack(side="left", padx=(4, 4))
            self.entries.append(entry)
            entry.bind("<Return>", self.apply_shortcut)
            ttk.Button(controls, text="今を開始に" if edge == "start" else "今を終了に", width=0,
                       command=lambda which=edge: self.capture(which)).pack(side="left", padx=(0, 6))
        ttk.Button(controls, text="時刻を反映", width=0, command=self.apply_pending).pack(side="left")
        return controls

    def form(self):
        return self.start.get(), self.end.get(), self.text.get("1.0", "end-1c"), self.name.get(), self.speaker

    def text_modified(self, event):
        if self.text.edit_modified():
            self.text.edit_modified(False)
            self.modified()

    def dirty(self):
        return self.loaded is not None and self.form() != self.loaded

    def modified(self, *_):
        if self.loaded is None:
            return
        self.apply_button.configure(state="normal" if self.dirty() else "disabled")
        self.dialog.timeline.update_actions()

    def refresh_profiles(self):
        try:
            self.profiles = self.dialog.app.speaker_memory.load()
        except (OSError, ValueError) as exc:
            self.profiles = {}
            self.feedback.set(f"登録済みの話者を読み込めません：{exc}")
        choices = speaker_choices(self.dialog.result, self.profiles, self.dialog.original_speakers)
        if self.speaker not in choices:
            choices[self.speaker] = "選択中の話者（要確認）"
        self.choices = list(choices)
        self.registered.configure(values=list(choices.values()), state="readonly")
        self.registered.current(self.choices.index(self.speaker))

    def show_name(self, name):
        kind, speaker = self.speaker
        self.name.set(name)
        self.name_entry.configure(state="readonly" if kind == "registered" else "normal")
        if kind == "registered":
            self.scope.configure(text="登録名")
        elif kind == "new" or speaker in ("", UNKNOWN):
            self.scope.configure(text="新しい話者名")
        else:
            self.scope.configure(text="話者名（共通）")

    def choose_speaker(self, event=None):
        position = self.registered.current()
        if self.index is None or position < 0:
            return
        choice = self.choices[position]
        if choice == self.speaker and choice[0] != "registered":
            return
        self.speaker = choice
        kind, speaker = choice
        if kind == "registered":
            self.show_name(self.profiles[speaker]["name"])
        else:
            self.show_name(speaker_name(speaker, self.dialog.result.get("speakers")))
        if choice == NEW_SPEAKER:
            self.name_entry.focus_set()
            self.feedback.set("この字幕の新しい話者名を入力してください。")
        else:
            self.feedback.set("話者の選択はこの字幕だけに反映します。")
        self.modified()

    def edit_text(self, event=None):
        if self.index is not None:
            self.text.focus_set()
            self.text.mark_set("insert", "1.0")
            self.text.see("insert")
        return "break"

    def apply_shortcut(self, event=None):
        self.apply_pending()
        return "break"

    def interval(self, index):
        for row in timed_segments(self.dialog.result["segments"],getattr(self.dialog,"duration",None)):
            if row["_caption_index"] == index:return row["start"],row["end"]
        row = self.dialog.result["segments"][index]
        value = row.get("caption_timing",row)
        return value["start"],value["end"]

    def refresh_list(self):
        result = self.dialog.result
        if self.snapshot is result:
            return
        indices = [i for i, row in enumerate(result["segments"]) if str(row["text"]).strip() or row.get("text_manual")]
        if indices != self.indices:
            self.listing.delete(*self.listing.get_children())
            self.list_values.clear()
            self.indices = indices
        timings = {row["_caption_index"]: row["start"]
                   for row in timed_segments(result["segments"], self.dialog.duration)}
        names = result.get("speakers")
        for index in self.indices:
            row = result["segments"][index]
            start = timings.get(index, row.get("caption_timing", row)["start"])
            label = timestamp(start)[:8]
            if label.startswith("00:"):
                label = label[3:]
            name = speaker_name(row.get("speaker"), names)
            text = " ".join(row["text"].split())[:120] or "（字幕なし）"
            values = (label, f"{name}：{text}" if name else text)
            if index not in self.list_values:
                self.listing.insert("", "end", iid=str(index), values=values)
            elif self.list_values[index] != values:
                self.listing.item(str(index), values=values)
            self.list_values[index] = values
        self.snapshot = result

    def highlight(self):
        item = str(self.index)
        if self.listing.selection() != (item,):
            self.listing.selection_set(item)
        self.listing.focus(item)
        self.listing.see(item)

    def load(self, index):
        self.loaded = None
        self.refresh_list()
        if not self.indices:
            self.index = None
            self.start.set("")
            self.end.set("")
            self.name.set("")
            self.registered.set("")
            self.scope.configure(text="話者名")
            self.text_label.configure(text="文字起こし")
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            for widget in (self.registered, self.name_entry, self.text, self.current_button,
                           self.apply_button, *self.entries):
                widget.configure(state="disabled")
            self.feedback.set("再生位置を選び「字幕を追加」を押してください。")
            self.dialog.timeline.refresh()
            return
        if index not in self.indices:
            index = next((i for i in self.indices if i >= (index or 0)), self.indices[-1])
        self.index = index
        self.highlight()
        start, end = self.interval(index)
        self.start.set(f"{start:.2f}")
        self.end.set(f"{end:.2f}")
        for entry in self.entries:
            entry.configure(state="normal")
        row = self.dialog.result["segments"][index]
        speaker = row.get("speaker") or ""
        self.speaker = ("registered", row[TARGET]) if row.get(TARGET) else ("video", speaker)
        self.show_name(speaker_name(speaker, self.dialog.result.get("speakers")))
        self.feedback.set("話者名の変更は同じ話者の全字幕に反映します。" if speaker and not row.get(TARGET) and speaker != UNKNOWN
                          else "話者を選んで、この字幕だけを変更できます。")
        self.refresh_profiles()
        self.text_label.configure(text=f"字幕 {index+1} の文章")
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", row["text"])
        self.text.edit_reset()
        self.text.edit_modified(False)
        self.text.see("1.0")
        self.current_button.configure(state="normal")
        self.loaded = self.form()
        self.dialog.timeline.refresh()
        self.modified()

    def choose(self, event=None):
        selected = self.listing.selection()
        if not selected or self.dialog.source is None:
            return
        target = int(selected[0])
        if target == self.index:
            return
        if not self.apply_pending():
            self.highlight()
            return
        self.load(target)
        self.seek_selected()

    def replay_selected(self, event):
        # Playback may have moved on while the user edited the selected line.
        if self.index is not None and self.listing.identify_row(event.y) == str(self.index):
            self.seek_selected()

    def seek_selected(self):
        start, end = self.interval(self.index)
        # Seek just inside this caption, not into the previous speaker's line.
        self.dialog.seek_to(start + max(0., min(.05, (end - start) / 2)))

    def select_current(self, target=None):
        dialog = self.dialog
        if target is None:
            cue = dialog.layout.index_at(dialog.shown_time) if dialog.layout else None
            if cue is None:
                self.feedback.set("ここには字幕がありません。一覧から選んでください。")
                return False
            target = dialog.layout.cues[cue]["segment_index"]
        if not self.apply_pending():
            return False
        self.load(target)
        self.feedback.set("再生中も編集する字幕は固定されます。")
        return True

    def ensure_selection(self):
        if self.index is not None or self.dialog.source is None or self.snapshot is self.dialog.result:return
        if self.dialog.layout and self.dialog.layout.cues:
            cue = self.dialog.layout.index_at(self.dialog.shown_time)
            index = self.dialog.layout.cues[cue if cue is not None else 0]["segment_index"]
        else:index = self.dialog.problem_index
        self.load(index)

    def capture(self, edge):
        dialog = self.dialog
        if dialog.frame is None or dialog.busy or dialog.seek_id:
            self.feedback.set("映像の準備が終わってから時刻を設定してください。")
            return
        self.ensure_selection()
        if self.index is None:
            self.feedback.set("「字幕を追加」で字幕を作成してください。")
            return
        (self.start if edge=="start" else self.end).set(f"{dialog.shown_time:.2f}")
        self.apply_pending()

    def apply_pending(self):
        if not self.dirty():
            return True
        dialog = self.dialog
        if dialog.source is None:
            self.feedback.set("元動画の準備が終わってから反映してください。")
            return False
        try:
            candidate = draft_copy(dialog.result, self.index)
            row = candidate["segments"][self.index]
            if self.loaded[3:] != (self.name.get(), self.speaker):
                profiles = dialog.app.speaker_memory.load() if self.speaker[0] == "registered" else {}
                edit_speaker(candidate, self.index, self.speaker, self.name.get(), profiles)
            if self.loaded[:2] != (self.start.get(), self.end.get()):
                row["caption_timing"] = validate_change(candidate["segments"], self.index, self.start.get(),
                                                        self.end.get(), dialog.duration)
            text = self.text.get("1.0", "end-1c").strip()
            if text and not row["text"].strip():
                validate_change(candidate["segments"], self.index, self.start.get(), self.end.get(), dialog.duration)
            if row["text"] != text:
                row.update(text=text, words=[], text_manual=True)
        except (OSError, ValueError) as exc:
            self.feedback.set(str(exc))
            return False
        return self.change(candidate, self.index, f"字幕 {self.index+1} をプレビューに反映しました。")

    def add(self):
        dialog = self.dialog
        if dialog.timeline.drag or dialog.frame is None or dialog.busy or dialog.seek_id:
            return
        if dialog.panel != "edit":
            dialog.show_panel("edit")
        if not self.apply_pending():
            return
        try:
            duration = dialog.timeline.duration
            start, end = caption_slot(dialog.result, dialog.shown_time, duration)
            text = simpledialog.askstring("字幕を追加", f"{start:.2f}秒 〜 {end:.2f}秒に表示する文章\n"
                                          "追加後に時刻や話者も変更できます。", parent=dialog)
            if text is None:
                return
            candidate, index = insert_caption(dialog.result, start, end, text, duration)
        except ValueError as exc:
            self.feedback.set(str(exc))
            return
        if self.change(candidate, index, "字幕を追加しました。話者や時刻も変更できます。"):
            if not dialog.want_playing:
                self.seek_selected()
            self.edit_text()

    def delete(self, event=None):
        dialog = self.dialog
        if self.index is None or dialog.timeline.drag or dialog.media_failed or not self.apply_pending():
            return "break"
        candidate = remove_caption(dialog.result, self.index, dialog.duration)
        note = "字幕を削除しました。「元に戻す」で復元できます。"
        self.change(candidate, self.index, note)
        return "break"

    def change(self, candidate, index, note):
        previous = (self.dialog.result, self.index, None)
        if not self.display(candidate, index, note):
            return False
        if previous[0] != candidate:
            self.history.append(previous)
            del self.history[:-50]
            self.future.clear()
        self.dialog.timeline.update_actions()
        return True

    def display(self, result, index, note):
        dialog = self.dialog
        problem = None
        try:
            layout = CaptionLayout(result, dialog.width, dialog.height, dialog.duration, dialog.settings)
        except CaptionProblem as exc:
            layout, problem = None, exc
        except ValueError as exc:
            self.feedback.set(str(exc))
            return False
        dialog.result = result
        dialog.layout = layout
        dialog.set_caption_problem(problem)
        self.load(index)
        self.feedback.set(note)
        if dialog.frame is not None and not dialog.busy and dialog.seek_id is None:
            dialog.enable_save(layout)
        dialog.draw()
        return True

    def restore(self, redo=False):
        """Undo a pending form before moving through committed preview changes."""
        if self.dirty():
            if not redo:
                self.future[:] = [(self.dialog.result, self.index, self.form())]
                self.load(self.index)
                self.feedback.set("入力中の変更を戻しました。")
            return False
        source, target = (self.future, self.history) if redo else (self.history, self.future)
        if not source:
            return False
        result, index, pending = source[-1]
        if pending is not None:
            source.pop()
            self.load(index)
            start, end, text, name, self.speaker = pending
            self.start.set(start)
            self.end.set(end)
            self.refresh_profiles()
            self.show_name(name)
            self.text.delete("1.0", "end")
            self.text.insert("1.0", text)
            self.modified()
            self.feedback.set("入力中の内容を復元しました。")
            return False
        previous = (self.dialog.result, self.index, None)
        if not self.display(result, index, "字幕の編集をやり直しました。" if redo else "字幕の編集を元に戻しました。"):
            return False
        source.pop()
        target.append(previous)
        self.dialog.timeline.update_actions()
        return True
