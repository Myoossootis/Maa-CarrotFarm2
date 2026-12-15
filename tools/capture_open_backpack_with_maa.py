"""Open the backpack through Maa Win32 and save a standardized screenshot."""

from __future__ import annotations

from pathlib import Path
import time

import cv2

if __package__:
    from .game_controller import Win32Controller
    from .game_launcher import require_open as find_window
else:
    from game_controller import Win32Controller
    from game_launcher import require_open as find_window
from maa_frame_normalize import post_click_normalized


OUTPUT = Path("deps/tools/ImageCropper/src/backpack_open.png")
BACKPACK_CENTER = (657, 1181)


def main() -> int:
    controller = Win32Controller(hWnd=find_window())
    try:
        controller.set_screenshot_target_short_side(720)
        if not controller.post_connection().wait().succeeded:
            raise RuntimeError("Maa Win32 connection failed")
        if not post_click_normalized(controller, *BACKPACK_CENTER).wait().succeeded:
            raise RuntimeError("Maa backpack click failed")
        time.sleep(1.2)
        capture = controller.post_screencap().wait()
        if not capture.succeeded:
            raise RuntimeError("Maa screenshot failed")
        image = capture.get()
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(OUTPUT), image):
            raise RuntimeError("failed to save backpack screenshot")
        print(f"saved {OUTPUT}: {image.shape[1]}x{image.shape[0]}")
        return 0
    finally:
        controller.__del__()
        controller._handle = None


if __name__ == "__main__":
    raise SystemExit(main())
