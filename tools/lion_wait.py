"""Resumable, cancellable waiting for Lion actions. Timers never authorize input."""
from datetime import datetime
import math
import time

from tools import decoded_runtime as decoded
from tools.task_control import check_cancelled


def send_once(record, actions, save, send):
    """An intent can be withdrawn only when the one input never reached Windows."""
    from tools.maa_frame_normalize import BackgroundInputBlocked
    if not actions or actions[-1].get('status') != 'intent':
        raise decoded.DecodeError('操作意图尚未保存，禁止输入')
    entry = actions[-1]
    try:
        return send()
    except BackgroundInputBlocked:
        # A second click in a rare-card dialog has its own checkpoint. The
        # first click was already sent, so it must still be reconciled.
        if actions[-1] is entry and not entry.get('confirmation'):
            actions.pop()
            save(record)
        raise


def read_fresh(read):
    """Retry only transient reads, including a sample already too old on arrival. Never wrap a write, navigation or OCR."""
    for delay in (2, 5, 10, None):
        check_cancelled()
        try:
            return read()
        except decoded.TransientDecodeError:
            if delay is None:
                raise
            print(f'[狮王] 本次读取超时或快照过期，{delay}秒后重新读取，不重发游戏操作。', flush=True)
            time.sleep(delay)


def checkpoint(record, save, reason, seconds, *, deadline=None, sleep=None, detail=''):
    """Keep one wait checkpoint per receipt and use fresh state after waking."""
    check_cancelled()
    now = time.time()
    if deadline is None:
        deadline = record['binding']['deadlineUnix']
    if (type(deadline) not in (int, float) or type(seconds) not in (int, float)
            or not math.isfinite(deadline) or not math.isfinite(seconds)
            or seconds <= 0 or deadline <= now):
        raise decoded.DecodeError('等待时间无效或已到截止时间')
    previous = record.get('wait') or {}
    same = previous.get('reason') == reason and previous.get('detail') == detail
    wake = min(now + seconds, deadline)
    announce = not same or now - previous.get('announcedUnix', 0) >= 300
    record['wait'] = dict(reason=reason, detail=detail, startedUnix=previous['startedUnix'] if same else now,
                          checkedUnix=now, wakeUnix=wake, deadlineUnix=deadline,
                          announcedUnix=now if announce else previous['announcedUnix'])
    save(record)
    if announce:
        when = datetime.fromtimestamp(wake).strftime('%H:%M:%S')
        message = f'{reason} {detail}'.strip()
        print(f'[狮王] {message}，下次检查 {when}', flush=True)
    # Real workers use task_control.interruptible_sleep. Bound long polls by the
    # game clock too, so resume after Windows sleep never dispatches a stale action.
    started = time.monotonic()
    remaining = wake - now
    while remaining > 0:
        check_cancelled()
        chunk = min(remaining, 30)
        (sleep or time.sleep)(chunk)
        remaining = min(remaining - chunk, wake - time.time(), wake - now - (time.monotonic() - started))
    check_cancelled()
    if time.time() >= deadline:
        raise decoded.DecodeError('等待期间任务或本期已截止，保留原记录')


def background(deadline, record=None, save=None):
    """Wait only between actions. Never activate, restore or follow a replaced window."""
    from tools.game_launcher import game_windows
    from tools.maa_frame_normalize import _foreground_window, unsafe_foreground
    handle = None
    while True:
        check_cancelled()
        windows = game_windows()
        if len(windows) != 1 or not windows[0]['visible'] or (handle and windows[0]['hwnd'] != handle):
            raise decoded.DecodeError('游戏窗口隐藏、关闭或改变，停止操作')
        window = windows[0]
        if time.time() >= deadline:
            raise decoded.DecodeError('等待恢复窗口期间任务已超时')
        foreground = _foreground_window()
        if not window['minimized'] and not unsafe_foreground(foreground,window['hwnd']):
            if handle is None:
                return False
            time.sleep(.6)
            if _foreground_window() == foreground:
                return True
            continue
        if handle is None:
            handle = window['hwnd']
            print('[狮王] 游戏已最小化或在前台，恢复后台显示后重新核对任务。', flush=True)
        if record is not None:
            checkpoint(record, save, '等待游戏回到后台', 10, deadline=deadline)
        else:
            time.sleep(2)


def clear(record):
    record.pop('wait', None)


def network_timeout(ui, frame):
    """Distinguish the 108 connection timeout from every other confirmation."""
    import cv2
    shape = getattr(frame, 'shape', ())
    if not isinstance(shape, tuple) or len(shape) != 3 or shape[1:] != (720, 3) or abs(shape[0]-1358) > 16:
        return False
    button = cv2.cvtColor(frame[885:962,251:469],cv2.COLOR_BGR2HSV)
    yellow = cv2.inRange(button,(18,135,192),(34,255,255))
    if cv2.countNonZero(yellow) < .7*yellow.size:
        return False
    return (ui.text((215,433,290,88),frame)=='系统提示' and
            ui.text((160,572,400,58),frame).rstrip('。')=='网络超时，请重新登录' and
            ui.text((241,873,242,107),frame)=='确定')


def require_online(ui,frame):
    if network_timeout(ui,frame):
        # On this WeChat client pressing the dialog button destroys the
        # current HWND and the new host window can take the foreground.
        raise decoded.DecodeError('游戏网络超时，确认会重开窗口。请手动恢复游戏并回到农场，再从原任务继续。')
