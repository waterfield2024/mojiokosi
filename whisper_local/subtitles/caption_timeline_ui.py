"""Interactive subtitle track below the MP4 preview."""
from dataclasses import replace
import math
import tkinter as tk
from tkinter import font, ttk

from whisper_local.subtitles.caption_timeline import CaptionTrack, dragged_interval
from whisper_local.comparison.comparison_waveform_ui import RangeWaveform
from whisper_local.core.engine import timestamp
from whisper_local.ui.ui_theme import FONT, palette


def clock_label(seconds):
    value = timestamp(seconds)[:-1]
    return value[3:] if value.startswith('00:') else value


class CaptionTimeline(RangeWaveform):
    RULER = 26
    LANE = 36

    def __init__(self, parent, dialog):
        self.dialog = dialog
        self.editor = dialog.timing
        self.track = self.snapshot = None
        self.bars = []
        super().__init__(parent, self.editor.start, self.editor.end, self.editor.apply_pending,
                         compact=True, seek=dialog.seek_to)
        self.label_font = font.Font(self, family=FONT, size=9)
        self.readout = tk.StringVar(self)
        header = ttk.Frame(self)
        header.pack(before=self.canvas, fill='x', pady=(0, 3))
        heading = ttk.Label(header, text='字幕タイムライン', style='Step.TLabel')
        heading.pack(side='left')
        self.add_button = ttk.Button(header, text='字幕を追加', width=0, command=self.editor.add, state='disabled')
        self.delete_button = ttk.Button(header, text='字幕を削除', width=0, command=self.editor.delete, state='disabled')
        self.undo_button = ttk.Button(header, text='元に戻す', width=0, command=self.undo, state='disabled')
        self.redo_button = ttk.Button(header, text='やり直す', width=0, command=self.redo, state='disabled')
        for button, gap in ((self.add_button, 10), (self.delete_button, 4), (self.undo_button, 10), (self.redo_button, 4)):
            button.pack(side='left', padx=(gap, 0))
        ttk.Button(header, text='全体', width=0, command=lambda: self.set_view(0, self.duration or 1)).pack(side='right')
        zoom_in = ttk.Button(header, text='＋ 拡大', width=0, command=lambda: self.zoom(.5))
        zoom_out = ttk.Button(header, text='− 縮小', width=0, command=lambda: self.zoom(2))
        zoom_in.pack(side='right', padx=4)
        zoom_out.pack(side='right')
        detail = ttk.Label(header, textvariable=self.readout, width=1)
        detail.pack(side='left', fill='x', expand=True, padx=8)

        # Use actual button widths so large Windows fonts and macOS both fit.
        full_width = sum(widget.winfo_reqwidth() for widget in header.winfo_children()) + 52
        small_width = full_width - heading.winfo_reqwidth() * 2 // 3

        def fit_header(event):
            compact = event.width < small_width
            heading.configure(text='字幕' if event.width < full_width else '字幕タイムライン')
            zoom_in.configure(text='＋' if compact else '＋ 拡大')
            zoom_out.configure(text='−' if compact else '− 縮小')
            if event.width < full_width + 140:
                detail.pack_forget()
            elif not detail.winfo_manager():
                detail.pack(side='left', fill='x', expand=True, padx=8)
        header.bind('<Configure>', fit_header)
        self.scrollbar = ttk.Scrollbar(self, orient='horizontal', command=self.scroll)
        for widget in (self.canvas, self.editor.listing):
            widget.bind('<Control-z>', self.undo)
            widget.bind('<Control-y>', self.redo)
            widget.bind('<Control-Shift-Z>', self.redo)
            widget.bind('<Delete>', self.editor.delete)
            if self.tk.call('tk', 'windowingsystem') == 'aqua':
                widget.bind('<Command-z>', self.undo)
                widget.bind('<Command-Shift-Z>', self.redo)
                widget.bind('<BackSpace>', self.editor.delete)
        self._whisper_refresh_tags = self.draw

    def prepare(self):
        dialog = self.dialog
        duration = dialog.duration or (dialog.maximum + .04)
        self.sync_clip(dialog.source, [], duration, True, dialog.source if dialog.has_audio else None)
        self.set_view(0, min(15., duration))
        self.refresh()

    def reset(self):
        self.sync_clip(None, [], None, False, None)
        self.track = self.snapshot = None
        self.grid_remove()

    def refresh(self):
        if not self.enabled:
            return
        if self.snapshot is not self.dialog.result:
            self.track = CaptionTrack(self.dialog.result, self.duration)
            self.snapshot = self.dialog.result
        self.update_actions()
        height = self.RULER + len(self.track.lanes) * self.LANE + (32 if self.source else 4)
        self.canvas.configure(height=height)
        self.grid()
        self.draw()

    def update_actions(self):
        ready = self.enabled and self.dialog.frame is not None and not self.dialog.media_failed
        positioned = ready and not self.dialog.busy and not self.dialog.seek_id
        self.add_button.configure(state='normal' if positioned else 'disabled')
        self.delete_button.configure(state='normal' if ready and self.editor.index is not None else 'disabled')
        dirty = self.editor.dirty()
        self.undo_button.configure(state='normal' if ready and (dirty or self.editor.history) else 'disabled')
        self.redo_button.configure(state='normal' if ready and self.editor.future and not dirty else 'disabled')

    def zoom(self, factor):
        if not self.enabled or self.drag:
            return
        a, b = self.view
        center = self.playhead if self.playhead is not None and a <= self.playhead <= b else (a+b)/2
        width = self.bounded_width((b-a) * factor)
        self.set_view(center - width/2, center + width/2)

    def bounded_width(self, width):
        return min(self.duration, max(.25, width))

    def set_playhead(self, seconds):
        if not self.enabled or self.closed:
            return
        if self.drag and self.drag['mode'] == 'seek':
            return
        self.playhead = seconds
        a, b = self.view
        if not self.drag and not a <= seconds <= b:
            self.set_view(seconds - (b-a)*.2, seconds + (b-a)*.8)
        else:
            self.draw_playhead()

    def draw_playhead(self):
        canvas = self.canvas
        visible = self.playhead is not None and self.view[0] <= self.playhead <= self.view[1]
        canvas.itemconfigure('playhead', state='normal' if visible else 'hidden')
        if visible:
            x = self.x_at(self.playhead)
            canvas.coords('cursor_line', x, 7, x, canvas.winfo_height())
            canvas.coords('cursor_tip', x-5, 0, x+5, 0, x+5, 6, x, 12, x-5, 6)

    def draw_ruler(self, colors):
        left, right = self.bounds()
        a, b = self.view
        spacing = (b-a) * 88 / (right-left)
        steps = (.01, .02, .05, .1, .2, .5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)
        step = next((s for s in steps if s >= spacing), max(3600, math.ceil(spacing/3600)*3600))
        tick = step / 5
        for i in range(math.ceil(a/tick), math.floor(b/tick)+1):
            x = self.x_at(i*tick)
            major = i % 5 == 0
            self.canvas.create_line(x, self.RULER - (8 if major else 4), x, self.RULER,
                                    fill=colors['muted'] if major else colors['scroll'])
            if major:
                label = clock_label(i*tick)
                if step >= 1:
                    label = label.split('.')[0]
                anchor = 'w' if x < left+35 else 'e' if x > right-35 else 'center'
                self.canvas.create_text(x, 9, text=label, font=(FONT, 8), anchor=anchor, fill=colors['muted'])

    def fit_label(self, label, width):
        label = label[:160]
        if self.label_font.measure(label) <= width:
            return label
        lo, hi = 0, len(label)
        while lo < hi:
            middle = (lo + hi + 1) // 2
            if self.label_font.measure(label[:middle] + '…') <= width:
                lo = middle
            else:
                hi = middle - 1
        return label[:lo] + '…' if lo else ''

    def draw_bar(self, clip, selected, colors):
        canvas = self.canvas
        left, right = self.bounds()
        start, end = self.x_at(clip.start/100), self.x_at(clip.end/100)
        x, x2 = max(left, start), min(right, end)
        y = self.RULER + clip.lane * self.LANE + 2
        bottom = y + self.LANE - 4
        if x >= x2:
            return
        self.bars.append((clip, start, end, y, bottom))
        fill = colors['primary' if selected else 'tint']
        ink = colors['on_primary' if selected else 'ink']
        edge = colors['primary' if selected else 'scroll']
        canvas.create_rectangle(x, y, max(x+1, x2-1), bottom, fill=fill, outline=edge, tags='clip')
        if x2-x > 14:
            for pos in (start+5, end-6):
                if x+3 <= pos <= x2-3:
                    canvas.create_line(pos, y+8, pos, bottom-8, fill=ink if selected else colors['accent'], width=2)
        if x2-x > 38:
            canvas.create_text(x+12, (y+bottom)/2, anchor='w', fill=ink, font=self.label_font,
                               text=self.fit_label(clip.label, x2-x-24), tags='clip_label')

    def draw(self):
        if self.closed or not self.enabled or self.track is None:
            return
        canvas, colors = self.canvas, palette(self)
        canvas.delete('all')
        canvas.configure(background=colors['page'], highlightbackground=colors['line'], highlightcolor=colors['accent'])
        left, right = self.bounds()
        a, b = self.view
        self.draw_ruler(colors)
        self.bars = []
        selected = self.track.clips.get(self.editor.index)
        if self.drag and self.drag['mode'] != 'seek':
            selected = self.drag['preview']
        for clip in self.track.visible(a*100, b*100):
            if clip.index != self.editor.index:
                self.draw_bar(clip, False, colors)
        if selected:
            self.draw_bar(selected, True, colors)
            start, end = selected.start/100, selected.end/100
            self.readout.set(f'字幕 {selected.index+1}　{clock_label(start)} 〜 {clock_label(end)} （{end-start:.2f}秒）')
        else:
            self.readout.set('字幕バーを選んでください' if self.track.clips else '字幕なし')
        if self.source:
            top = self.RULER + self.LANE * len(self.track.lanes) + 2
            if selected and start < b and end > a:
                canvas.create_rectangle(max(left, self.x_at(start)), top, min(right, self.x_at(end)), top+28,
                                        fill=colors['tint'], outline='')
            canvas.create_line(left, top+14, right, top+14, fill=colors['scroll'])
            if self.data:
                self.draw_envelope(top, top+28, colors['accent'])
            else:
                text = '音声の波形を読み込み中…' if self._load_after or self.generation is not None else '波形を表示できません'
                canvas.create_text((left+right)/2, top+14, text=text, fill=colors['muted'], font=(FONT, 9))
        color = colors['playhead']
        canvas.create_line(0, 0, 0, 0, fill=color, width=2, tags=('playhead', 'cursor_line'))
        canvas.create_polygon(0, 0, 0, 0, 0, 0, fill=color, tags=('playhead', 'cursor_tip'))
        self.draw_playhead()
        if b-a < self.duration - 1e-6:
            self.scrollbar.set(a/self.duration, b/self.duration)
            self.scrollbar.pack(fill='x')
        else:
            self.scrollbar.pack_forget()

    def hit(self, event):
        for clip, x, x2, y, bottom in reversed(self.bars):
            if y <= event.y <= bottom and x <= event.x <= x2:
                grip = min(10, (x2-x)/3)
                if event.x - x <= grip:
                    return clip, 'start'
                if x2 - event.x <= grip:
                    return clip, 'end'
                return clip, 'move'
        return None, 'seek'

    def hover(self, event):
        if self.enabled and not self.drag:
            _, mode = self.hit(event)
            self.canvas.configure(cursor={'move': 'fleur', 'seek': 'crosshair'}.get(mode, 'sb_h_double_arrow'))

    def show_error(self):
        if self.dialog.panel != 'edit':
            self.dialog.show_panel('edit')

    def press(self, event):
        if not self.enabled or self.drag or self.dialog.frame is None:
            return
        clip, mode = self.hit(event)
        if clip:
            if not self.apply_range():
                self.show_error()
                return
            # A pending text or time edit may have rebuilt or removed the bar.
            clip = self.track.clips.get(clip.index)
            if clip is None:
                return
            if self.editor.index != clip.index:
                self.editor.load(clip.index)
        self.previous_grab = self.canvas.grab_current()
        self.canvas.focus_set()
        self.canvas.grab_set()
        self.drag = dict(mode=mode, x=event.x, anchor=self.time_at(event.x), moved=False)
        if clip:
            cues = self.dialog.layout.cues if self.dialog.layout else ()
            pages = sum(c['segment_index'] == clip.index and 'segment_indices' not in c for c in cues)
            self.drag.update(clip=clip, preview=clip, limits=self.track.limits(clip), minimum=max(1, pages))
        else:
            self.playhead = self.drag['anchor']
            self.draw_playhead()

    def motion(self, event):
        drag = self.drag
        if not drag or not self.enabled:
            return
        now = self.time_at(event.x)
        if drag['mode'] == 'seek':
            self.playhead = now
            self.draw_playhead()
            return
        if not drag['moved'] and abs(event.x-drag['x']) < 2:
            return
        drag['moved'] = True
        delta = round((now-drag['anchor'])*100)
        a, b = dragged_interval(drag['clip'], drag['mode'], delta, drag['limits'], drag['minimum'])
        if (a, b) != (drag['preview'].start, drag['preview'].end):
            drag['preview'] = replace(drag['clip'], start=a, end=b)
            self.draw()

    def release(self, event):
        if not self.drag:
            return
        self.motion(event)
        drag, self.drag = self.drag, None
        self.ungrab()
        if drag['mode'] == 'seek' or not drag['moved']:
            if drag['mode'] != 'seek' and self.dialog.panel != 'edit':
                self.dialog.show_panel('edit')
            self.seek(self.time_at(event.x))
            return
        clip = drag['preview']
        if clip == drag['clip']:
            self.dialog.status.set('前後の字幕や映像の端まで移動できます。隙間がない場合は先にバーの端を短くしてください。')
            self.draw()
            return
        # Keep mouse motion cheap. One release is one validated edit and one undo.
        self.start_var.set(f'{clip.start/100:.2f}')
        self.end_var.set(f'{clip.end/100:.2f}')
        if not self.apply_range():
            self.start_var.set(self.editor.loaded[0])
            self.end_var.set(self.editor.loaded[1])
            self.draw()
            self.show_error()
            return
        if not self.dialog.want_playing and not self.dialog.resume_after_seek:
            position = max(clip.start, clip.end-5) if drag['mode'] == 'end' else clip.start
            self.seek(position/100)

    def cancel_drag(self, restore=True):
        if self.drag:
            self.drag = None
            self.ungrab()
            if restore and not self.closed:
                self.playhead = self.dialog.target_time
                self.draw()
        return 'break'

    def undo(self, event=None):
        return self.restore(False)

    def redo(self, event=None):
        return self.restore(True)

    def restore(self, redo):
        if self.drag:
            return self.cancel_drag()
        if self.enabled and self.editor.restore(redo):
            if not self.dialog.want_playing and self.editor.index in self.track.clips:
                clip = self.track.clips[self.editor.index]
                self.seek((clip.start+clip.end)/200)
        return 'break'
