"""Manual Desktop and Dock shortcuts for the Mac microphone launcher."""
import subprocess
from tkinter import messagebox

from whisper_local.paths import ROOT
from whisper_local.setup import mac_desktop
from whisper_local.setup.mac_dock import ensure_dock
from whisper_local.setup.mac_launcher import NAME, ensure_launcher


def recreate_desktop_shortcut(app):
    title = 'デスクトップのショートカット'
    try:
        bundle = ensure_launcher(ROOT)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        messagebox.showerror(title, '起動用アプリを準備できませんでした。\n'
                             f'Whisperのフォルダで start.command をもう一度実行してください。\n\n{exc}',
                             parent=app.root)
        return

    try:
        # A manual request must work even when this version's automatic
        # registration was already completed. It never changes Dock settings.
        desktop = mac_desktop.desktop_directory()
        if mac_desktop.create_alias(bundle, desktop):
            status = f'デスクトップに「{NAME}」のショートカットを作成しました。'
        elif mac_desktop.points_to_launcher(bundle, desktop):
            status = f'デスクトップに「{NAME}」のショートカットがすでにあります。'
        else:
            messagebox.showwarning(title, f'デスクトップに「{NAME}」と同名の項目があるため、'
                                   '上書きしませんでした。\n名前を確認してから、もう一度お試しください。',
                                   parent=app.root)
            return
    except PermissionError:
        messagebox.showerror(title, 'デスクトップに書き込めません。\n'
                             'Macでデスクトップへのアクセスを許可してから、もう一度お試しください。',
                             parent=app.root)
        return
    except (OSError, ValueError, ImportError) as exc:
        messagebox.showerror(title, f'ショートカットを作成できませんでした。\n\n{exc}', parent=app.root)
        return
    messagebox.showinfo(title, status + '\nマイクのアイコンをダブルクリックすると起動できます。', parent=app.root)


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
