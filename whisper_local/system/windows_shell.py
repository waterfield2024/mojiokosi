"""Windows Shell identity shared by the running windows and their shortcuts."""
from contextlib import contextmanager
import ctypes as c
from uuid import UUID

APP_ID = 'WhisperDesktop.Local'
APP_NAME = 'Whisper文字起こし'
ICON_PATH = 'resources/whisper.ico'

# Windows SDK propkey.h: PKEY_AppUserModel_* share one property set.
_APP_MODEL = UUID('9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3').bytes_le
RELAUNCH_COMMAND = 2
RELAUNCH_ICON = 3
RELAUNCH_NAME = 4
MODEL_ID = 5
_IID_PROPERTY_STORE = UUID('886d8eeb-8cf2-4446-8d02-cdba1dbdcf99').bytes_le
_PTR = c.c_void_p
_VT_LPWSTR = 31


def invoke(interface, slot, types, *args):
    """Invoke an SDK method by its COM vtable slot, including the implicit this pointer."""
    table = c.cast(interface, c.POINTER(c.POINTER(_PTR))).contents
    method = c.WINFUNCTYPE(c.c_long, _PTR, *types)(table[slot])
    result = method(interface, *args)
    if result < 0:
        raise c.WinError(result)


class _Variant(c.Structure):
    # PROPVARIANT, with a union large enough for two pointers. Only strings and
    # VT_EMPTY are written. GetValue returns owned memory, SetValue borrows it.
    _fields_ = [('vt', c.c_ushort), ('reserved', c.c_ushort * 3),
                ('text', c.c_wchar_p), ('padding', _PTR)]


class _AppProperties:
    def __init__(self, store):
        self.store = store

    def get(self, pid):
        key = _APP_MODEL + pid.to_bytes(4, 'little')
        value = _Variant()
        try:
            invoke(self.store, 5, (_PTR, _PTR), key, c.byref(value))  # GetValue
            return value.text if value.vt == _VT_LPWSTR else None
        finally:
            c.windll.ole32.PropVariantClear(c.byref(value))

    def set(self, pid, text):
        key = _APP_MODEL + pid.to_bytes(4, 'little')
        value = _Variant(vt=_VT_LPWSTR, text=text) if text is not None else _Variant()
        invoke(self.store, 6, (_PTR, _PTR), key, c.byref(value))  # SetValue


@contextmanager
def app_properties(*, hwnd=None, link=None):
    """Open IPropertyStore on a Tk wrapper HWND or an existing IShellLinkW."""
    store = _PTR()
    if link is not None:
        invoke(link, 0, (_PTR, _PTR), _IID_PROPERTY_STORE, c.byref(store))  # QueryInterface
    else:
        get = c.OleDLL('shell32').SHGetPropertyStoreForWindow
        get.argtypes = (_PTR, _PTR, c.POINTER(_PTR))
        get(hwnd, _IID_PROPERTY_STORE, c.byref(store))
    try:
        yield _AppProperties(store)
    finally:
        invoke(store, 2, ())  # IUnknown.Release


def app_launcher(root):
    """Use the same executable and absolute arguments for shortcuts and pinned windows."""
    python = root / '.venv/Scripts/pythonw.exe'
    if not python.is_file():
        python = python.with_name('python.exe')
    return python, f'-X utf8 "{root / "app.py"}"'


def set_window_identity(hwnd, root, *, clear=False):
    """Tell Explorer which icon and launcher belong to a grouped taskbar button."""
    if clear:
        with app_properties(hwnd=hwnd) as store:
            for pid in (MODEL_ID, RELAUNCH_NAME, RELAUNCH_ICON, RELAUNCH_COMMAND):
                store.set(pid, None)
        return
    python, arguments = app_launcher(root)
    # Setting the ID notifies Explorer, so supply the other values first.
    with app_properties(hwnd=hwnd) as store:
        store.set(RELAUNCH_COMMAND, f'"{python}" {arguments}')
        store.set(RELAUNCH_ICON, f'{root / ICON_PATH},0')
        store.set(RELAUNCH_NAME, APP_NAME)
        store.set(MODEL_ID, APP_ID)
