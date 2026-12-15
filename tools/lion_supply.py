"""Local, resumable ordinary feed preparation for a specific Lion UP."""
import time
from pathlib import Path

from tools import decoded_runtime as d, employee_operation, lion_acquisition as board
from tools import lion_ranch as ranch, lion_wait
from tools.runtime_state import write_json
from tools.task_control import check_cancelled

ROOT = Path(__file__).resolve().parents[1] / '.tmp/lion_supply'
MATERIALS = (('玉米', 155, 5), ('甘蔗', 157, 4), ('土豆', 156, 3))
PROTECTED = (2, 4030, 287, 5897)


def observe(data):
    d.validate(data)
    started = ranch.mill_started(data, allow_idle=True)
    mill = d.plans(data)['mill']
    ctx = data['familyContext']
    identity = {k:ctx.get(k) for k in ('selfUid','familyUid','season')}
    if any(type(n) is not int or n <= 0 for n in identity.values()):
        raise d.DecodeError('补给身份不完整')
    return dict(identity=identity, mill=[mill['buildingUid'], mill['employees'][0]['uid']],
                started=started, feed=d.item_count(19,data), fuel=d.item_count(31,data),
                materials=[d.item_count(i,data) for _,i,_ in MATERIALS],
                protected=[d.item_count(i,data) for i in PROTECTED])


def read():
    return lion_wait.read_fresh(d.snapshot)


def begin(task, data, *, root=ROOT):
    ctx = board.context(data)
    final = task.get('upgrade') or task
    req = final.get('requirement') or {}
    if (not (board.available(task,ctx) or board.owned(task,ctx)) or not board.suitability(task,ctx)[0]
            or not board.executable(task,ctx) or not req.get('needsFeed') or task.get('deadlinePassed')
            or not any(t == task for t in data['family']['tasks'])):
        raise d.DecodeError('原任务已变化或不可做，未安排磨坊')
    before = observe(data)
    path = root / 'active.json'
    active = employee_operation.read(path)
    binding = dict(identity=before['identity'], mill=before['mill'], slot=task['slot'],
                   uid=task['uid'], product=req['productItemId'], target=final['target'])
    if active and active.get('status') != 'done':
        if active.get('binding') != binding:
            raise d.DecodeError('上次补给尚未核清，保留原记录')
        return active
    return dict(binding=binding, path=str(path), status='running', actions=[])


def save(record):
    write_json(Path(record['path']),record)


def check(record, data):
    if record.get('boundTask'):
        from tools import lion_task_operation
        lion_task_operation.validate_task(record['boundTask'],data,producing=True)
    current = observe(data)
    if any(current[k] != record['binding'][k] for k in ('identity','mill')):
        raise d.DecodeError('补给期间身份或磨坊改变')
    return current


def reconcile(record, data):
    after = check(record,data)
    if not record['actions'] or record['actions'][-1]['status'] != 'intent':
        return True
    action = record['actions'][-1]
    before = action['before']
    if before['protected'] != after['protected']:
        raise d.DecodeError('补给期间余额或加速道具改变，保留原记录')
    batches = action['batches']
    fuel = batches * ranch.MILL_COST
    if action['kind'] == 'collect':
        # One tap claims one six-feed batch, even with a stacked sack.
        if (after['feed'] - before['feed'] != ranch.MILL_FEED
                or before['fuel'] - after['fuel'] != ranch.MILL_COST
                or after['materials'] != before['materials']):
            return False
        if after['fuel'] >= ranch.MILL_COST:
            if after['started'] != before['started'] + ranch.MILL_SECONDS:
                return False
        elif after['started'] is not None:
            return False
    elif action['kind'] == 'refill':
        if (after['feed'] != before['feed'] or after['fuel'] - before['fuel'] != fuel
                or after['started'] is None
                or [a-b for a,b in zip(before['materials'],after['materials'])]
                    != [n*batches for _,_,n in MATERIALS]):
            return False
    else:
        raise d.DecodeError('未知磨坊操作')
    action.update(status='confirmed',after=after,receivedBatches=1 if action['kind']=='collect' else batches)
    save(record)
    return True


def perform(record, ui, before, kind, batches, point):
    from tools.maa_frame_normalize import post_click_normalized
    if (type(batches) is not int or batches <= 0 or kind not in ('collect','refill')
            or (record['actions'] and record['actions'][-1]['status'] != 'confirmed')
            or check(record, read()) != before):
        raise d.DecodeError('磨坊状态改变或有在途操作，未点击')
    record['actions'].append(dict(kind=kind, batches=batches, before=before, status='intent'))
    save(record)
    job = lion_wait.send_once(record, record['actions'], save,
                              lambda: post_click_normalized(ui.controller,*point))
    if not job.wait().succeeded:
        raise d.DecodeError('磨坊操作结果不明，保留意图')
    for _ in range(14):
        check_cancelled()
        time.sleep(.6)
        if reconcile(record,read()):
            action = record['actions'][-1]
            print(f"[狮王] 磨坊{'领取' if kind=='collect' else '补货'} {batches} 批，"
                  f"普通饲料 {action['after']['feed']}，剩余原料可产 {action['after']['fuel']//ranch.MILL_COST} 批", flush=True)
            return action['after']
    raise d.DecodeError('磨坊变动未完整确认，保留意图，不重发')


def ready(before, now):
    if not before['started']:
        return 0
    return min(before['fuel']//ranch.MILL_COST,
               max(0, int((now-before['started'])//ranch.MILL_SECONDS)))


def collect(record, ui):
    data = read()
    if not reconcile(record,data):
        raise d.DecodeError('上次补给结果不明，未重发')
    before = check(record,data)
    batches = ready(before,time.time()-3)
    if batches <= 0:
        return None
    areas, _ = ranch.ranches(data)
    point = ranch.ready_sack(ui,dict(areas=[[x['buildingUid'],x['slotCount']] for x in areas]))
    if point is None or batches != ready(before,time.time()+3):
        return None
    return perform(record,ui,before,'collect',1,point)


def refill_capacity(before):
    if before['fuel'] % ranch.MILL_COST:
        raise d.DecodeError('磨坊原料余额不是完整批次')
    return min(14 - before['fuel']//ranch.MILL_COST,
               *(stock//n for stock, (_,_,n) in zip(before['materials'],MATERIALS)))


def mill_panel(frame):
    from tools import configure_field_employee as field, feed_production_ui as production
    if not all(field.match(frame,field.CROPS[name][0],(90+125*k,988,115,135)) > .88
               for k,(name,_,_) in enumerate(MATERIALS)):
        return None
    return production.checked_full(frame)


def open_panel(ui):
    from tools.enter_farm import farm_visible
    from tools.configure_field_employee import click
    frame = ui.frame()
    if mill_panel(frame) is not None:
        return frame
    box = ranch.silo(frame) if farm_visible(frame) else None
    if not box:
        raise d.DecodeError('未定位到磨坊主体')
    _,x,y,w,h = box
    click(ui.controller,x+w//2,y+h//2)
    for _ in range(8):
        time.sleep(.25)
        frame = ui.frame()
        if mill_panel(frame) is not None:
            return frame
    raise d.DecodeError('未确认磨坊补货界面，未补货')


def refill(record, ui, needed):
    import cv2
    from tools import configure_field_employee as field, ensure_ranch_feed
    data = read()
    if not reconcile(record,data):
        raise d.DecodeError('有在途补给，未重发')
    before = check(record,data)
    capacity = refill_capacity(before)
    if capacity <= 0 or needed <= 0:
        return None
    frame = open_panel(ui)
    full = capacity <= needed
    if mill_panel(frame) != full:
        field.click(ui.controller,595,959)
        time.sleep(.35)
        frame = ui.frame()
    if mill_panel(frame) != full:
        raise d.DecodeError('磨坊补货方式未确认')
    patch = frame[826:905,415:608]
    green = cv2.inRange(cv2.cvtColor(patch,cv2.COLOR_BGR2HSV), (25,80,120), (100,255,255))
    if cv2.countNonZero(green) / green.size < .48:
        raise d.DecodeError('补货按钮未启用，未点击')
    result = perform(record,ui,before,'refill',capacity if full else 1,(517,866))
    if mill_panel(ui.frame()) is not None:
        ensure_ranch_feed.close_mill_popup(ui.controller)
    return result


def seek_mill(ui):
    from tools.enter_farm import farm_visible
    # The pen may be centred after a harvest. Start outside the event HUD.
    frame = ui.frame()
    if farm_visible(frame) and ranch.ranch_marker(frame):
        ranch.pan(ui,frame,(495,705,167,1075))
    # Known farm spawn after returning from orders. Inspect after every pan.
    for gesture in [(540,1000,220,500)]*3+[(450,650,450,980)]+[(540,900,220,550)]*2+[None]:
        frame = ui.frame()
        if not farm_visible(frame):
            raise d.DecodeError('未确认农场地图，未滑动')
        if ranch.silo(frame):
            return
        if gesture is None:
            raise d.DecodeError('尚未定位到磨坊，不点击其他建筑')
        ranch.pan(ui,frame,gesture)


def required(task,data):
    final = task.get('upgrade') or task
    req = final.get('requirement') or {}
    if req.get('kind') != 'harvest' or req.get('needsFeed') is not True:
        return 0
    target = final['target']
    if req.get('productItemId')==173 and ranch.enabled(data):
        _,slots = ranch.ranches(data)
        states = {s['status'] for s in slots}
        if states not in ({'empty'},{'mature'}):
            raise d.DecodeError('已有在产牧场，未干预原生产')
        count = len(slots)
        return max(0,(target+2*count-1)//(2*count)-int(states=={'mature'}))*count
    return target


def missing(before, amount):
    batches = max(0,(amount-before['feed']+ranch.MILL_FEED-1)//ranch.MILL_FEED)
    return max(0,batches-before['fuel']//ranch.MILL_COST)


def crops(before, need, *, first=False):
    # Start three distinct feed crops on the first shortage. Later waves
    # replace only missing units, accounting for actual yields and stock.
    return {name:n*need if first else n*need-stock
            for (name,_,n),stock in zip(MATERIALS,before['materials'])
            if first or n*need>stock}


def step(record, ui, amount):
    """One supply pass. Production and retries are scheduled by the caller."""
    from tools import lion_fields as fields, configure_field_employee as field
    data = read()
    if not reconcile(record,data):
        raise d.DecodeError('磨坊仍有待核对的操作，不重新输入')
    fields.harvest(record,ui,check,save)
    current = check(record,read())
    if current['feed']>=amount and not fields.unfinished(record):
        record.update(status='done')
        save(record)
        return True
    if ready(current,time.time()-5):
        if mill_panel(ui.frame()) is not None:
            from tools.ensure_ranch_feed import close_mill_popup
            close_mill_popup(ui.controller)
        field.leave_employee_ui_if_visible(ui.controller)
        seek_mill(ui)
        for _ in range(14):
            if not ready(current,time.time()-5) or current['feed']>=amount:
                break
            result = collect(record,ui)
            if result is None:
                break
            current = result
    need = missing(current,amount)
    if need and refill_capacity(current)>0:
        if mill_panel(ui.frame()) is None:
            field.leave_employee_ui_if_visible(ui.controller)
            seek_mill(ui)
        current = refill(record,ui,need)
        need = missing(current,amount)
    if need:
        recipes = crops(current,min(need,10), first=not record.get('fieldJobs'))
        if recipes:
            fields.arrange(record,ui,recipes,check,save)
    record.update(status='done' if current['feed']>=amount and not fields.unfinished(record) else 'waiting')
    save(record)
    return record['status']=='done'


def prepare(task, data, *, root=ROOT):
    from tools.lion_task_ui import LionUI
    amount = required(task,data)
    if not amount:
        return True,''
    record = begin(task,data,root=root)
    current = check(record,data)
    pending = any(a['status']=='intent' for a in record['actions'])
    if not pending and not record.get('fieldJobs') and current['feed']>=amount:
        if record['actions']:
            record.update(status='done')
            save(record)
        return True,''
    ui = LionUI(root)
    try:
        result = step(record,ui,amount)
    finally:
        ui.close()
    current = check(record,read())
    shortage = missing(current,amount)
    detail = (f"{task['slot']}号普通饲料 {current['feed']}/{amount}，"
              f"磨坊可再产 {current['fuel']//ranch.MILL_COST*ranch.MILL_FEED} 份")
    if shortage:
        detail += f"，需补原料 {shortage} 批"
    return result,detail


def in_progress(task_record):
    record = employee_operation.read(Path(task_record['folder'])/'ordinary_feed.json')
    return bool(record and record.get('status') != 'done')


def resume_bound(task_record, data, amount):
    """A resumed task may start without a pre-filled mill. Keep its own stock ledger."""
    from tools import lion_task_operation as lion
    from tools.lion_task_ui import LionUI
    binding = task_record['binding']
    lion.validate_task(binding,data,producing=True)
    if type(amount) is not int or amount <= 0 or employee_operation.unfinished_active():
        raise d.DecodeError('自动补普通饲料前请先核对员工计划或需求')
    path = Path(task_record['folder'])/'ordinary_feed.json'
    record = employee_operation.read(path)
    if not record or record.get('status')=='done':
        first = observe(data)
        record = dict(path=str(path),binding={k:first[k] for k in ('identity','mill')},
                      boundTask=dict(binding),status='running',actions=[])
    if record.get('boundTask')!=binding or record.get('path')!=str(path):
        raise d.DecodeError('补料记录与当前个人任务不一致，保留计划')
    check(record,data)
    ui=LionUI(path.parent/'supply_ui')
    try:
        done=step(record,ui,amount)
    finally:
        ui.close()
    if not done:
        current = check(record,read())
        lion_wait.checkpoint(task_record,lion.save,'等待普通饲料',60,
                            detail=f"已入库 {current['feed']}/{amount}，待补 {missing(current,amount)} 批")
