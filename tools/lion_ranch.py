"""Guarded one-click cattle harvest for a bound Lion UP on client 108."""
import time

from tools import decoded_runtime as decoded, lion_task_operation as lion, lion_wait
from tools.task_control import check_cancelled


def enabled(data):
    return (data.get('packageVersion') == '108'
            and (data.get('production') or {}).get('manualControl', {}).get('totalControlEnabled') is True)


def ranches(data):
    prod = data['production']
    if not enabled(data) or prod.get('semanticsPackageVersion') != '108' or not prod.get('complete'):
        raise decoded.DecodeError('一键养殖需要已核对的牛肉任务、完整牧场与已开启的总控')
    areas = sorted((x for x in prod['buildings'] if x['kind'] == 'ranch'), key=lambda x: x['buildingItemId'])
    if [x['buildingItemId'] for x in areas] != [17, 723]:
        raise decoded.DecodeError('两座牧场未完整读取')
    for name, area in zip(('ranch_1', 'ranch_2'), areas):
        plan = decoded.plan(name, data)
        if (plan['buildingUid'] != area['buildingUid'] or not decoded.is_idle(name, data)
                or plan.get('accumulated') or not area.get('complete') or not area['slots']
                or len(area['slots']) != area['slotCount']
                or sorted(x['slot'] for x in area['slots']) != list(range(1, area['slotCount']+1))):
            raise decoded.DecodeError('牧场有员工计划、待领取产物或栏位未确认，不使用总控')
    slots = [x for a in areas for x in a['slots']]
    if any(x['outputId'] and (x['outputId'] != 201 or x['productItemId'] != 173) for x in slots):
        raise decoded.DecodeError('存在其他养殖品种，不使用总控')
    return areas, slots


def observe(binding, data):
    progress = lion.validate_task(binding, data)
    if binding['productItemId'] != 173 or binding['productName'] != '牛肉':
        raise decoded.DecodeError('一键牧场仅适用于牛肉UP')
    areas, slots = ranches(data)
    mill = decoded.plans(data).get('mill') or {}
    return dict(millUid=mill.get('buildingUid'), millClock=mill.get('productionOperations'),
                current=progress['current'], status=progress['status'], stock=decoded.item_count(173,data),
                fuel=decoded.item_count(31, data), boosts=[decoded.item_count(i, data) for i in (287, 5897)],
                feed=decoded.item_count(19,data), pearls=decoded.item_count(2,data), vouchers=decoded.item_count(4030,data),
                areas=[[a['buildingUid'], a['slotCount']] for a in areas],
                states=[x['status'] for x in slots], cycles=[x['cycleIndex'] for x in slots])


def reconcile(record, after):
    action = record['ranchActions'][-1]
    before = action['before']
    if action['status'] != 'intent':
        return True
    if any(before[k] != after[k] for k in ('areas', 'pearls', 'vouchers')):
        raise decoded.DecodeError('一键操作期间牧场或余额改变，保留意图')
    if 'boosts' in before and before['boosts'] != after['boosts']:
        raise decoded.DecodeError('加速道具库存改变，停止操作')
    count = len(before['states'])
    if action['kind'] == 'mill':
        if (before['millUid'] != after['millUid'] or not before['millClock']
                or before['millClock'] == after['millClock'] or after['feed'] - before['feed'] != action['quantity']
                or before['cycles'] != after['cycles'] or before['current'] != after['current']):
            return False
        batches, remainder = divmod(action['quantity'], MILL_FEED)
        start = before['millClock'].split('_')
        if len(start) != 2 or not start[1].isdigit() or start[0] != '546':
            return False
        if after['fuel'] < MILL_COST:
            if after['millClock'] not in ('',None):
                return False
        elif after['millClock'] != f'546_{int(start[1])+batches*MILL_SECONDS}':
            return False
        if (remainder or batches < 1 or before['fuel'] - after['fuel'] != batches * MILL_COST
                or after['stock'] != before['stock'] or before['states'] != after['states']):
            return False
    elif action['kind'] == 'harvest':
        if (after['states'] != ['empty'] * count or after['stock'] - before['stock'] < 2 * count
                or after['current'] < min(record['binding']['target'], before['current'] + 2 * count)):
            return False
    elif action['kind'] == 'raise':
        if (len(after['states']) != count or set(after['states']) != {'needs_feed'}
                or after['cycles'] != [cycle + 1 for cycle in before['cycles']]
                or after['current'] != before['current'] or after['stock'] != before['stock']):
            return False
    elif action['kind'] == 'feed':
        if (set(after['states']) - {'growing','mature'} or before['feed'] - after['feed'] != count
                or after['cycles'] != before['cycles'] or after['current'] != before['current']):
            return False
    else:
        raise decoded.DecodeError('未知牧场操作')
    action.update(status='confirmed', after=after)
    if after['current'] > 0:
        record['binding'].pop('emptyProgressProof', None)
    lion.save(record)
    return True


# Client 108, level 6 with the verified employee speed. The timer only
# schedules a look. Input requires the silo and the ready sack together.
MILL_SECONDS = 525
MILL_FEED = 6
MILL_COST = 45


def mill_started(data, *, allow_idle=False):
    plan = decoded.plans(data).get('mill') or {}
    extra = plan.get('extra') or {}
    raw = plan.get('productionOperations')
    if raw is None and extra.get('ops') == '':
        raw = ''
    if (data.get('packageVersion') != '108' or not plan.get('buildingUid')
            or [(e.get('itemId'), e.get('level')) for e in plan.get('employees', [])] != [(2388, 37)]
            or not isinstance(raw, str)
            or extra.get('status') != '2' or extra.get('lv') != '6'
            or extra.get('cd') != '710' or extra.get('rws') != '19_6'):
        raise decoded.DecodeError('磨坊配置或产物未知')
    if allow_idle and raw == '':
        return None
    ops = raw.split('_')
    if (len(ops) != 2 or ops[0] != '546' or not ops[1].isdigit()
            or int(ops[1]) <= 0 or int(ops[1]) > time.time() + 5):
        raise decoded.DecodeError('磨坊未确认在生产普通饲料，不购买、不加速')
    return int(ops[1])


def estimate_seconds(data, slots, target, grow_seconds):
    """108 output 201 gives two beef. Round up to whole herds and mill batches."""
    capacity = len(slots)
    ready = sum(x['status'] == 'mature' for x in slots)
    waves = (max(0, target - 2*ready) + 2*capacity - 1) // (2*capacity)
    shortage = max(0, capacity * waves - decoded.item_count(19, data))
    batches = (shortage + MILL_FEED - 1) // MILL_FEED
    if batches:
        started = mill_started(data, allow_idle=True)
        stock = decoded.item_count(19, data)
        mill_feed = (decoded.item_count(31, data) // MILL_COST) * MILL_FEED
        if mill_feed < shortage:
            raise decoded.DecodeError(f'普通饲料需{capacity * waves}份，背包{stock}份，'
                                      f'磨坊最多再产{mill_feed}份，还差{shortage - mill_feed}份')
        if started is None and stock < capacity:
            raise decoded.DecodeError(f'首批需{capacity}份普通饲料，背包{stock}份，磨坊未启动')
    return waves * grow_seconds + batches * (MILL_SECONDS + 15) + 60


def sync_mill(record, data):
    """After consuming the stored feed, re-enter the farm once to refresh a capped mill."""
    from pathlib import Path
    from tools.enter_farm import enter_farm, farm_visible
    from tools.enter_restaurant import restaurant_visible
    from tools.order_template_click import click_template_node
    from tools.lion_task_ui import LionUI
    before = observe(record['binding'], data)
    actions = record.get('ranchActions', [])
    if (not any(a['kind'] == 'feed' and a['status'] == 'confirmed' for a in actions)
            or before['fuel'] < MILL_COST or record.get('millSync')):
        raise decoded.DecodeError('磨坊未启动或已刷新过，不重复切换')
    ui = LionUI(Path(record['folder']))
    try:
        frame = ui.frame()
        if not farm_visible(frame) or observe(record['binding'], decoded.snapshot()) != before:
            raise decoded.DecodeError('同步磨坊前未确认农场或生产状态变化')
        record['millSync'] = 'requested'
        lion.save(record)
        if not click_template_node(ui.controller, 'ClickRestaurantEntry', frame):
            raise decoded.DecodeError('餐厅入口未确认，未刷新磨坊')
        for _ in range(90):
            check_cancelled()
            time.sleep(2)
            if restaurant_visible(ui.frame()):
                break
        else:
            raise decoded.DecodeError('餐厅加载超时，不重复切换')
        lion.validate_task(record['binding'], decoded.snapshot(), producing=True)
        enter_farm(ui.controller)
        latest = decoded.snapshot()
        if next_step(record, latest) != 'mill':
            raise decoded.DecodeError('返回时牧场状态已改变')
        mill_started(latest)
        record['millSync'] = 'confirmed'
        lion.save(record)
    finally:
        ui.close()


def silo(frame):
    from tools import ensure_ranch_feed as mill
    return (mill.feed_match(frame, 'feed_silo_structure.png', (1.8,), .82)
            or mill.feed_match(frame, 'feed_silo_structure.png', mill.MAP_SCALES, .78))


def pan(ui, frame, gesture):
    from tools.enter_farm import farm_visible
    from tools.maa_frame_normalize import post_swipe_normalized
    if not farm_visible(frame) or not post_swipe_normalized(ui.controller, *gesture, 850).wait().succeeded:
        raise decoded.DecodeError('未确认农场地图或移动结果')
    time.sleep(1.25)


def ready_sack(ui, before):
    from tools.ensure_ranch_feed import find_ready_sack
    from tools.enter_farm import farm_visible
    previous = None
    for attempt in range(5):
        frame = ui.frame()
        if not farm_visible(frame):
            raise decoded.DecodeError('未确认农场，停止磨坊操作')
        box = silo(frame)
        if not box and not attempt and ranch_marker(frame):
            pan(ui, frame, (495,705,167,1075))
            continue
        sack = find_ready_sack(frame, box) if box else None
        if sack and sack[0] >= .86:
            _, x, y, w, h = sack
            point = x + w//2, y + h//2
            if previous and abs(previous[0]-point[0]) < 8 and abs(previous[1]-point[1]) < 24:
                return point
            previous = point
        else:
            previous = None
        time.sleep(.45)
    return None


def wait_for_feed(record, data):
    from pathlib import Path
    from tools.lion_task_ui import LionUI
    from tools.maa_frame_normalize import post_click_normalized
    if next_step(record, data) != 'mill':
        raise decoded.DecodeError('当前任务无需从磨坊补料')
    started = mill_started(data, allow_idle=True)
    if started is None:
        sync_mill(record, data)
        return
    age = time.time() - started
    if age < MILL_SECONDS + 6:
        lion_wait.checkpoint(record, lion.save, '等待磨坊', min(90, MILL_SECONDS + 6 - age),
                             detail=f"普通饲料 {decoded.item_count(19, data)}/{len(ranches(data)[1])}")
        return
    before = observe(record['binding'], data)
    ui = LionUI(Path(record['folder']))
    try:
        point = ready_sack(ui, before)
        if not point:
            if age > MILL_SECONDS + 90:
                raise decoded.DecodeError('未确认磨坊与普通饲料袋，未发送领取')
            lion_wait.checkpoint(record, lion.save, '等待饲料袋显示', 10)
            return
        latest = decoded.snapshot()
        if before != observe(record['binding'], latest) or mill_started(latest) != started:
            raise decoded.DecodeError('磨坊或牧场已改变，未发送领取')
        if before['fuel'] < MILL_COST:
            raise decoded.DecodeError('无法核对磨坊原料')
        after = perform(record, 'mill', before,
                        lambda: post_click_normalized(ui.controller, *point), quantity=MILL_FEED)
        print(f"[狮王] 磨坊领取普通饲料 {after['feed']-before['feed']}，库存 {after['feed']}", flush=True)
    finally:
        ui.close()


def ranch_marker(frame):
    """A sign fixed to a pen. No OCR of production quantities."""
    import cv2
    hsv = cv2.cvtColor(frame,cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv,(27,38,225),(36,105,255))
    border = cv2.inRange(hsv,(8,95,65),(23,210,200))
    hits = []
    for x,y,w,h,area in cv2.connectedComponentsWithStats(mask[435:870,130:534])[2][1:]:
        x,y = int(x)+130,int(y)+435
        if not (86 <= w <= 117 and 43 <= h <= 63 and .48*w*h < area < .95*w*h):
            continue
        if (cv2.countNonZero(border[y-10:y-2,x:x+w])<w*4
                or cv2.countNonZero(border[y+h+2:y+h+9,x:x+w])<w*3
                or cv2.countNonZero(border[y:y+h,x-10:x-1])<h*4
                or cv2.countNonZero(border[y:y+h,x+w+1:x+w+10])<h*4):
            continue
        hits.append((int(x+w//2),int(y+h//2)))
    return hits[0] if len(hits)==1 else None


def ranch_control(frame, kind):
    """Verify the bottom action strip and the enabled all-pens toggle."""
    import cv2
    hsv = cv2.cvtColor(frame,cv2.COLOR_BGR2HSV)
    def fraction(roi,lo,hi):
        x,y,w,h = roi
        return cv2.countNonZero(cv2.inRange(hsv[y:y+h,x:x+w],lo,hi))/(w*h)
    if (fraction((615,1081,43,38),(33,100,100),(85,255,255)) < .13
            or fraction((503,1068,146,59),(15,10,240),(34,70,255)) < .55):
        return False
    if kind=='raise':
        # Four independent checks on the 108 first-animal drag handle.
        return (fraction((83,1159,559,31),(15,10,240),(34,70,255))>.95
                and .29<fraction((110,1200,57,56),(5,110,60),(26,255,215))<.58
                and .18<fraction((110,1200,57,56),(11,120,215),(29,255,255))<.47
                and fraction((305,1190,90,80),(11,120,215),(29,255,255))<.06)
    if kind=='feed':
        from tools.ensure_ranch_feed import feed_match
        return bool(feed_match(frame[1155:1305,60:218], 'feed_inventory_icon.png',
                               (.65,.75,.85,.95,1.,1.1,1.2,1.35,1.5), .8))
    return kind=='harvest'


def locate_pen(ui):
    """Walk between two known landmarks. Both pens share the all-pens tool."""
    from tools.enter_farm import farm_visible
    from tools.lion_supply import seek_mill
    frame = ui.frame()
    if not farm_visible(frame):
        raise decoded.DecodeError('未确认农场地图，未点击牧场')
    if not ranch_marker(frame):
        seek_mill(ui)
        frame = ui.frame()
        mill = silo(frame)
        if not mill or not farm_visible(frame):
            raise decoded.DecodeError('未定位牧场附近的磨坊')
        # At the right edge a single diagonal pan exposes pen two. From
        # higher map positions, keep the pen in the central map strip.
        _,x,y,w,h = mill
        dy = max(-445,min(250,round(155-y)))
        pan(ui,frame,(248,960 if dy<0 else 740,574,(960 if dy<0 else 740)+dy))
    previous = None
    for _ in range(10):
        frame = ui.frame()
        point = ranch_marker(frame) if farm_visible(frame) else None
        if point and previous and all(abs(a-b)<6 for a,b in zip(point,previous)):
            return point
        previous = point
        time.sleep(.4)
    raise decoded.DecodeError('牧场标牌尚未稳定，未操作养殖')


def act(record, ui, *, expected=None):
    from tools.enter_farm import farm_visible
    from tools.maa_frame_normalize import post_click_normalized
    binding = record['binding']
    actions = record.setdefault('ranchActions', [])
    def read():
        return observe(binding, decoded.snapshot())
    data = decoded.snapshot()
    before = observe(binding, data)
    if actions and actions[-1]['status'] == 'intent':
        if not reconcile(record, before):
            raise decoded.DecodeError('上次一键操作未确认，禁止重发')
        return
    planned = next_step(record, data)
    harvest = set(before['states']) == {'mature'}
    feed = set(before['states']) == {'needs_feed'}
    if before['status'] != 1 or before['current'] >= binding['target'] or not (feed or harvest or set(before['states']) == {'empty'}):
        raise decoded.DecodeError('需要全空或全部为成熟牛肉')
    if not harvest and before['feed'] < len(before['states']):
        raise decoded.DecodeError('一键养殖饲料不足，等待补给')
    kind = 'harvest' if harvest else 'feed' if feed else 'raise'
    if planned != kind or (expected is not None and kind != expected):
        raise decoded.DecodeError('牧场状态变化，未发出动作')
    frame = ui.frame()
    if farm_visible(frame):
        point = locate_pen(ui)
        if before != read():
            raise decoded.DecodeError('导航期间牧场或本人任务改变，未打开养殖')
        if not post_click_normalized(ui.controller,point[0]-50,point[1]+115).wait().succeeded:
            raise decoded.DecodeError('打开牧场未确认')
        time.sleep(1)
    stable = 0
    for _ in range(8):
        frame = ui.frame()
        tool = ranch_control(frame,kind)
        if kind=='harvest' and tool:
            tool = ui.text((96,1054,333,87),frame)=='收获收获动物'
        if tool and ui.text((491,1052,185,96),frame)=='一键养殖':
            stable += 1
            if stable == 2:
                break
        else:
            stable = 0
        time.sleep(.35)
    else:
        raise decoded.DecodeError('未确认牧场操作工具与一键养殖勾选，未发出拖动')
    if before != read():
        raise decoded.DecodeError('养殖前状态变化')
    from tools.maa_frame_normalize import post_swipe_normalized
    perform(record, kind, before, lambda: post_swipe_normalized(ui.controller, 145, 1225, 315, 710, 720),
            gesture='drag')


def perform(record, kind, before, send, **evidence):
    """Persist, send once, reconcile. The read loop never receives the input callable."""
    actions = record.setdefault('ranchActions', [])
    if any(a.get('status') == 'intent' for a in actions):
        raise decoded.DecodeError('有未决操作，禁止重发')
    check_cancelled()
    lion_wait.clear(record)
    actions.append(dict(kind=kind, status='intent', before=before, **evidence))
    lion.save(record)
    if not lion_wait.send_once(record, actions, lion.save, send).wait().succeeded:
        raise decoded.DecodeError('牧场或磨坊输入结果未知，禁止重发')
    for _ in range(12):
        check_cancelled()
        time.sleep(.65)
        after = observe(record['binding'], lion_wait.read_fresh(decoded.snapshot))
        if reconcile(record, after):
            return after
    raise decoded.DecodeError('牧场或磨坊变化未确认，保留意图，禁止重发')


def next_step(record, data):
    binding = record['binding']
    state = observe(binding, data)
    actions = record.get('ranchActions') or []
    if any(a['status'] == 'intent' for a in actions):
        raise decoded.DecodeError('先核对上一笔牧场操作')
    if state['status'] != 1 or state['current'] >= binding['target']:
        raise decoded.DecodeError('任务无需继续养殖')
    if actions and actions[-1]['status'] == 'confirmed':
        prior = actions[-1]['after']
        if any(prior[k] != state[k] for k in ('areas', 'cycles', 'current')):
            raise decoded.DecodeError('任务进度或牧场轮次已由其他操作改变')
    phases = set(state['states'])
    if phases == {'mature'}:
        return 'harvest'
    if 'growing' in phases and phases <= {'growing', 'mature'}:
        return 'wait'
    if phases not in ({'empty'}, {'needs_feed'}):
        raise decoded.DecodeError('牧场状态混合，不使用一键养殖')
    if phases == {'needs_feed'}:
        if not actions or actions[-1]['kind'] != 'raise':
            raise decoded.DecodeError('未确认当前牛群属于本任务，不自动喂养')
        if state['feed'] < len(state['states']):
            raise decoded.DecodeError('已养殖后普通饲料被挪用，停止操作')
        return 'feed'
    return 'mill' if state['feed'] < len(state['states']) else 'raise'


def advance(record, data):
    from pathlib import Path
    from tools.lion_task_ui import LionUI
    step = next_step(record, data)
    if step == 'wait':
        _, slots = ranches(data)
        timers = [x.get('remainingSeconds') for x in slots if x['status'] == 'growing']
        if any(type(t) is not int or not 0 < t <= 300 for t in timers):
            raise decoded.DecodeError('牧场成熟时间未确认')
        lion_wait.checkpoint(record, lion.save, '等待牛群成熟', min(90, max(timers) + 1))
        return
    if step in ('mill','raise'):
        from tools import lion_supply
        size = len(ranches(data)[1])
        left = record['binding']['target'] - lion.validate_task(record['binding'],data)['current']
        waves = (left + 2*size - 1)//(2*size)
        if (step=='mill' and decoded.item_count(31,data)<MILL_COST
                or lion_supply.in_progress(record)):
            lion_supply.resume_bound(record,data,waves*size)
            return
        if step=='mill':
            wait_for_feed(record, data)
            return
    ui = LionUI(Path(record['folder']))
    try:
        act(record, ui, expected=step)
        label = {'raise':'投放黄牛', 'feed':'喂普通饲料', 'harvest':'收获牛肉'}[step]
        print(f"[狮王] 已确认{label}，进度 {record['ranchActions'][-1]['after']['current']}", flush=True)
    finally:
        ui.close()
