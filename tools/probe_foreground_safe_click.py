"""Exercise Windows message transport on two private, never-shown test windows.

The probe has no game selector, launch URI or user-supplied window handle. It
drains posted messages from its own queue without dispatching them to an app.
It cannot certify foreground behavior of the actual WeChat host.
"""
import ctypes
from ctypes import wintypes as w
from contextlib import contextmanager
import json
from types import SimpleNamespace
from unittest.mock import patch

if __package__:
    from . import maa_frame_normalize as frames
else:
    import maa_frame_normalize as frames


@contextmanager
def _hidden_window(api, parent=None):
    # Built-in Static controls are local to this process. Never set WS_VISIBLE.
    create = api.CreateWindowExW
    create.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, ctypes.c_void_p]
    create.restype = w.HWND
    style = 0x40000000 if parent else 0x80000000  # WS_CHILD / WS_POPUP
    handle = create(0, 'Static', '', style, 7 if parent else 0, 11 if parent else 0,
                    720, 1358, parent, None, None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if api.IsWindowVisible(w.HWND(handle)):
            raise RuntimeError('The test window must be hidden')
        yield handle
    finally:
        if not api.DestroyWindow(w.HWND(handle)):
            raise ctypes.WinError(ctypes.get_last_error())


def _drain(api, parent, child):
    message = w.MSG()
    received = []
    while api.PeekMessageW(ctypes.byref(message), w.HWND(parent), frames._WM_MOUSEMOVE, frames._WM_LBUTTONUP, 1):
        if message.hWnd != child:
            raise RuntimeError('The parent received a mouse message')
        received.append((message.message, message.wParam, message.lParam & 65535, message.lParam >> 16 & 65535))
    return received


def verify():
    api = ctypes.WinDLL('user32', use_last_error=True)
    observe = frames._foreground_window
    with _hidden_window(api) as parent, _hidden_window(api, parent) as child:
        initial = api.GetWindowLongW(w.HWND(parent), -20)
        controller = SimpleNamespace(info={'hwnd': parent})
        samples = 0

        def observe_probe():
            # Treat all external windows alike. The user may switch apps freely.
            nonlocal samples
            samples += 1
            if observe() in (parent, child):
                raise RuntimeError('A test window became foreground')
            return -1

        def verify_restored():
            if (api.IsWindowVisible(w.HWND(parent)) or not api.IsWindowEnabled(w.HWND(parent))
                    or api.GetWindowLongW(w.HWND(parent), -20) != initial):
                raise RuntimeError('The test window was shown or its state was not restored')

        with (patch.object(frames, '_foreground_window', observe_probe),
              patch.object(frames, '_RENDER_CHILD_CLASS', 'Static'),
              patch.object(frames, '_LAST_FRAME_WH', (720, 1358)),
              patch.object(frames, '_LAST_TOP_OFFSET', 0)):
            # Verify coordinate mapping before allowing the first test message.
            if frames._render_input_target(parent, 100, 200) != (child, 93, 189):
                raise RuntimeError('Unexpected test window mapping')
            click = frames.post_click_normalized(controller, 100, 200)
            verify_restored()
            received = _drain(api, parent, child)
            expected = [(frames._WM_MOUSEMOVE, 0, 93, 189), (frames._WM_LBUTTONDOWN, 1, 93, 189),
                        (frames._WM_LBUTTONUP, 0, 93, 189)]
            if not click.succeeded or received != expected:
                raise RuntimeError('Unexpected click sequence')
            swipe = frames.post_swipe_normalized(controller, 100, 200, 100, 300, 100)
            verify_restored()
            received = _drain(api, parent, child)
            expected = expected[:2] + [(frames._WM_MOUSEMOVE, 1, 93, y) for y in (214, 239, 264, 289)]
            expected.append((frames._WM_LBUTTONUP, 0, 93, 289))
            if not swipe.succeeded or received != expected:
                raise RuntimeError('Unexpected swipe sequence')
            observe_probe()
    return dict(target='hidden_test_child', click_messages=3, swipe_messages=len(received),
                foreground_samples=samples, windows_destroyed=True)


if __name__ == '__main__':
    print(json.dumps(verify()))
