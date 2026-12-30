"""Retry Dock registration and offer Finder if automatic pinning is unavailable."""
import subprocess
from tkinter import messagebox

from whisper_local.paths import ROOT
from whisper_local.setup.mac_dock import ensure_dock
from whisper_local.setup.mac_launcher import NAME, ensure_launcher


def show_launcher(app):
    try:
        bundle = ensure_launcher(ROOT)
        if ensure_dock(ROOT, force=True):
            messagebox.showinfo('Dockに追加', f'「{NAME}」はDockに登録されています。\n'
                                '次回からマイクのアイコンで起動できます。', parent=app.root)
            return
        messagebox.showinfo(
            'Dockに追加',
            '自動で追加できませんでした。手動で追加できます。\n'
            f'「OK」を押すと、Finderで「{NAME}.app」が選択されます。\n\n'
            '選択されたマイクのアイコンを、Dockでアプリが並んでいる場所にドラッグしてください。\n'
            '次回からはそのアイコンをクリックして起動できます。\n\n'
            'アプリ本体は今のフォルダに置いたままにしてください。',
            parent=app.root)
        subprocess.run(['/usr/bin/open', '-R', str(bundle)], check=True, timeout=15)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        messagebox.showerror('Dock用アプリを表示できません',
                             f'Whisperのフォルダで start.command をもう一度実行してください。\n\n{exc}',
                             parent=app.root)
