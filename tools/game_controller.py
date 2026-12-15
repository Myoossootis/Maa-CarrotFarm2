"""Maa FramePool for one existing game window. No Maa input backend."""

import ctypes
from ctypes import wintypes

from maa.controller import Win32Controller as _NativeController
from maa.define import MaaWin32InputMethodEnum, MaaWin32ScreencapMethodEnum

if __package__:
    from .game_launcher import require_open
else:
    from game_launcher import require_open


def _owner(hwnd):
    get_owner = ctypes.WinDLL('user32', use_last_error=True).GetWindowThreadProcessId
    get_owner.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    get_owner.restype = wintypes.DWORD
    pid = wintypes.DWORD()
    thread = get_owner(hwnd, ctypes.byref(pid))
    if not thread or not pid.value:
        raise RuntimeError('无法确认游戏窗口所属进程，未继续操作')
    return pid.value, thread


class _CheckedJob:
    """Expose a completed Maa job only if it still belongs to the same window."""

    def __init__(self, job, verify):
        self.job = job
        self.verify = verify

    def wait(self):
        result = self.job.wait()
        self.verify()
        return result


class Win32Controller(_NativeController):
    """Keep Maa's controller handle for recognition, with capture as its only device operation."""

    # Even rejected arguments may be followed by the native base destructor.
    _handle = None

    def __init__(self, *, hWnd):
        if not hWnd or require_open() != hWnd:
            raise RuntimeError('连接前游戏窗口已变化，未创建控制器')
        self._expected_window = hWnd
        self._expected_owner = _owner(hWnd)
        super().__init__(hWnd=hWnd, screencap_method=MaaWin32ScreencapMethodEnum.FramePool,
                         mouse_method=MaaWin32InputMethodEnum.Null, keyboard_method=MaaWin32InputMethodEnum.Null)

    def require_bound_window(self):
        hwnd = require_open()
        if self._expected_window != hwnd or _owner(hwnd) != self._expected_owner:
            raise RuntimeError('游戏窗口或所属进程已变化，丢弃画面并停止操作')
        return hwnd

    def post_connection(self):
        self.require_bound_window()
        return _CheckedJob(super().post_connection(), self.require_bound_window)

    def post_screencap(self):
        self.require_bound_window()
        return _CheckedJob(super().post_screencap(), self.require_bound_window)
