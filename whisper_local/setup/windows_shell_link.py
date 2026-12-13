"""Small Unicode Windows Shell link adapter, available before any pip packages."""
from contextlib import contextmanager
import ctypes as c
from uuid import UUID

from whisper_local.system.windows_shell import MODEL_ID, app_properties, invoke as _invoke


# Windows SDK ShObjIdl_core.h (IShellLinkW) and ObjIdl.h (IPersistFile).
# Using the wide interface keeps Japanese paths intact on non-Japanese Windows.
_CLSID_SHELL_LINK = UUID('00021401-0000-0000-c000-000000000046').bytes_le
_IID_SHELL_LINK_W = UUID('000214f9-0000-0000-c000-000000000046').bytes_le
_IID_PERSIST_FILE = UUID('0000010b-0000-0000-c000-000000000046').bytes_le
_PTR = c.c_void_p
_TEXT = c.c_wchar_p
_INT = c.c_int


class ShellLink:
    def __init__(self, link, file):
        self.link = link
        self.file = file

    def load(self, path, *, writable=False):
        # IPropertyStore.SetValue requires STGM_READWRITE on existing links.
        _invoke(self.file, 5, (_TEXT, _INT), str(path), 2 if writable else 0)

    def save(self, path):
        _invoke(self.file, 6, (_TEXT, _INT), str(path), 1)  # IPersistFile.Save

    @property
    def app_id(self):
        with app_properties(link=self.link) as props:
            return props.get(MODEL_ID)

    @app_id.setter
    def app_id(self, value):
        with app_properties(link=self.link) as props:
            props.set(MODEL_ID, value)

    def _text(self, slot, extra_types=(), *args):
        buf = c.create_unicode_buffer(32768)
        _invoke(self.link, slot, (_TEXT, _INT, *extra_types), buf, len(buf), *args)
        return buf.value

    @property
    def target(self):
        # SLGP_RAWPATH. Inspect the recorded path without resolving or launching the target.
        return self._text(3, (_PTR, _INT), None, 4)

    @property
    def description(self):
        return self._text(6)

    @property
    def directory(self):
        return self._text(8)

    @property
    def arguments(self):
        return self._text(10)

    @property
    def icon(self):
        index = _INT()
        return self._text(16, (c.POINTER(_INT),), c.byref(index)), index.value

    def set_target(self, target, description, arguments=''):
        _invoke(self.link, 20, (_TEXT,), str(target))  # SetPath
        _invoke(self.link, 7, (_TEXT,), description)
        _invoke(self.link, 11, (_TEXT,), arguments)

    def set_location(self, directory, icon):
        _invoke(self.link, 9, (_TEXT,), str(directory))
        _invoke(self.link, 17, (_TEXT, _INT), str(icon), 0)


@contextmanager
def shell_link():
    ole = c.OleDLL('ole32')
    ole.CoInitializeEx.argtypes = (_PTR, _INT)
    ole.CoCreateInstance.argtypes = (_PTR, _PTR, _INT, _PTR, c.POINTER(_PTR))
    link, file = _PTR(), _PTR()
    ole.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    try:
        ole.CoCreateInstance(_CLSID_SHELL_LINK, None, 1, _IID_SHELL_LINK_W, c.byref(link))
        _invoke(link, 0, (_PTR, c.POINTER(_PTR)), _IID_PERSIST_FILE, c.byref(file))
        yield ShellLink(link, file)
    finally:
        if file:
            _invoke(file, 2, ())  # IUnknown.Release
        if link:
            _invoke(link, 2, ())
        uninitialize = c.windll.ole32.CoUninitialize
        uninitialize.restype = None
        uninitialize()
