"""Choose a saved transcription without switching the video's source or the main window."""
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from whisper_local.core.engine import RESULTS
from whisper_local.core.result_media import result_file
from whisper_local.library.transcript_library import load_records
from whisper_local.library.transcript_library_ui import record_table
from whisper_local.subtitles.caption_import import read_captions
from whisper_local.ui.ui_theme import window_heading


def _scan(folder, events, stop):
    try:
        records, skipped = load_records(folder, stop.is_set)
        events.put((records, skipped))
    except (OSError, ValueError) as exc:
        events.put(str(exc))


class CaptionPicker(tk.Toplevel):
    def __init__(self, preview):
        super().__init__(preview)
        self.withdraw()
        self.transient(preview)
        self.title("文字起こしを読み込む")
        self.result = None
        self.records = []
        self.skipped = 0
        self.stop = threading.Event()
        self.events = queue.Queue()
        self.timer = None
        self.query = tk.StringVar(self)
        self.status = tk.StringVar(self, value="保存した記録を読み込んでいます…")
        self.sample = tk.StringVar(self)
        window_heading(self, "保存した記録から字幕を読み込む")
        box = ttk.Frame(self, padding=(16, 12))
        box.pack(fill="both", expand=True)
        search = ttk.Frame(box)
        search.pack(fill="x", pady=(0, 8))
        ttk.Label(search, text="日付・タイトル").pack(side="left", padx=(0, 8))
        entry = ttk.Entry(search, textvariable=self.query)
        entry.pack(side="left", expand=True, fill="x")
        ttk.Label(search, textvariable=self.status, style="Sub.TLabel").pack(side="right", padx=(8, 0))
        self.query.trace_add("write", self.filter_records)
        buttons = ttk.Frame(box)
        buttons.pack(side="bottom", fill="x", pady=(10, 0))
        self.file_button = ttk.Button(buttons, text="ファイルから選ぶ…", command=self.browse)
        self.file_button.pack(side="left")
        self.use_button = ttk.Button(buttons, text="字幕として読み込む", style="Accent.TButton",
                                     command=self.accept, state="disabled")
        self.use_button.pack(side="right")
        ttk.Button(buttons, text="キャンセル", command=self.destroy).pack(side="right", padx=8)
        ttk.Separator(box).pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Label(box, text="ファイルは文字起こし結果のJSON、SRT、時刻付きTXTに対応しています。",
                  style="Sub.TLabel").pack(side="bottom", anchor="w")
        sample = ttk.Label(box, textvariable=self.sample, width=1, wraplength=650)
        sample.pack(side="bottom", fill="x", pady=8)
        sample.bind("<Configure>", lambda e: sample.configure(wraplength=max(180, e.width)))
        self.table = record_table(box, [("記録日時", 175), ("発言数", 85), ("タイトル", 390)], 8)
        self.table.bind("<<TreeviewSelect>>", self.select)
        self.table.bind("<Double-Button-1>", self.accept)
        self.bind("<Return>", self.accept)
        self.bind("<Escape>", lambda e: self.destroy())
        self.minsize(580, 380)
        width, height = min(780, preview.winfo_width() - 24), min(520, preview.winfo_height() - 24)
        x = preview.winfo_rootx() + (preview.winfo_width() - width) // 2
        y = preview.winfo_rooty() + (preview.winfo_height() - height) // 2
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.deiconify()
        self.grab_set()
        entry.focus_set()
        threading.Thread(target=_scan, args=(RESULTS, self.events, self.stop), daemon=True).start()
        self.timer = self.after(40, self.poll)

    def poll(self):
        self.timer = None
        try:
            result = self.events.get_nowait()
        except queue.Empty:
            self.timer = self.after(60, self.poll)
            return
        if isinstance(result, str):
            self.status.set("記録を開けませんでした")
            self.sample.set(result)
            return
        self.records, self.skipped = result
        self.filter_records()

    def filter_records(self, *_):
        query = self.query.get().strip().casefold()
        self.table.delete(*self.table.get_children())
        for i, record in enumerate(self.records):
            date = record.date.strftime("%Y/%m/%d %H:%M")
            if query in f"{date} {record.title}".casefold():
                self.table.insert("", "end", iid=str(i), values=(date, len(record.lines), record.title))
        items = self.table.get_children()
        label = f"{len(items)}件" if items else "該当する記録がありません"
        if self.skipped:
            label += f"（読込不可 {self.skipped}件）"
        self.status.set(label)
        if items:
            self.table.selection_set(items[0])
            self.table.focus(items[0])
        self.select()

    def select(self, event=None):
        selection = self.table.selection()
        record = self.records[int(selection[0])] if selection else None
        line = next((s for s in record.lines if s.text.strip()), None) if record else None
        self.use_button.configure(state="normal" if line else "disabled")
        if line:
            self.sample.set((f"{line.speaker}　" if line.speaker else "") + line.text[:90])
        else:
            self.sample.set("この記録には発言がありません。" if record else "保存したファイルからも読み込めます。")

    def accept(self, event=None):
        if self.use_button.instate(["disabled"]) or not self.table.selection():
            return
        if event and event.widget is self.table and event.num == 1 and not self.table.identify_row(event.y):
            return
        record = self.records[int(self.table.selection()[0])]
        path = result_file(RESULTS, record.path.relative_to(RESULTS), {".json"})
        if path is None:
            messagebox.showerror("読み込めません", "記録が移動または削除されました。一覧を開き直してください。", parent=self)
            return
        self.result = path
        self.destroy()

    def browse(self):
        name = filedialog.askopenfilename(parent=self, title="文字起こし・字幕を選ぶ", initialdir=str(RESULTS),
            filetypes=[("文字起こし・字幕", "*.json *.srt *.txt"), ("文字起こし結果", "*.json"),
                       ("字幕", "*.srt"), ("時刻付きテキスト", "*.txt")])
        if name:
            self.result = Path(name)
            self.destroy()

    def destroy(self):
        self.stop.set()
        if self.timer is not None:
            self.after_cancel(self.timer)
        super().destroy()


def choose_captions(preview):
    picker = CaptionPicker(preview)
    preview.wait_window(picker)
    if preview.closed:
        return None
    preview.grab_set()
    return picker.result


def import_captions(preview):
    if (not preview.standalone or preview.frame is None or preview.media_failed
            or preview.busy or preview.seek_id or preview.timeline.drag):
        return
    playing = preview.want_playing
    if playing:
        preview.toggle_play()
    try:
        path = choose_captions(preview)
        if not path:
            return
        try:
            captions = read_captions(path, preview.duration)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
            messagebox.showerror("字幕を読み込めません", f"読み込むファイルの内容を確認してください。\n{exc}", parent=preview)
            return
        count = len(captions.segments)
        warnings = []
        if preview.result["segments"]:
            warnings.append("編集中の字幕を入れ替えます。読み込み後に「元に戻す」で取り消せます。")
        if captions.skipped:
            warnings.append(f"動画の範囲外など、表示できない字幕が{captions.skipped}件あります。")
        if captions.shortened:
            warnings.append(f"動画の終わりを超える字幕{captions.shortened}件は、映像の終了まで表示します。")
        if warnings and not messagebox.askyesno("字幕の読み込み", "\n".join(warnings) +
                f"\n\n{count}件の字幕を読み込みますか？", parent=preview, default="no"):
            return
        if preview.panel != "edit":
            preview.show_panel("edit")
        editor = preview.timing
        if not editor.apply_pending():
            return
        candidate = captions.apply_to(preview.result)
        index = next((i for i, row in enumerate(captions.segments)
                      if row["start"] <= preview.shown_time < row["caption_timing"]["end"]), 0)
        if editor.change(candidate, index, f"字幕を{count}件読み込みました。"):
            if preview.layout and preview.layout.index_at(preview.shown_time) is None:
                editor.seek_selected()
    finally:
        if playing and not preview.closed:
            if preview.seek_id or preview.busy:
                preview.resume_after_seek = True
            else:
                preview.toggle_play()
