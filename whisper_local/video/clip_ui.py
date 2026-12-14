"""Non-destructive selection of one time span in the existing video preview."""
import tkinter as tk
from tkinter import ttk, messagebox

from whisper_local.comparison.comparison_audio_range import parse_audio_time
from whisper_local.comparison.comparison_waveform_ui import RangeWaveform
from whisper_local.core.engine import timestamp
from whisper_local.system.platform_support import open_path
from whisper_local.video.clip_range import ClipRange


def clock(seconds):
    return timestamp(round(seconds, 2))[:-1]


class ClipPanel(ttk.Frame):
    def __init__(self, parent, dialog):
        super().__init__(parent)
        self.dialog = dialog
        self.start = tk.StringVar(self)
        self.end = tk.StringVar(self)
        self.summary = tk.StringVar(self)
        self.feedback = tk.StringVar(self)
        self.captions = tk.BooleanVar(self, True)
        self.current = None
        self.output = None
        self.updating = self.exporting = False
        self.timer = None
        self.drag_edge = None
        self.wave = RangeWaveform(self, self.start, self.end, self.apply_drag, seek=dialog.seek_to,
                                  video_range=True)
        self.wave.pack(fill="x")

        times = ttk.Frame(self)
        times.pack(fill="x", pady=(8, 4))
        self.mark_buttons = []
        for label, var in (("開始", self.start), ("終了", self.end)):
            ttk.Label(times, text=label).pack(side="left")
            entry = ttk.Entry(times, textvariable=var, width=13, justify="center")
            entry.pack(side="left", padx=5)
            entry.bind("<Return>", lambda e, v=var: self.locate(v))
            entry.bind("<Up>", lambda e, v=var: self.step(v, .1))
            entry.bind("<Down>", lambda e, v=var: self.step(v, -.1))
            var.trace_add("write", self.changed)
            button = ttk.Button(times, text=f"今を{label}に", width=0, command=lambda v=var: self.mark(v))
            button.pack(side="left", padx=(0, 14))
            self.mark_buttons.append(button)
        self.reset_button = ttk.Button(times, text="範囲をリセット", width=0, command=self.reset)
        self.reset_button.pack(side="right")

        self.message = ttk.Label(self, textvariable=self.feedback, style="Sub.TLabel", width=1)
        self.message.pack(fill="x", pady=(2, 6))
        buttons = ttk.Frame(self)
        buttons.pack(fill="x")
        self.play_button = ttk.Button(buttons, text="範囲を再生", style="Soft.TButton", command=self.play)
        self.play_button.pack(side="left")
        self.include = ttk.Checkbutton(buttons, text="字幕を入れる", variable=self.captions, command=dialog.draw)
        self.save_button = ttk.Button(buttons, text="選択範囲をMP4で保存…", style="Accent.TButton", command=self.save)
        self.save_button.pack(side="right")
        self.reveal = ttk.Button(buttons, text="保存先を開く", command=self.open_folder)
        ttk.Label(buttons, textvariable=self.summary, style="Step.TLabel", width=1).pack(
            side="left", fill="x", expand=True, padx=8)

    def show(self):
        d = self.dialog
        if self.wave.key != d.source or self.wave.duration != d.duration:
            self.current = None
        if not self.current:
            self.reset()
        self.wave.sync_clip(d.source, [self.span()], d.duration, True, d.source if d.has_audio else None)
        self.wave.set_playhead(d.shown_time)
        if d.layout and d.layout.cues:
            self.include.pack(side="left", after=self.play_button, padx=12)
        else:
            self.include.pack_forget()
        self.update_controls()
        self.grid()

    def hide(self):
        self.wave.pause()
        self.grid_remove()

    def span(self):
        return self.current.start_cs / 100, self.current.end_cs / 100

    def reset(self):
        self.set_times(0, self.dialog.duration)
        self.wave.set_view(0, self.dialog.duration)

    def set_times(self, start, end):
        self.updating = True
        self.start.set(clock(start))
        self.end.set(clock(end))
        self.updating = False
        self.changed()

    def changed(self, *_):
        if self.updating:
            return
        d = self.dialog
        if d.play_until is not None:
            d.stop_playback()
        if self.wave.drag:
            self.drag_edge = self.wave.drag["mode"]
        try:
            times = {"start": parse_audio_time(self.start.get()), "end": parse_audio_time(self.end.get())}
            self.current = ClipRange.checked(times, d.duration)
            self.summary.set("長さ　" + clock(self.current.seconds))
            note = "時刻か秒数を入力できます。Enterでその位置へ移動、↑↓で0.1秒ずつ調整できます。"
            if self.wave.drag:
                note = "マウスを離して範囲を決定　／　Escで取り消し"
            if self.wave.drag is None:
                self.wave.spans = [self.span()]
                self.wave.draw()
        except ValueError as exc:
            self.current = None
            self.summary.set("")
            note = str(exc)
        if not self.exporting:
            self.feedback.set(note)
        self.update_controls()

    def apply_drag(self):
        if not self.current:
            return False
        self.set_times(*self.span())
        self.locate(self.end if self.drag_edge == "end" else self.start)
        return True

    def mark(self, var):
        var.set(clock(self.dialog.shown_time))

    def step(self, var, amount):
        try:
            var.set(clock(min(self.dialog.duration, max(0, parse_audio_time(var.get()) + amount))))
            self.locate(var)
        except ValueError as exc:
            self.feedback.set(str(exc))
        return "break"

    def locate(self, var):
        if self.current:
            d = self.dialog
            d.resume_after_seek = False
            d.stop_playback()
            start, end = self.span()
            d.seek_to(start if var is self.start else max(start, end - .04))
        return "break"

    def update_controls(self):
        d = self.dialog
        ready = d.frame is not None and not d.busy and not d.media_failed and not d.seek_id
        for button in self.mark_buttons:
            button.configure(state="normal" if ready else "disabled")
        enabled = bool(ready and self.current and not self.wave.drag)
        self.play_button.configure(state="normal" if enabled else "disabled")
        if not self.exporting:
            self.save_button.configure(state="normal" if enabled else "disabled")

    def play(self):
        if not self.current:
            return
        d = self.dialog
        d.resume_after_seek = False
        d.stop_playback()
        d.start_playback(*self.span())

    def with_captions(self):
        return self.captions.get() and bool(self.dialog.layout and self.dialog.layout.cues)

    def save(self):
        d = self.dialog
        if self.exporting:
            d.app.cancel()
            return
        if not self.current or self.wave.drag or d.app.proc:
            return
        d.resume_after_seek = False
        d.stop_playback()
        try:
            output = d.app.save_video_preview(d, clip=self.current, captions=self.with_captions())
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror("切り抜きを保存できません", str(exc), parent=d)
            return
        if output:
            self.exporting = True
            self.output = output
            self.reveal.pack_forget()
            self.save_button.configure(text="書き出しを停止", state="normal")
            d.cut_button.configure(state="disabled")
            self.wait_export()

    def wait_export(self):
        self.timer = None
        app = self.dialog.app
        if app.proc:
            self.feedback.set(app.stage)
            self.timer = self.after(120, self.wait_export)
            return
        self.exporting = False
        self.save_button.configure(text="選択範囲をMP4で保存…")
        self.dialog.cut_button.configure(state="normal")
        if app.completed and app.video_path == self.output:
            self.feedback.set("保存しました　" + self.output.name)
            self.reveal.pack(side="right", padx=6)
        else:
            self.feedback.set("書き出しを停止しました。" if app.cancelled else "保存できませんでした。再試行できます。")
        self.update_controls()

    def open_folder(self):
        try:
            open_path(self.output.parent)
        except OSError as exc:
            messagebox.showerror("保存先を開けません", str(exc), parent=self.dialog)

    def close(self):
        if self.timer:
            self.after_cancel(self.timer)
        self.wave.close()
