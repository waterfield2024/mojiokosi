"""Check the actual Windows icons and Shell metadata without showing test windows."""
from ctypes import wintypes as w
import os
import tkinter as tk
import unittest
from unittest.mock import patch

from whisper_local.paths import ROOT
from whisper_local.system import windows_shell as shell
from whisper_local.ui import window_settings as windows


@unittest.skipUnless(os.name == 'nt', 'Windows taskbar')
class TaskbarIcons(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        with patch.object(windows, 'load_settings', return_value={'windows': {}}):
            self.settings = windows.WindowSettings(self.root)

    def check_icon(self, window):
        hwnd = windows.handle(window)
        get = windows.native('SendMessageW', w.HICON, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        for size in (0, 1):  # WM_GETICON: ICON_SMALL, ICON_BIG
            self.assertTrue(get(hwnd, 0x007F, size, 0))
        with shell.app_properties(hwnd=hwnd) as store:
            self.assertEqual(store.get(shell.MODEL_ID), shell.APP_ID)
            self.assertEqual(store.get(shell.RELAUNCH_ICON), f'{ROOT / "resources/whisper.ico"},0')
            self.assertEqual(store.get(shell.RELAUNCH_NAME), 'Whisper文字起こし')
            self.assertTrue(store.get(shell.RELAUNCH_COMMAND).endswith(f' -X utf8 "{ROOT / "app.py"}"'))

    def test_main_window_and_independent_history_share_taskbar_icon(self):
        self.check_icon(self.root)
        panel = tk.Toplevel(self.root)
        panel.withdraw()
        with patch.object(windows, 'restore'), patch.object(windows, 'snapshot'):
            self.settings.attach(panel, 'history')
        self.check_icon(panel)
        panel.destroy()
        self.check_icon(self.root)

    def test_dialog_uses_owner_instead_of_creating_a_taskbar_entry(self):
        dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.transient(self.root)
        windows.set_taskbar_icon(dialog)
        with shell.app_properties(hwnd=windows.handle(dialog)) as store:
            self.assertIsNone(store.get(shell.MODEL_ID))

    def test_shell_unavailable_does_not_prevent_startup(self):
        with patch.object(shell, 'app_properties', side_effect=OSError('unavailable')):
            with patch.object(self.root, 'iconbitmap', wraps=self.root.iconbitmap) as icon:
                windows.set_taskbar_icon(self.root)
                icon.assert_any_call(default=str(ROOT / 'resources/whisper.ico'))
                icon.assert_any_call(str(ROOT / 'resources/whisper.ico'))
