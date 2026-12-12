"""Layout of the live settings window. Bind widgets to the existing application state."""
import tkinter as tk
from tkinter import font as tkfont, ttk

from whisper_local.system.platform_support import IS_MAC, ROOT
from whisper_local.recognition.recognition_models import LIVE_MODELS, model_hint
from whisper_local.recognition.speech_preferences import LABELS as SPEECH_LABELS
from whisper_local.ui.ui_theme import palette, window_heading
from whisper_local.live.utterance_audio import MODES as SEGMENTATION_MODES, PAUSE_CHOICES, MAX_CHOICES


def build_live_settings(app, win):
    win.withdraw()
    win.title("PC音声のリアルタイム文字起こし")
    win.geometry("840x820")
    win.minsize(760, 780)
    win.transient(app.root)
    window_heading(win, "PC音声のリアルタイム文字起こし")
    shell = ttk.Frame(win, padding=(12, 10), style='App.TFrame')
    shell.pack(fill='both', expand=True)
    actions = ttk.Frame(shell)
    actions.pack(side='bottom', fill='x', pady=(8, 0))
    body = ttk.Frame(shell)
    body.pack(fill='both', expand=True)
    canvas = app.live_settings_canvas = tk.Canvas(body, highlightthickness=0, background=palette(win)['page'])
    scroll = ttk.Scrollbar(body, orient='vertical', command=canvas.yview)
    scroll.pack(side='right', fill='y')
    canvas.configure(yscrollcommand=scroll.set)
    canvas.pack(side='left', fill='both', expand=True)
    canvas._whisper_refresh_tags = lambda: canvas.configure(background=palette(win)['page'])
    sections = ttk.Frame(canvas, style='App.TFrame')
    content = canvas.create_window(0, 0, window=sections, anchor='nw')
    sections.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox('all')))
    canvas.bind('<Configure>', lambda e: canvas.itemconfigure(content, width=e.width))

    def scroll_settings(event):
        if event.widget.winfo_class() not in {'TCombobox', 'Text'} and canvas.yview() != (0., 1.):
            canvas.yview_scroll(-int(event.delta if IS_MAC else event.delta/120), 'units')
    win.bind('<MouseWheel>', scroll_settings, add='+')

    def section(title):
        panel = ttk.Frame(sections, style='Card.TFrame', padding=(14, 10))
        panel.pack(fill='x', pady=(0, 8))
        ttk.Label(panel, text=title, style='Section.TLabel').pack(anchor='w', pady=(0, 6))
        return panel

    capture = section("音声の取り込みと録画")
    _capture_settings(app, capture)
    _recognition_settings(app, section("音声認識"))
    _subtitle_settings(app, section("動画に重ねる字幕"))
    _correction_settings(app, section("話者と文章の補正"))
    _capture_status(app, capture)
    _buttons(app, win, actions)


def _capture_settings(app, capture):
    ttk.Label(capture, text="保存する内容").pack(anchor="w")
    recording = ttk.Frame(capture)
    recording.pack(fill="x", pady=(4, 10))
    app.live_record_buttons = []
    for label, value in (("録音のみ", "audio"), ("画面全体を録画", "screen"),
                         ("ウィンドウを録画", "window"), ("Chromeタブを録画", "tab")):
        button = ttk.Radiobutton(recording, text=label, variable=app.live_capture_mode,
                                 value=value, style='Source.TRadiobutton')
        app.live_record_buttons.append(button)

    def arrange(event):
        columns = 4 if sum(b.winfo_reqwidth() + 8 for b in app.live_record_buttons) <= event.width else 2
        for index, button in enumerate(app.live_record_buttons):
            button.grid(row=index // columns, column=index % columns, padx=(0, 8), pady=2, sticky="ew")

    recording.bind("<Configure>", arrange)
    devices = app.live_device_panel = ttk.Frame(capture)
    ttk.Label(devices, style="Sub.TLabel", text=("BlackHole 2chを選び、Macの音声出力を複数出力装置にします。マイクは使いません。" if IS_MAC else "選んだスピーカー／ヘッドホンの音声を取り込みます。マイクは使いません。")).pack(anchor="w", pady=(0, 8))
    ttk.Label(devices, text=("取り込む音声（BlackHole）" if IS_MAC else "動画の音声を再生している出力先")).pack(anchor="w")
    row = ttk.Frame(devices)
    row.pack(fill="x", pady=(4, 12))
    app.live_devices_combo = ttk.Combobox(row, textvariable=app.live_device_name, state="readonly")
    app.live_devices_combo.pack(side="left", fill="x", expand=True)
    app.live_devices_combo.bind("<<ComboboxSelected>>", app.choose_live_audio_device)
    app.live_refresh = ttk.Button(row, text="一覧を更新", command=app.refresh_live_devices)
    app.live_refresh.pack(side="left", padx=(8, 0))
    if IS_MAC:
        from whisper_local.system.platform_support import open_path
        ttk.Button(devices, text='Macの音声設定手順を開く', command=lambda: open_path(ROOT/'docs/Mac.md')).pack(anchor='w', pady=(0, 8))
    targets = app.live_target_panel = ttk.Frame(capture)
    ttk.Label(targets, text="録画する対象").pack(side="left", padx=(0, 8))
    app.live_screen_combo = ttk.Combobox(targets, textvariable=app.live_screen_name, width=27, state="disabled")
    app.live_screen_combo.pack(side="left", fill="x", expand=True)
    app.live_screen_combo.bind("<<ComboboxSelected>>", app.choose_live_recording_target)
    app.live_screen_refresh = ttk.Button(targets, text="一覧を更新", command=app.refresh_live_screens)
    app.live_screen_refresh.pack(side="left", padx=(8, 0))
    record_hint = app.live_record_hint = ttk.Label(capture, textvariable=app.live_record_status, style="Sub.TLabel", wraplength=720)
    record_hint.pack(anchor="w", fill="x", pady=(0, 6))
    record_hint.bind("<Configure>", lambda e: record_hint.configure(wraplength=max(300, e.width)))


def _recognition_settings(app, frame):
    row = ttk.Frame(frame)
    row.pack(fill="x", pady=(0, 8))
    ttk.Label(row, text="認識モデル").pack(side="left")
    app.live_model_combo = ttk.Combobox(row, textvariable=app.live_model,
                                         values=list(LIVE_MODELS), state="readonly", width=24)
    app.live_model_combo.pack(side="left", padx=(8, 18))
    ttk.Label(row, textvariable=app.live_interval_label).pack(side="left")
    from whisper_local.live.recording_settings import CHUNK_SECONDS
    app.live_chunk_combo = ttk.Combobox(row, textvariable=app.live_chunk, values=[str(n) for n in CHUNK_SECONDS],
                                         state="readonly", width=4)
    app.live_chunk_combo.pack(side="left", padx=6)
    ttk.Label(row, text="秒").pack(side="left")
    app.live_model_message = tk.StringVar(value=model_hint(LIVE_MODELS[app.live_model.get()]))
    ttk.Label(frame,textvariable=app.live_model_message,style="Sub.TLabel",wraplength=650).pack(anchor="w",pady=(0,8))
    app.live_model_combo.bind("<<ComboboxSelected>>",lambda event:app.live_model_message.set(model_hint(LIVE_MODELS[app.live_model.get()])),add="+")
    row = ttk.Frame(frame)
    row.pack(fill='x', pady=(0,3))
    ttk.Label(row,text='音声の区切り方').pack(side='left',padx=(0,8))
    app.live_segmentation_combo = ttk.Combobox(row,textvariable=app.live_segmentation,
        values=list(SEGMENTATION_MODES),state='readonly',width=25)
    app.live_segmentation_combo.pack(side='left')
    ttk.Label(row,text='区切るまでの無音').pack(side='left',padx=(14,6))
    app.live_pause_combo = ttk.Combobox(row,textvariable=app.live_pause,
        values=[f'{n:.1f}' for n in PAUSE_CHOICES],state='readonly',width=5)
    app.live_pause_combo.pack(side='left')
    ttk.Label(row,text='秒').pack(side='left',padx=5)
    row = ttk.Frame(frame)
    row.pack(fill='x', pady=(0,3))
    ttk.Label(row,text='話し続けたときの上限').pack(side='left',padx=(0,8))
    app.live_max_utterance_combo = ttk.Combobox(row,textvariable=app.live_max_utterance,
        values=[str(n) for n in MAX_CHOICES],state='readonly',width=5)
    app.live_max_utterance_combo.pack(side='left')
    ttk.Label(row,text='秒').pack(side='left',padx=5)
    ttk.Label(row,text='長い文章は20秒・30秒に',style='Sub.TLabel').pack(side='left',padx=8)
    ttk.Label(frame,textvariable=app.live_boundary_hint,style='Sub.TLabel',wraplength=680).pack(anchor='w',pady=(0,8))
    app.live_previous_check = ttk.Checkbutton(frame, text='前の文章を参考に認識する（Whisper）', variable=app.live_previous_text)
    app.live_previous_check.pack(anchor='w')
    ttk.Label(frame, text='直近2つの発言を参考にします。6秒以上の無音でリセット／開始前に変更可',
              style='Sub.TLabel', wraplength=650).pack(anchor='w', pady=(0, 8))
    noise_row = ttk.Frame(frame)
    noise_row.pack(fill='x', pady=(0, 3))
    app.live_noise_check = ttk.Checkbutton(noise_row, text='Nemotronでノイズ除去（認識用のみ）', variable=app.live_noise)
    app.live_noise_check.pack(side='left')
    if IS_MAC: app.live_noise_check.configure(state='disabled', text='Nemotronノイズ除去（NVIDIA専用・Mac非対応）')
    ttk.Label(noise_row, text='元の録音を保持／録音中も切り替え可', style='Sub.TLabel').pack(side='left', padx=8)
    noise_hint = ttk.Label(frame, textvariable=app.live_noise_message, style='Sub.TLabel', wraplength=680)
    noise_hint.pack(anchor='w', fill='x', pady=(0, 6))
    noise_hint.bind('<Configure>', lambda e: noise_hint.configure(wraplength=max(200, e.width)))
    speech_row = ttk.Frame(frame)
    speech_row.pack(fill='x', pady=(2, 3))
    ttk.Label(speech_row, text='無音判定の感度').pack(side='left', padx=(0, 8))
    app.live_sensitivity_combo = ttk.Combobox(speech_row, textvariable=app.live_sensitivity,
                                              values=list(SPEECH_LABELS), state='readonly', width=28)
    app.live_sensitivity_combo.pack(side='left')
    ttk.Label(speech_row, text='録音中も変更可', style='Sub.TLabel').pack(side='left', padx=8)
    speech_hint = ttk.Label(frame, textvariable=app.live_speech_message, style='Sub.TLabel', wraplength=680)
    speech_hint.pack(fill='x', pady=(0, 8))
    speech_hint.bind('<Configure>', lambda e: speech_hint.configure(wraplength=max(200, e.width)))


def _subtitle_settings(app, subtitle):
    row = ttk.Frame(subtitle)
    row.pack(fill="x")
    app.live_show_check = ttk.Checkbutton(row, text="字幕を表示", variable=app.live_show, command=app.toggle_overlay)
    app.live_show_check.pack(side="left")
    app.live_lock_check = ttk.Checkbutton(row, text="位置を固定（動画をクリック可能）", variable=app.live_lock,
                                          command=app.lock_overlay)
    app.live_lock_check.pack(side="left", padx=12)
    history = ttk.Frame(subtitle)
    history.pack(fill="x", pady=(6, 0))
    ttk.Checkbutton(history, text="画面端に文字起こし履歴を表示", variable=app.history_visible,
                    command=app.toggle_history).pack(side="left")
    ttk.Button(history, text="履歴・検索を開く", command=app.open_history).pack(side="left", padx=12)
    row = ttk.Frame(subtitle)
    row.pack(fill="x", pady=8)
    ttk.Button(row, text="位置を調整・プレビュー", command=app.preview_overlay).pack(side="left")
    ttk.Label(row, text="文字サイズ").pack(side="left", padx=(18, 5))
    size = ttk.Combobox(row, textvariable=app.live_font, values=[22, 26, 32, 40, 48], width=4, state="readonly")
    size.pack(side="left")
    size.bind("<<ComboboxSelected>>", lambda e: app.resize_overlay())
    ttk.Label(row, text="長さ").pack(side="left", padx=(12, 5))
    width = ttk.Combobox(row, textvariable=app.live_width, values=[480, 720, 900, 1100, 1400, 1800], width=6, state="readonly")
    width.pack(side="left")
    width.bind("<<ComboboxSelected>>", lambda e: app.resize_overlay())
    row = ttk.Frame(subtitle)
    row.pack(fill="x")
    ttk.Label(row, text="字幕の向き").pack(side="left", padx=(0, 6))
    app.live_direction_combo = ttk.Combobox(row, textvariable=app.caption_direction, values=["横書き", "縦書き"], width=7, state="readonly")
    app.live_direction_combo.pack(side="left")
    ttk.Label(row, text="位置").pack(side="left", padx=(10, 6))
    app.live_position_combo = ttk.Combobox(row, textvariable=app.caption_position, width=6, state="readonly")
    app.live_position_combo.pack(side="left")
    app.sync_caption_position_controls()
    ttk.Label(row, textvariable=app.live_overlay_hint).pack(side="left", padx=10)


def _correction_settings(app, post):
    app.live_post_controls = []
    for label, variable in [("リアルタイムで話者を自動判別", app.live_diarize),
                            ('重なった2人の声を後から分離・補正する（話者判別ON時）', app.live_overlap),
                            ("直近の文章を整理する（内容を保ち、区切り・句読点を調整）", app.live_organize),
                            ("字幕の誤変換を文脈で自動修正（字幕を先に表示）", app.live_correct),
                            ("停止後に文脈AI校正（修正前後を確認できます）", app.live_context)]:
        control = ttk.Checkbutton(post, text=label, variable=variable)
        control.pack(anchor="w", pady=(8, 0))
        app.live_post_controls.append(control)
    ttk.Label(post, textvariable=app.live_context_message, style="Sub.TLabel").pack(anchor="w", pady=(5, 0))
    ttk.Label(post, text='整理前後はメイン画面の「文脈AI校正」で確認・取り消しできます。', style='Sub.TLabel').pack(anchor='w')
    ttk.Label(post, text="「話者の名前を設定」で名前を付けられます。判別が難しい発言は「？」を表示します。",
              style="Sub.TLabel").pack(anchor="w", pady=(8, 8))
    speaker_row = ttk.Frame(post)
    speaker_row.pack(fill="x", pady=(0, 8))
    app.live_names_button = ttk.Button(speaker_row, text="話者の名前を設定", command=app.manage_speakers)
    app.live_names_button.pack(side="left")
    ttk.Label(speaker_row, text="誤判定はメイン画面の行を選び「この行の話者」で修正できます。").pack(side="left", padx=8)


def _capture_status(app, capture):
    meter = ttk.Frame(capture)
    meter.pack(fill="x")
    ttk.Label(meter, text="音量").pack(side="left")
    ttk.Progressbar(meter, variable=app.live_level, maximum=100).pack(side="left", fill="x", expand=True, padx=8)
    status_font = tkfont.Font(font=ttk.Style(app.root).lookup("TLabel", "font"))
    status_area = ttk.Frame(capture, height=status_font.metrics("linespace") * 3)
    status_area.pack(fill="x", pady=(8, 8))
    status_area.pack_propagate(False)
    status_label = ttk.Label(status_area, textvariable=app.live_message, wraplength=640)
    status_label.pack(fill="x", anchor="w")
    status_area.bind("<Configure>", lambda e: status_label.configure(wraplength=max(300, e.width)))


def _buttons(app, win, row):
    app.live_start_button = ttk.Button(row, text="リアルタイム開始", style="Accent.TButton", command=app.start_live)
    app.live_start_button.pack(side="left")
    app.live_stop_button = ttk.Button(row, text="停止して保存", command=app.cancel)
    app.live_stop_button.pack(side="left", padx=10)
    ttk.Label(row, textvariable=app.live_hotkey_hint, style="Sub.TLabel").pack(side="left", padx=5)
    close_window = lambda: app.window_settings.hide("realtime")
    ttk.Button(row, text="設定画面を閉じる", command=close_window).pack(side="right")
    win.protocol("WM_DELETE_WINDOW", close_window)
