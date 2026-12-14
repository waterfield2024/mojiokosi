"""Choose a video or audio source, open previews and confirm MP4 exports."""
from copy import deepcopy
from datetime import datetime
import time
import uuid
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from whisper_local.core.audio_video import saved_audio
from whisper_local.core.engine import RESULTS, youtube_url
from whisper_local.core.result_media import AUDIO_EXTENSIONS, MEDIA_EXTENSIONS

VIDEO_TYPES = [("動画", " ".join("*" + ext for ext in sorted(MEDIA_EXTENSIONS - AUDIO_EXTENSIONS))),
               ("すべてのファイル", "*.*")]


class VideoSourceDialog(tk.Toplevel):
    def __init__(self, parent, result, folder):
        super().__init__(parent)
        self.withdraw()
        self.choice = None
        self.audio = saved_audio(result, folder)
        self.title("MP4に保存する内容")
        self.transient(parent)
        self.resizable(False, False)
        outer = ttk.Frame(self, padding=24)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="この録音には映像がありません" if result.get("mode")=="realtime" and not result.get("screen_recording") else
                  "MP4に使う映像を選ぶ", style="Preview.Title.TLabel").pack(anchor="w")
        explanation = ("この回は「録音のみ」で保存されています。\n音声を再生して確認できますが、再生していた動画の映像は残っていません。"
                       if result.get("mode") == "realtime" else
                       "この結果には、利用できる元動画がありません。\n保存した音声があれば、音声と字幕だけでもMP4にできます。")
        if result.get("screen_recording"):
            explanation = "録画した映像を利用できない場合も、録音と字幕をMP4に保存できます。\n映像を付けたい場合は、対応する元動画を選んでください。"
        ttk.Label(outer, text=explanation, wraplength=560).pack(anchor="w", pady=(12, 20))
        self.audio_button = ttk.Button(outer, text="録音を再生・確認する（映像なし）", style="Accent.TButton",
                                       command=self.use_audio, state="normal" if self.audio else "disabled")
        self.audio_button.pack(fill="x")
        ttk.Label(outer, text="黒い背景に字幕を表示します。確認後、そのままMP4として保存できます。" if self.audio else
                  "保存した音声が見つかりません。録音を含む結果フォルダーが必要です。",
                  wraplength=560).pack(anchor="w", pady=(6, 20))
        self.video_button = ttk.Button(outer, text="手元の動画に字幕を付ける…", command=self.use_video)
        self.video_button.pack(fill="x")
        ttk.Label(outer, text="録音と同じ開始位置の動画ファイルがある場合に選んでください。",
                  wraplength=560).pack(anchor="w", pady=(6, 18))
        ttk.Separator(outer).pack(fill="x")
        ttk.Label(outer, text="次回から映像も残すには、開始前に「ウィンドウを録画」か「画面全体を録画」を選びます。" if result.get("mode")=="realtime" else
                  "保存先は、プレビューの「MP4を保存…」で指定します。",
                  wraplength=560).pack(anchor="w", pady=(14, 12))
        ttk.Button(outer, text="キャンセル", command=self.destroy).pack(anchor="e")
        self.bind("<Escape>", lambda event: self.destroy())
        self.update_idletasks()
        x = max(0, parent.winfo_rootx() + (parent.winfo_width() - self.winfo_reqwidth()) // 2)
        y = max(0, parent.winfo_rooty() + (parent.winfo_height() - self.winfo_reqheight()) // 2)
        self.geometry(f"+{x}+{y}")
        self.deiconify()
        self.grab_set()
        (self.audio_button if self.audio else self.video_button).focus_set()

    def use_audio(self):
        if self.audio is not None:
            self.choice = {"video_export_mode": "audio_subtitles", "video_source": str(self.audio)}
            self.destroy()

    def use_video(self):
        source = filedialog.askopenfilename(parent=self,
            title="字幕を付ける元動画を開く（保存先はプレビュー後に指定）",
            filetypes=VIDEO_TYPES)
        if source:
            self.choice = {"video_export_mode": "source_video", "video_source": str(Path(source).resolve())}
            self.destroy()


def choose_video_source(parent, result, folder):
    dialog = VideoSourceDialog(parent, result, folder)
    parent.wait_window(dialog)
    return dialog.choice


def preview_source(parent, result, folder, selected):
    """Only trust an external local path if the user selected it for this operation."""
    from whisper_local.core.result_media import result_file
    from whisper_local.capture.screen_capture import recorded_video

    data = dict(result)
    recorded = recorded_video(data, folder)
    if recorded and data.get('video_export_mode') in (None, 'recorded_screen'):
        data['video_source'] = str(recorded)
    source = str(data.get('video_source') or data.get('source') or '')
    selected_source = None
    needs_source = data.get('video_export_mode') == 'audio_subtitles'
    try:
        source = youtube_url(source)
    except ValueError:
        local = result_file(folder, source, MEDIA_EXTENSIONS)
        if local:
            source = str(local)
        elif source and source == selected:
            selected_source = source
        else:
            source = ''
        needs_source = needs_source or not Path(source).is_file() or Path(source).suffix.lower() in AUDIO_EXTENSIONS

    if needs_source:
        choice = choose_video_source(parent, data, folder)
        if not choice:
            return None
        data.update(choice)
        source = choice['video_source']
        selected_source = source if choice['video_export_mode'] == 'source_video' else None
    data['video_source'] = source
    return data, selected_source


def choose_mp4_output(preview, clip=None):
    folder = preview.folder
    if getattr(preview, "standalone", False) or clip:
        if (preview.result.get("mode") == "youtube" or preview.result.get("source_mode") == "youtube"
                or preview.result.get("video_export_mode") == "audio_subtitles"):
            downloads = Path.home() / "Downloads"
            folder = downloads if downloads.is_dir() else Path.home()
        else:
            folder = preview.source.parent
    audio_only = preview.result.get("video_export_mode") == "audio_subtitles"
    stem = "音声と字幕_黒背景" if audio_only else "字幕付き"
    if not any(row["text"].strip() for row in preview.result.get("segments", [])):
        stem = "字幕なし"
    title = "音声と字幕のMP4を保存（黒背景）" if audio_only else "字幕を焼き込んだMP4を保存"
    if clip:
        from whisper_local.core.engine import timestamp
        first = timestamp(clip.start_cs / 100)[:-1].replace(":", "-")
        last = timestamp(clip.end_cs / 100)[:-1].replace(":", "-")
        stem = f"切り抜き_{first}_{last}"
        title = "選択範囲をMP4で保存"
    suggested = stem + ".mp4"
    if (folder / suggested).exists():
        suggested = stem + time.strftime("_%Y%m%d_%H%M%S.mp4")
    name = filedialog.asksaveasfilename(parent=preview, title=title,
        initialdir=str(folder), initialfile=suggested, defaultextension=".mp4", filetypes=[("MP4動画", "*.mp4")])
    if not name:
        return None
    output = Path(name).resolve()
    if output.suffix.lower() != ".mp4":
        raise ValueError("ファイル名の末尾は .mp4 にしてください。")
    if output == preview.source.resolve() or (output.exists() and output.samefile(preview.source)):
        raise ValueError("元動画と同じ名前には保存できません。別の名前を指定してください。")
    return output


def standalone_source(parent, mode, value):
    """Use the user's current selection, or choose a local video when the field is empty."""
    value = value.strip().strip('"')
    selected = None
    if mode == "youtube" and value:
        source = youtube_url(value)
        title = "YouTube " + source.rsplit("=", 1)[-1]
    else:
        name = value or filedialog.askopenfilename(parent=parent, title="文字起こしせずに動画を開く",
                                                    filetypes=VIDEO_TYPES)
        if not name:
            return None
        path = Path(name)
        if path.suffix.lower() not in MEDIA_EXTENSIONS - AUDIO_EXTENSIONS or not path.is_file():
            raise ValueError("「ファイルを選ぶ」でMP4、MOV、MKVなどの動画を選んでください。")
        source = selected = str(path.resolve(strict=True))
        mode, title = "file", path.stem
    data = dict(mode=mode, title=title, source=source, video_source=source, manual_subtitles=True,
                video_export_mode="source_video", segments=[], speakers={})
    return data, selected


class VideoControls:
    def _focus_video_preview(self):
        if self.video_preview is None or not self.video_preview.winfo_exists():
            return False
        self.video_preview.lift()
        return True

    def open_video(self, *, cut=False):
        """Start an independent preview. A results folder is created only on save."""
        if self.proc or self._focus_video_preview():
            return
        try:
            from whisper_local.video.video_preview_ui import VideoPreviewDialog
            choice = standalone_source(self.root, self.mode.get(), self.source.get())
            if not choice:
                return
            data, selected = choice
            folder = RESULTS / f"{datetime.now():%Y%m%d_%H%M%S}_手動字幕_{uuid.uuid4().hex[:8]}"
            self.video_preview = VideoPreviewDialog(self, data, folder, selected_source=selected, standalone=True,
                                                    start_clipping=cut)
        except Exception as exc:
            messagebox.showerror("動画を開けません", str(exc), parent=self.root)

    def export_video(self):
        if self.proc or self.result_data is None:
            return
        if self._focus_video_preview():
            return
        self.commit()
        try:
            from whisper_local.video.video_preview_ui import VideoPreviewDialog
            folder = self.result_path.parent
            choice = preview_source(self.root, self.result_data, folder, self.source.get().strip().strip('"'))
            if not choice:
                return
            data, selected_source = choice
            data.update(segments=self.segments, speakers=self.speakers)
            self.video_preview = VideoPreviewDialog(self, data, folder, selected_source=selected_source)
        except Exception as exc:
            messagebox.showerror("動画を保存できません", str(exc))

    def save_video_preview(self, preview, *, edits_only=False, clip=None, captions=True):
        if self.proc or self.video_preview is not preview:
            return
        from whisper_local.video.video_layout import normalize_layout
        layout = normalize_layout(preview.settings)
        if edits_only:
            self.commit_video_preview(preview, layout)
            self.stage = "字幕の編集を保存しました。次回のプレビューとSRT出力に反映されます。"
            preview.destroy()
            return
        output = choose_mp4_output(preview, clip)
        if output is None:
            return
        if clip:
            # Work on a snapshot. Keep the full transcript, edit history and
            # source recording available for another cut, even on failure.
            result = {"segments": preview.result["segments"] if captions else [],
                      "speakers": preview.result.get("speakers", {}) if captions else {}}
        elif preview.standalone and not preview.result['segments']:
            result = preview.result
        else:
            self.commit_video_preview(preview, layout)
            result = self.result_data
        self.launch_worker({
            'operation': 'video', 'result': deepcopy(result), 'caption_layout': layout,
            'caption_direction': layout['direction'], 'caption_position': layout['position'],
            'prepared_video': str(preview.source), 'result_folder': str(preview.folder), 'output': str(output),
            **({"clip": clip.times()} if clip else {}),
        })
        if clip:
            return output
        preview.destroy()

    def commit_video_preview(self, preview, layout):
        from whisper_local.video.preview_edits import save_preview_edits
        from whisper_local.subtitles.vertical_subtitles import DIRECTIONS, POSITIONS
        save_preview_edits(self, preview, layout)
        self.caption_direction.set(next(k for k, v in DIRECTIONS.items() if v == layout["direction"]))
        if layout["direction"] == "vertical":
            self.caption_position.set(next(k for k, v in POSITIONS.items() if v == layout["position"]))

    def play_video(self):
        from whisper_local.video.video_preview_ui import VideoPreviewDialog
        if self._focus_video_preview():
            return
        if self.video_path and self.video_path.suffix.lower() == ".mp4" and self.video_path.is_file():
            self.video_preview = VideoPreviewDialog(self, {"segments": []}, self.video_path.parent,
                                                   playback_path=self.video_path)
