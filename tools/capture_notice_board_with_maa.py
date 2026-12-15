"""Enter the restaurant, capture and click its notice board using Maa background input."""

from __future__ import annotations

from pathlib import Path
import shutil
import time

import cv2

if __package__:
    from .game_controller import Win32Controller
    from .game_launcher import require_open as find_window
else:
    from game_controller import Win32Controller
    from game_launcher import require_open as find_window
from maa.resource import Resource
from maa.tasker import Tasker
from maa_frame_normalize import post_click_normalized


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / ".tmp/notice_board_capture"
BOARD_CENTER = (545, 969)


def capture(controller: Win32Controller, name: str):
    job = controller.post_screencap().wait()
    if not job.succeeded:
        raise RuntimeError("Maa screenshot failed")
    image = job.get()
    if not cv2.imwrite(str(OUTPUT / f"{name}.png"), image):
        raise RuntimeError(f"failed to save {name}")
    return image


def main() -> int:
    shutil.rmtree(OUTPUT, ignore_errors=True)
    OUTPUT.mkdir(parents=True)
    controller = Win32Controller(hWnd=find_window())
    resource = Resource()
    tasker = Tasker()
    try:
        controller.set_screenshot_target_short_side(720)
        controller.post_connection().wait()
    # patched below
        resource.post_bundle(ROOT / "assets/resource").wait()
        tasker.bind(resource, controller)
        raise RuntimeError("native pipeline Click blocked for FG safety; use tools that call post_click_normalized / order_template_click")
        time.sleep(0.5)
        capture(controller, "restaurant")
        if not post_click_normalized(controller, *BOARD_CENTER).wait().succeeded:
            raise RuntimeError("notice board click failed")
        time.sleep(0.8)
        capture(controller, "notice_open")
        return 0
    finally:
        tasker.clear_cache()
        for value in (tasker, resource, controller):
            destructor = getattr(value, "__del__", None)
            if callable(destructor):
                destructor()
            if hasattr(value, "_handle"):
                value._handle = None


if __name__ == "__main__":
    raise SystemExit(main())
