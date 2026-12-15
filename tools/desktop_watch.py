"""Read-only Windows task summary. No controller, screen capture or action dispatch."""
import time

from tools import decoded_runtime as decoded
from tools import lion_loop_operation as loop


REFRESH_SECONDS = 60


def _quantity(rows, item_id):
    values = [r['count'] for r in rows if r.get('itemId') == item_id]
    if len(values) == 1 and type(values[0]) is int and values[0] >= 0:
        return values[0]
    return None  # a missing wallet row cannot be treated as an empty wallet


def _personal(ctx, now):
    tasks = ctx.get('personalTasks')
    if any(type(ctx.get(k)) is not int or ctx[k] <= 0 for k in ('familyUid', 'selfUid', 'season')):
        return None, '本人、家族或期数待核对'
    if not isinstance(tasks, list) or any(
            not isinstance(t, dict) or type(t.get('status')) is not int
            or t['status'] not in (1, 2, 3, 4) for t in tasks):
        return None, '个人任务记录不完整'
    current = [t for t in tasks if t['status'] in (1, 2)]
    if not current:
        return None, '未读到在途任务'
    if len(current) != 1:
        return None, '多条个人任务待核对'
    task = current[0]
    if not all(type(task.get(k)) is int and task[k] > 0
               for k in ('uid', 'slotUid', 'taskItemId', 'deadlineUnix', 'target')):
        return None, '任务身份、目标或截止时间不完整'
    if task['deadlineUnix'] <= now:
        return None, '已到任务截止时间，请核对游戏状态'
    return task, None


def _supply(data, stock, now, events):
    """Display a mill batch estimate only for the configuration the PC runner knows."""
    from tools import lion_ranch as ranch, lion_supply as supply
    try:
        started = ranch.mill_started(data, allow_idle=True)
    except decoded.DecodeError:
        return '磨坊配置待核对'
    fuel = _quantity(stock, 31)
    if fuel is None or fuel % ranch.MILL_COST or fuel > ranch.MILL_COST * 14:
        return '磨坊原料批次待核对'
    if started is not None:
        if not fuel:
            return '磨坊时钟与原料不一致'
        due = started + ranch.MILL_SECONDS
        if due <= now:
            return '磨坊已到预计领取时间，待核对产出'
        events.append((due, '磨坊预计出料'))
        return f'磨坊已存 {fuel // ranch.MILL_COST} 批原料'
    if fuel:
        return '磨坊已有原料，加工时间待核对'
    materials = [_quantity(stock, item) for _, item, _ in supply.MATERIALS]
    if None in materials:
        return '磨坊原料库存不完整'
    missing = [f'{name} {cost - count}' for (name, _, cost), count in zip(supply.MATERIALS, materials)
               if count < cost]
    return ('磨坊首批还缺' + '、'.join(missing) if missing else
            f'磨坊可补 {supply.refill_capacity(dict(fuel=fuel, materials=materials))} 批原料')


def _harvest(data, req, stock, now, events):
    item = req.get('productItemId')
    if type(item) is not int or item <= 0:
        return ['任务产物待核对']
    held = [p.get('count') for area in data['employees']['plans']
            for p in area.get('heldProducts', []) if p.get('itemId') == item]
    notes = []
    if held and all(type(n) is int and n >= 0 for n in held) and sum(held):
        notes.append(f'员工待领 {sum(held)} 份，未计入任务进度')
    production = data.get('production') or {}
    if production.get('semanticsPackageVersion') == data['packageVersion']:
        slots = [slot for b in production.get('buildings', []) if b.get('complete') is True
                 for slot in b['slots'] if slot.get('productItemId') == item]
        mature = sum(s.get('status') == 'mature' and s.get('canCollect') is True for s in slots)
        hungry = sum(s.get('status') == 'needs_feed' for s in slots)
        if mature:
            notes.append(f'{mature} 个槽位显示成熟')
        if hungry:
            notes.append(f'{hungry} 个槽位待喂食')
        for s in slots:
            due = s.get('matureAtUnix')
            if (s.get('status') == 'growing' and s.get('timingReliable') is True
                    and type(due) is int and due > now):
                events.append((due, '首批预计成熟'))
    if item == 173 and data['packageVersion'] == '108':
        notes.append(_supply(data, stock, now, events))
    return notes


def _restaurant(data, remaining, stock):
    if data['packageVersion'] != '108' or not 1 <= remaining <= 6:
        return ['餐厅配方和订单次数待核对']
    from tools import lion_orders
    try:
        plan = lion_orders.plan(data, remaining)
    except decoded.DecodeError:
        return ['餐厅订单或次数不完整']
    notes = [f"番茄和小麦配方匹配 {len(plan['selected'])} / {remaining} 单"]
    if plan['busy']:
        notes.append('有订单进行中或待领取')
    if plan['needsQuota']:
        notes.append('可用次数待核对')
    if any(_quantity(stock, i) is None for i in lion_orders.INGREDIENTS):
        notes.append('材料库存待核对')
    elif plan['shortage']:
        notes.append('所选订单还缺' + '、'.join(f'{k} {n}' for k,n in plan['shortage'].items()))
    return notes


def overview(data, *, now=None):
    """Project only game facts for display. Neither a missing field nor a timer proves success."""
    now = time.time() if now is None else now
    stock = data['inventory']['records']
    view = dict(title='个人任务待核对', progress=None, target=None, remaining=None,
                feed=_quantity(stock, 19), vouchers=_quantity(stock, 4030),
                expires=None, event=None, notes=[])
    if data.get('packageVersion') not in decoded.VERIFIED_LION_PACKAGES:
        view['notes'].append('当前游戏版本未核对，不能推算狮王任务')
        return view
    ctx = data.get('familyContext') or {}
    task, issue = _personal(ctx, now)
    if issue:
        view['title'] = issue
        return view
    req = task.get('requirement') or {}
    kind = req.get('kind')
    title = ('餐厅 UP' if kind == 'party_takeout' else
             (req.get('productName') or '产物') + '收获 UP' if kind == 'harvest' else
             '星级任务，跳过' if kind == 'star_orders' else '本人任务')
    view.update(title=title, expires=task['deadlineUnix'], target=task['target'])
    progress = task.get('progress') or {}
    current = progress.get('current')
    if (progress.get('available') is not True or type(current) is not int
            or current < 0 or current > 2**53 - 1
            or current > task['target'] and task['status'] != 2):
        view['notes'].append('进度待同步，未按零计算')
        return view
    # A final harvest can exceed the target. Keep the actual amount, not a
    # clamped progress figure or a negative number of remaining products.
    left = max(0, task['target'] - current)
    view.update(progress=current, remaining=left)
    if not left or task['status'] == 2:
        view['notes'].append('目标已达，领奖结果待核对' if not left and task['status'] == 2
                             else '任务状态与进度不同步')
        return view
    events = []
    if kind == 'harvest':
        view['notes'] = _harvest(data, req, stock, now, events)
    elif kind == 'party_takeout':
        view['notes'] = _restaurant(data, left, stock)
    events = [(at, text) for at, text in events if at < task['deadlineUnix']]
    if events:
        at, text = min(events)
        view['event'] = dict(at=at, label=text)
    return view


def game_handle():
    # Reading the local data does not need a controller or a visible window.
    from tools.game_launcher import game_windows
    windows = game_windows()
    if len(windows) != 1 or not windows[0].get('hwnd'):
        raise decoded.DecodeError('只读跟踪需要唯一的电脑版游戏窗口，未尝试打开游戏。')
    return windows[0]['hwnd']


class Watch:
    """One serial read per deadline. A late poll never replays missed intervals."""

    def __init__(self):
        self.binding = None
        self.due = self.monotonic_due = 0
        self.failures = 0

    def due_now(self):
        # Wall time accounts for system sleep. Monotonic time caps a backwards clock jump.
        return time.time() >= self.due or time.monotonic() >= self.monotonic_due

    def read(self, read_snapshot, project, full):
        handle = game_handle()
        if self.binding and handle != self.binding[0]:
            raise decoded.DecodeError('跟踪期间游戏窗口改变，已结束本次跟踪。')
        data = read_snapshot(full)
        identity = loop.counter_identity(data)
        if handle != game_handle() or (self.binding and self.binding != (handle, identity)):
            raise decoded.DecodeError('游戏窗口、客户端、账号、家族或期数改变，请重新核对。')
        result = project(data, full)
        self.binding = handle, identity
        return result

    def schedule(self, view, *, now=None):
        now = time.time() if now is None else now
        if view is None:
            self.failures += 1
            delay = min(120, 15 * 2**min(self.failures - 1, 3))
        else:
            self.failures = 0
            events = [view.get('expires'), (view.get('event') or {}).get('at')]
            delay = min([REFRESH_SECONDS] + [max(5, int(t - now) + 1) for t in events if t])
        self.due = now + delay
        self.monotonic_due = time.monotonic() + delay
        return self.due
