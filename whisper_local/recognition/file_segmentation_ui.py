"""Conversation-boundary controls for YouTube and local media files."""
import tkinter as tk
from tkinter import ttk

from whisper_local.recognition.file_segmentation import (MODES, INTERVALS, PAUSE_CHOICES, MAX_CHOICES,
                               load_settings, save_settings, preferences)


class FileSegmentationControls:
    def build_file_segmentation(self, parent):
        try:
            saved = load_settings()
        except (OSError, ValueError) as exc:
            saved = preferences()
            self.stage = f'動画の会話区切り設定を読み込めませんでした：{exc}'
        self.file_segmentation = tk.StringVar(value=next(k for k, v in MODES.items() if v == saved['mode']))
        self.file_interval = tk.StringVar(value=str(saved['interval_seconds']))
        self.file_pause = tk.StringVar(value=f"{saved['pause_seconds']:.1f}")
        self.file_limit = tk.StringVar(value=str(saved['max_utterance_seconds']))
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=(8, 0))
        ttk.Label(row, text='会話の区切り').pack(side='left', padx=(0, 8))
        self.file_segmentation_combo = ttk.Combobox(row, textvariable=self.file_segmentation,
            values=list(MODES), state='readonly', width=21)
        self.file_segmentation_combo.pack(side='left')
        self.file_pause_frame = ttk.Frame(row)
        ttk.Label(self.file_pause_frame, text='区切るまでの無音').pack(side='left', padx=(12, 6))
        self.file_pause_combo = ttk.Combobox(self.file_pause_frame, textvariable=self.file_pause,
            values=[f'{n:.1f}' for n in PAUSE_CHOICES], state='readonly', width=4)
        self.file_pause_combo.pack(side='left')
        ttk.Label(self.file_pause_frame, text='秒　発言の上限').pack(side='left', padx=6)
        self.file_limit_combo = ttk.Combobox(self.file_pause_frame, textvariable=self.file_limit,
            values=[str(n) for n in MAX_CHOICES], state='readonly', width=4)
        self.file_limit_combo.pack(side='left')
        ttk.Label(self.file_pause_frame, text='秒').pack(side='left', padx=6)
        self.file_interval_frame = ttk.Frame(row)
        ttk.Label(self.file_interval_frame, text='音声を区切る間隔').pack(side='left', padx=(12, 6))
        self.file_interval_combo = ttk.Combobox(self.file_interval_frame, textvariable=self.file_interval,
            values=[str(n) for n in INTERVALS], state='readonly', width=4)
        self.file_interval_combo.pack(side='left')
        ttk.Label(self.file_interval_frame, text='秒').pack(side='left', padx=6)
        self.file_boundary_hint = tk.StringVar()
        hint = self.file_boundary_hint_label = ttk.Label(parent, textvariable=self.file_boundary_hint, style='Sub.TLabel', wraplength=800)
        hint.bind('<Configure>', lambda e: hint.configure(wraplength=max(200, e.width - 8)))
        self.update_file_segmentation_controls()
        for value in (self.file_segmentation, self.file_interval, self.file_pause, self.file_limit):
            value.trace_add('write', self.change_file_segmentation)

    def file_segmentation_settings(self):
        return preferences({'mode': MODES[self.file_segmentation.get()],
                            'interval_seconds': int(self.file_interval.get()),
                            'pause_seconds': float(self.file_pause.get()),
                            'max_utterance_seconds': int(self.file_limit.get())})

    def update_file_segmentation_controls(self):
        if not hasattr(self, 'file_segmentation_combo'):
            return
        utterance = MODES[self.file_segmentation.get()] == 'utterance'
        self.file_pause_frame.pack_forget()
        self.file_interval_frame.pack_forget()
        (self.file_pause_frame if utterance else self.file_interval_frame).pack(side='left')
        self.file_boundary_hint_label.pack_forget()
        for widget in (self.file_segmentation_combo, self.file_interval_combo, self.file_pause_combo, self.file_limit_combo):
            widget.configure(state='disabled' if self.proc else 'readonly')

    def change_file_segmentation(self, *args):
        try:
            save_settings(self.file_segmentation_settings())
            self.update_file_segmentation_controls()
        except (OSError, ValueError, KeyError) as exc:
            self.file_boundary_hint.set(f'会話の区切り設定を保存できませんでした：{exc}')
            self.file_boundary_hint_label.pack(fill='x', pady=(3, 0))
