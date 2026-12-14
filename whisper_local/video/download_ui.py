"""Save an authorized URL, then optionally transcribe or edit the saved file."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from whisper_local.system.platform_support import open_path
from whisper_local.ui.ui_theme import window_heading
from whisper_local.video.download_job import DownloadJob
from whisper_local.video.media_download import QUALITIES


class DownloadDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.withdraw()
        self.app = app
        self.job = self.output = None
        self.closing = False
        self.title("動画をダウンロード")
        self.transient(app.root)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda e: self.close())
        window_heading(self, "動画・音声のダウンロード")
        value = app.source.get().strip()
        self.url = tk.StringVar(self, value=value if app.mode.get() == "youtube" or "://" in value else "")
        self.authorized = tk.BooleanVar(self)
        self.fmt = tk.StringVar(self, value="mp4")
        self.quality = tk.StringVar(self)
        self.levels = {"mp4": "1080p（フルHD）", "mp3": "192 kbps"}
        self.name = tk.StringVar(self)
        downloads = Path.home() / "Downloads"
        self.folder = tk.StringVar(self, value=str(downloads if downloads.is_dir() else Path.home()))
        self.status = tk.StringVar(self)
        form = self.form = ttk.Frame(self, padding=(20, 14))
        form.pack(fill="both", expand=True)
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="YouTubeの動画URL または 動画ファイルの直接リンク").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 5))
        self.entry = ttk.Entry(form, textvariable=self.url, width=56)
        self.entry.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.paste_button = ttk.Button(form, text="貼り付け", command=self.paste)
        self.paste_button.grid(row=1, column=2, padx=(8, 0), sticky="ew")
        choices = ttk.Frame(form)
        choices.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(16, 4))
        self.radios = []
        for fmt, text in (("mp4", "動画（MP4）"), ("mp3", "音声のみ（MP3）")):
            radio = ttk.Radiobutton(choices, text=text, style="Source.TRadiobutton",
                                    variable=self.fmt, value=fmt, command=self.set_format)
            radio.pack(side="left", padx=(0, 5))
            self.radios.append(radio)
        self.combo = ttk.Combobox(choices, textvariable=self.quality, width=18, state="readonly")
        self.combo.pack(side="right")
        self.combo.bind("<<ComboboxSelected>>", self.remember_quality)
        self.quality_label = ttk.Label(choices)
        self.quality_label.pack(side="right", padx=(12, 8))
        self.hint = ttk.Label(form, style="Sub.TLabel")
        self.hint.grid(row=3, column=0, columnspan=3, sticky="w", pady=(2, 14))
        ttk.Separator(form).grid(row=4, column=0, columnspan=3, sticky="ew")
        ttk.Label(form, text="保存先").grid(row=5, column=0, sticky="w", padx=(0, 12), pady=(14, 8))
        self.directory = ttk.Entry(form, textvariable=self.folder, state="readonly")
        self.directory.grid(row=5, column=1, sticky="ew", pady=(14, 8))
        self.folder_button = ttk.Button(form, text="変更…", command=self.choose_folder)
        self.folder_button.grid(row=5, column=2, sticky="ew", padx=(8, 0), pady=(14, 8))
        ttk.Label(form, text="ファイル名").grid(row=6, column=0, sticky="w", padx=(0, 12))
        self.filename = ttk.Entry(form, textvariable=self.name)
        self.filename.grid(row=6, column=1, sticky="ew")
        self.ext = ttk.Label(form)
        self.ext.grid(row=6, column=2, sticky="w", padx=8)
        ttk.Label(form, text="空欄なら元のタイトルを使用。同名のファイルには連番を付けます。",
                  style="Sub.TLabel").grid(row=7, column=0, columnspan=3, sticky="w", pady=(5, 14))
        self.check = ttk.Checkbutton(form, text="配布元（YouTubeなど）と必要な権利者がこの方法での保存を許可しています",
                                     variable=self.authorized, command=self.update_start)
        self.check.grid(row=8, column=0, columnspan=3, sticky="w")
        track = ttk.Frame(form, height=5)
        track.grid(row=9, column=0, columnspan=3, sticky="ew", pady=(12, 5))
        track.pack_propagate(False)
        self.progress = ttk.Progressbar(track, mode="determinate")
        self.progress.pack(fill="both", expand=True)
        ttk.Label(form, textvariable=self.status, style="Sub.TLabel", wraplength=560).grid(
            row=10, column=0, columnspan=3, sticky="w")
        buttons = ttk.Frame(form)
        buttons.grid(row=11, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        self.start_button = ttk.Button(buttons, text="ダウンロード開始", style="Accent.TButton", command=self.start)
        self.start_button.pack(side="right")
        self.cancel_button = ttk.Button(buttons, text="閉じる", command=self.stop_or_close)
        self.cancel_button.pack(side="right", padx=8)
        self.url.trace_add("write", self.url_changed)
        self.set_format()
        self.update_start()
        self.update_idletasks()
        self.minsize(self.winfo_reqwidth(), self.winfo_reqheight())
        x = app.root.winfo_rootx() + (app.root.winfo_width() - self.winfo_reqwidth()) // 2
        y = app.root.winfo_rooty() + (app.root.winfo_height() - self.winfo_reqheight()) // 2
        self.geometry(f"+{x}+{y}")
        self.deiconify()
        self.grab_set()
        self.entry.focus_set()
        self.entry.selection_range(0, "end")
        self.directory.xview_moveto(1)

    def remember_quality(self, event):
        self.levels[self.fmt.get()] = self.quality.get()

    def set_format(self):
        fmt = self.fmt.get()
        self.ext.configure(text="." + fmt)
        self.quality_label.configure(text="画質" if fmt == "mp4" else "音質")
        self.combo.configure(values=list(QUALITIES[fmt]))
        self.quality.set(self.levels[fmt])
        self.hint.configure(text="解像度は短い辺の上限です。元の動画より大きくしません。" if fmt == "mp4"
                            else "映像を含めず、選んだ音質で音声だけを保存します。")

    def paste(self):
        try:
            self.url.set(self.clipboard_get().strip())
        except tk.TclError:
            self.status.set("URLをコピーしてから貼り付けてください。")

    def url_changed(self, *_):
        self.authorized.set(False)
        self.update_start()

    def update_start(self):
        enabled = self.url.get().strip() and self.authorized.get() and not self.job
        self.start_button.configure(state="normal" if enabled else "disabled")
        if not self.job:
            self.status.set("URLを入力してください。" if not self.url.get().strip() else
                            "保存先と品質を確認して開始してください。" if enabled else
                            "この方法での保存が許可されている場合のみ、上の項目にチェックしてください。")

    def choose_folder(self):
        folder = filedialog.askdirectory(parent=self, title="ダウンロードの保存先", initialdir=self.folder.get())
        if folder:
            self.folder.set(folder)
            self.directory.xview_moveto(1)

    def lock(self, busy):
        for control in (self.entry, self.filename, self.paste_button, self.folder_button, self.check, *self.radios):
            control.configure(state="disabled" if busy else "normal")
        self.combo.configure(state="disabled" if busy else "readonly")
        self.cancel_button.configure(text="停止" if busy else "閉じる", state="normal")
        self.update_start()

    def start(self):
        if self.job:
            return
        try:
            fmt = self.fmt.get()
            self.job = DownloadJob(self.url.get(), self.folder.get(), self.name.get(), fmt,
                                   QUALITIES[fmt][self.quality.get()], self.authorized.get())
        except (ValueError, OSError) as exc:
            messagebox.showerror("ダウンロードを開始できません", str(exc), parent=self)
            return
        self.lock(True)
        self.show_progress("準備しています…")
        self.after(80, self.poll)

    def show_progress(self, text, percent=None):
        self.status.set(text)
        if percent is None:
            if str(self.progress["mode"]) != "indeterminate":
                self.progress.configure(mode="indeterminate")
                self.progress.start(14)
        else:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=max(0, min(percent, 100)))

    def poll(self):
        while not self.job.events.empty():
            event = self.job.events.get_nowait()
            if event["kind"] == "status":
                if not self.job.cancelled:
                    self.show_progress(event["text"], event.get("percent"))
                continue
            job, self.job = self.job, None
            self.lock(False)
            self.show_progress("停止しました。", 0)
            try:
                self.output = job.finish(event)
            except (ValueError, OSError) as exc:
                self.status.set("保存できませんでした。設定を確認して再試行できます。")
                messagebox.showerror("ダウンロードできません", str(exc), parent=self)
            if self.closing:
                self.close()
            elif self.output:
                self.show_saved(event["detail"])
            return
        self.after(80, self.poll)

    def show_saved(self, detail):
        self.form.pack_forget()
        box = ttk.Frame(self, padding=20)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="保存しました", style="Preview.Title.TLabel").pack(anchor="w")
        ttk.Label(box, text=detail, style="Sub.TLabel").pack(anchor="w", pady=(6, 0))
        ttk.Label(box, text=str(self.output), wraplength=530).pack(anchor="w", pady=(8, 18))
        ttk.Button(box, text="保存先を開く", command=self.reveal).pack(anchor="w")
        ttk.Separator(box).pack(fill="x", pady=18)
        ttk.Label(box, text="このファイルを使う", style="Section.TLabel").pack(anchor="w", pady=(0, 10))
        ttk.Button(box, text="文字起こしを開始", style="Accent.TButton",
                   command=lambda: self.use(self.app.start)).pack(fill="x")
        if self.output.suffix.lower() == ".mp4":
            self.cut_button = ttk.Button(box, text="動画を切り抜く…", command=lambda: self.use(self.app.open_video, cut=True))
            self.cut_button.pack(fill="x", pady=(8, 0))
            ttk.Button(box, text="字幕を編集…", command=lambda: self.use(self.app.open_video)).pack(fill="x", pady=8)
        ttk.Button(box, text="閉じる", command=self.close).pack(side="bottom", anchor="e", pady=(14, 0))
        self.app.stage = "保存しました　" + str(self.output)

    def reveal(self):
        try:
            open_path(self.output.parent)
        except OSError as exc:
            messagebox.showerror("保存先を開けません", str(exc), parent=self)

    def use(self, action, **options):
        if not self.output.is_file():
            messagebox.showerror("ファイルが見つかりません", "保存先のファイルを確認してください。", parent=self)
            return
        self.app.mode.set("file")
        self.app.change_mode()
        self.app.source.set(str(self.output))
        self.close()
        action(**options)

    def stop_or_close(self):
        if self.job:
            self.job.cancel()
            self.cancel_button.configure(state="disabled")
            self.status.set("停止しています…")
        else:
            self.close()

    def close(self):
        if self.job:
            self.closing = True
            self.stop_or_close()
            return
        self.app.download_dialog = None
        self.app.data_transfer_active = False
        self.destroy()


def open_download(app):
    existing = getattr(app, "download_dialog", None)
    if existing is not None:
        existing.lift()
        return
    if app.proc or getattr(app, "data_transfer_active", False) or app._focus_video_preview():
        return
    app.download_dialog = DownloadDialog(app)
    app.data_transfer_active = True
