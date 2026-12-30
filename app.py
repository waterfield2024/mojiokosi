"""Launch the desktop app. Recovery must work even if a package is missing."""
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox

ROOT = Path(__file__).resolve().parent
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

# Hold the installation lock before importing modules that an update can replace.
# A power loss during replacement is recovered before settings or models are read.
_installation_session = None
if __name__ == '__main__':
    import atexit
    from app_update import installation_lock, recover_pending
    try:
        _installation_session = installation_lock(ROOT)
        _installation_session.__enter__()
        atexit.register(_installation_session.__exit__, None, None, None)
        recover_pending(ROOT)
        if os.name == 'nt':
            from whisper_local.setup.setup_local import read_state
            if read_state().get('device') == 'cpu':
                os.environ['CUDA_VISIBLE_DEVICES'] = '-1'
        elif sys.platform == 'darwin':
            if '--mac-app' in sys.argv and '--prepared' not in sys.argv:
                # A click in the Dock starts here, with no setup.command parent.
                from whisper_local.setup.setup_mac import main as setup_mac
                setup_mac(['--ensure'])
            elif '--mac-app' not in sys.argv and '--smoke-test' not in sys.argv:
                from whisper_local.setup.mac_launcher import enter_bundle
                enter_bundle(ROOT)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        messagebox.showerror('Whisperを起動できません', str(exc))
        raise SystemExit(1)

from whisper_local.ui.main_window import App


def main():
    if os.name == "nt":
        from whisper_local.system.windows_shell import APP_ID
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    root.withdraw()
    from whisper_local.storage.data_storage import application_session
    from whisper_local.storage.user_data import data_root
    app = None
    try:
        with application_session(data_root()):
            app = App(root)
            if os.name == 'nt' and '--smoke-test' not in sys.argv:
                # Even previous versions of the updater restart the new app.py
                # directly, without going through start.cmd.
                from whisper_local.setup.windows_shortcuts import ensure_shortcuts
                ensure_shortcuts(ROOT, updated_only=True)
            elif sys.platform == 'darwin' and '--prepared' in sys.argv and '--smoke-test' not in sys.argv:
                # The updater has now committed installed.json. Its earlier
                # setup --ensure ran while the update could still be rolled back.
                from whisper_local.setup.mac_launcher import ensure_shortcuts
                ensure_shortcuts(ROOT)
            from whisper_local.live.live_shortcut import LiveShortcut
            app.live_shortcut = LiveShortcut(app)
            if "--smoke-test" in sys.argv:
                root.after(800, root.destroy)
            root.mainloop()
    except (OSError, ValueError) as exc:
        messagebox.showerror("保存データを読み込めません", f"{exc}\n\n元のデータはそのまま残しています。保存先を確認して起動し直してください。", parent=root)
        root.destroy()
        raise SystemExit(1)
    if _installation_session:
        _installation_session.__exit__(None, None, None)
        atexit.unregister(_installation_session.__exit__)
    if app and getattr(app, '_pending_app_update', None):
        from app_update import launch_helper
        try:
            launch_helper(ROOT, app._pending_app_update)
        except (OSError, ValueError) as exc:
            messagebox.showerror('更新を開始できません', f'プログラムと保存データは変更していません。\n{exc}\nstart.cmdで起動して更新を再試行してください。')
    elif app and getattr(app, '_restart_after_restore', False):
        python = Path(sys.executable).with_name('pythonw.exe')
        try:
            subprocess.Popen([str(python if python.is_file() else Path(sys.executable)), '-X', 'utf8', str(ROOT / 'app.py')],
                             cwd=ROOT, env=os.environ.copy(), creationflags=NO_WINDOW)
        except OSError:
            messagebox.showerror('復元しました', 'データは復元済みです。start.command（Windowsはstart.cmd）から起動してください。')


if __name__ == "__main__":
    main()
