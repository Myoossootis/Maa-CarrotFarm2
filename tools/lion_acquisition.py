"""Lion selection policy and durable, read-back-only recovery of board actions."""
from copy import deepcopy
import time
from pathlib import Path
from uuid import uuid4

from tools import decoded_runtime as decoded
from tools.employee_operation import read
from tools.runtime_state import write_json

ROOT = Path(__file__).resolve().parents[1] / '.tmp/lion_acquisition'
KNOWN_KINDS = {'harvest', 'party_takeout', 'regular_harvest', 'star_orders'}


def context(data):
    decoded.validate(data)
    ctx = data.get('familyContext') or {}
    tasks = (data.get('family') or {}).get('tasks', [])
    if data.get('packageVersion') not in decoded.VERIFIED_LION_PACKAGES:
        raise decoded.DecodeError('狮王接取／刷新仅核对客户端100、108，未发送输入')
    if any(type(ctx.get(k)) is not int or ctx[k] <= 0 for k in ('selfUid', 'familyUid', 'season')):
        raise decoded.DecodeError('本人、家族或期数不完整')
    known=[t for t in tasks if not (t.get('status')=='unknown' and t.get('cacheConflict') is True)]
    if (len(tasks) != 90 or {t.get('slot') for t in tasks} != set(range(1, 91))
            or len({t.get('uid') for t in known}) != len(known)):
        raise decoded.DecodeError('需要90个唯一的当前狮王任务')
    for task in tasks:
        if task.get('status')=='unknown' and task.get('cacheConflict') is True:
            if (not isinstance(ctx.get('personalTasks'),list) or task.get('uid') is not None
                    or task.get('taskItemId') is not None or not task.get('conflictingUids')
                    or any(type(x) is not int or x<=0 for x in task['conflictingUids'])):
                raise decoded.DecodeError('冲突槽位不能作为空位，且需要当前个人任务列表证明')
            continue
        if any(type(task.get(k)) is not int or task[k] <= 0 for k in ('uid', 'taskItemId')):
            raise decoded.DecodeError('狮王任务身份无效')
        for key in ('acceptor', 'upgrader'):
            owner = task.get(key)
            if owner is not None and (not isinstance(owner, dict) or type(owner.get('uid')) is not int or owner['uid'] <= 0):
                raise decoded.DecodeError('任务占用／升级人未知')
    if not isinstance(ctx.get('staff'), list):
        raise decoded.DecodeError('员工拥有列表未读取')
    return ctx


def identity(data):
    ctx = context(data)
    return {**{k: ctx[k] for k in ('selfUid', 'familyUid', 'season')}, 'packageVersion': data['packageVersion']}


def owned(task, ctx):
    return (task.get('acceptor') or {}).get('uid') == ctx['selfUid']


def available(task, ctx):
    return (task.get('status') == 'unclaimed' and task.get('acceptor') is None
            and (task.get('upgrader') is None or task['upgrader']['uid'] == ctx['selfUid']))


def suitability(task, ctx):
    """Evaluate the resulting task, never the price printed on Upgrade."""
    if (task.get('requirement') or {}).get('kind') == 'star_orders':
        return False, '餐厅星级任务留给家族'
    final = task.get('upgrade') if task.get('canUpgrade') is True else task
    if not isinstance(final, dict):
        return False, '升级后的任务定义未知'
    req = final.get('requirement') or {}
    bells = (final.get('bellReward') or {}).get('count')
    if req.get('kind') == 'star_orders':
        return False, '餐厅星级任务留给家族'
    if req.get('kind') not in ('harvest', 'party_takeout'):
        return False, '不是可执行UP'
    if not final.get('isRare') or type(bells) is not int or bells < 80:
        return False, '升级后奖励不足80铃铛'
    if not any(s.get('itemId') == req.get('staffItemId') for s in ctx['staff']):
        return False, '未拥有指定UP员工'
    return True, '可做UP'


def executable(task, ctx):
    from tools.lion_task_operation import supports
    final = task.get('upgrade') or task
    req = final.get('requirement') or {}
    posts = (5,) if req.get('kind')=='party_takeout' else (12,284,285,17,723,28,286)
    return (supports(final) and any(s.get('itemId') == req.get('staffItemId')
            and any(p.get('buildingItemId') in posts for p in s.get('posts',[])) for s in ctx['staff']))


def production_blocker(task, data):
    """The picker and desktop share the same pre-acceptance checks."""
    from tools import lion_task_operation as lion, lion_ranch
    final = task.get('upgrade') or task
    if not lion.supports(final):
        return '该产物或奖励尚未支持自动执行'
    req = final['requirement']
    restaurant = req.get('kind')=='party_takeout'
    if not executable(task, data['familyContext']):
        return '指定UP员工未在餐厅上阵' if restaurant else '指定UP员工未在农场上阵'
    if data['packageVersion'] != '108':
        return '餐厅订单仅核对客户端108' if restaurant else None
    duration, seconds = final.get('durationSeconds'), 300 if restaurant else req.get('growSeconds')
    period = data['family'].get('period') or {}
    end = period.get('endsUnix')
    if (period.get('season') != data['familyContext']['season'] or period.get('status') != 1
            or period.get('selfUid') != data['familyContext']['selfUid']
            or any(type(n) is not int or n <= 0 for n in (duration, seconds, end, final.get('target')))):
        return '本期身份、截止时间或生产时长未确认'
    remaining = min(duration, end - time.time())
    if task.get('deadlineUnix'):
        remaining = min(remaining, task['deadlineUnix'] - time.time())
    if restaurant:
        from tools import lion_orders
        if remaining<=seconds*final['target']+60:
            return '餐厅订单剩余时间不足'
        return lion_orders.readiness(data,final['target'])
    if req['productItemId'] == 173 and lion_ranch.enabled(data):
        try:
            _, slots = lion_ranch.ranches(data)
            if set(x['status'] for x in slots) not in ({'empty'}, {'mature'}):
                return '两座牧场尚未全部空闲或成熟'
            needed = lion_ranch.estimate_seconds(data, slots, final['target'], seconds)
        except decoded.DecodeError as exc:
            return str(exc)
    else:
        reasons = []
        repeat = data.get('employees', {}).get('repeatEnabled')
        if repeat is not False:
            reasons.append('员工重复生产已开启，保留原计划' if repeat is True else '员工重复生产状态未确认')
        available = [decoded.plan(slot, data)['buildingUid'] for slot in
                     lion.production_slots(dict(productName=lion.product_name(final)))
                     if decoded.assignment_blocker(slot, data) is None]
        capacity = sum(b['slotCount'] for b in (data.get('production') or {}).get('buildings', [])
                       if b['buildingUid'] in available)
        if not capacity:
            reasons.append('没有可用的空闲产区')
        if req.get('needsFeed') and decoded.item_count(19, data) < final['target']:
            reasons.append(f"员工方案普通饲料不足（{decoded.item_count(19, data)}/{final['target']}）")
        if reasons:
            return '，'.join(reasons)
        waves = (final['target'] + capacity - 1) // capacity
        needed = waves * seconds + 60
    return None if remaining > needed else '按当前产能预计无法在截止前完成'


def feasible(task, data):
    return production_blocker(task, data) is None


def self_upgraded(task, ctx):
    return (task.get('isUpgraded') is True
            and (task.get('upgrader') or {}).get('uid') == ctx['selfUid'])


def matches_goal(task,goal=None):
    req=(task.get('upgrade') or task).get('requirement') or {}
    if goal is None:
        return True
    if goal=='beef':
        return req.get('kind')=='harvest' and req.get('productItemId')==173
    if goal=='restaurant':
        return req.get('kind')=='party_takeout'
    raise decoded.DecodeError('未知的定向任务类型')


def reservations(data,goal=None):
    ctx = data['familyContext']
    return [t for t in data['family']['tasks'] if available(t, ctx) and self_upgraded(t, ctx)
            and t.get('deadlinePassed') is not True and t.get('isRare') is True and matches_goal(t,goal)
            and (t.get('requirement') or {}).get('kind') in ('harvest','party_takeout')]


def reserved_harvests(data):
    return [t for t in reservations(data) if t['requirement']['kind']=='harvest']


def preparable(task,data):
    req=(task.get('upgrade') or task).get('requirement') or {}
    if not executable(task,data['familyContext']) or not suitability(task,data['familyContext'])[0]:
        return False
    if req.get('kind')=='party_takeout':
        return True
    return bool(req.get('needsFeed') and data.get('packageVersion')=='108')


def reservation_issues(data, skipped=()):
    rows = []
    for task in reservations(data):
        good, reason = suitability(task, data['familyContext'])
        if task['slot'] in skipped:
            reason = '升级人或槽位尚未重新核对'
        elif good:
            reason = production_blocker(task, data) or '可执行'
        product = task['requirement'].get('productName') or ('餐厅UP' if task['requirement']['kind']=='party_takeout' else '收获UP')
        rows.append(f"{task['slot']}号{product}：{reason}")
    return '；'.join(rows)


def current_owner(tasks, ctx):
    """One ownership decision for the read-only board and the task worker."""
    own = [t for t in tasks if owned(t, ctx)]
    personal=ctx.get('personalTasks')
    if personal is not None:
        if (not isinstance(personal,list) or any(not isinstance(p,dict)
                or type(p.get('status')) is not int or p['status'] not in (1,2,3,4)
                or type(p.get('slotUid')) is not int or p['slotUid']<=0 for p in personal)):
            raise decoded.DecodeError('本人个人任务状态或槽位引用未知，不能接新任务')
        pending=[p for p in personal if p['status'] in (1,2)]
        if (len(pending)>1 or len(own)!=len(pending)
                or pending and (own[0]['uid']!=pending[0]['slotUid'] or own[0]['taskItemId']!=pending[0].get('taskItemId'))):
            raise decoded.DecodeError('本人在途任务与看板不一致或落在冲突槽，不能接取新任务')
    if len(own) > 1:
        raise decoded.DecodeError('发现多个本人任务，不自动选择')
    return own[0] if own else None


def choose(data, *, skipped=(), supported_only=False, goal=None):
    ctx = context(data)
    own = current_owner(data['family']['tasks'], ctx)
    if own:
        if own.get('deadlinePassed') is True:
            raise decoded.DecodeError('本人任务已超时，保留任务，不刷新或退出')
        return 'own', own
    if decoded.item_count(3956, data) < 1:
        return 'quota_empty', None
    tasks = [t for t in data['family']['tasks'] if available(t, ctx) and t['slot'] not in skipped
             and t.get('deadlinePassed') is not True]
    # Their voucher investment is a reservation, even while production is blocked.
    # Never fall through to an ordinary refresh or spend on another upgrade.
    reserved = reservations(data,goal)
    if reserved:
        ready = [t for t in reserved if t['slot'] not in skipped and suitability(t, ctx)[0]
                 and (not supported_only or feasible(t, data))]
        if not ready:
            return 'reserved_wait', None
        return 'candidate', min(ready, key=lambda t: t['slot'])
    good = [t for t in tasks if matches_goal(t,goal) and suitability(t, ctx)[0] and (not supported_only or feasible(t, data))]
    if good:
        # Prefer the already verified executor when both tasks otherwise qualify.
        from tools.lion_task_operation import supports
        return 'candidate', min(good, key=lambda t: (not t.get('isUpgraded'), not supports(t.get('upgrade') or t), t['slot']))
    if supported_only and data.get('packageVersion')=='108':
        prep = [t for t in tasks if matches_goal(t,goal) and suitability(t,ctx)[0] and executable(t,ctx)
                and preparable(t,data)]
        if prep:
            return 'prepare', min(prep,key=lambda t:t['slot'])
    # A single-target run must never fill the personal slot with an unrelated
    # ordinary task just to open the paid refresh dialog.
    if goal is not None:
        return 'no_candidate', None
    garbage = [t for t in tasks if not t.get('upgrader') and not t.get('isUpgraded')
               and (t.get('requirement') or {}).get('kind') == 'regular_harvest'
               and ((t.get('upgrade') or {}).get('requirement') or {}).get('kind') != 'star_orders'
               and not suitability(t, ctx)[0]]
    if garbage:
        return 'garbage', min(garbage, key=lambda t: ((t.get('bellReward') or {}).get('count', 9999), t['slot']))
    return 'no_candidate', None


def personal(task, data):
    rows = [r for r in data['inventory']['records'] if r['itemId'] == task['taskItemId']
            and str(r.get('extra', {}).get('r_id')) == str(task['uid'])]
    if len(rows) != 1 or str(rows[0].get('extra', {}).get('status')) not in ('1', '2'):
        raise decoded.DecodeError('个人任务实例未同步，不能继续点击')
    return rows[0]


def reconcile_released(record, data):
    """Reconcile an external exit of a confirmed regular pickup, without sending input."""
    uid = record.get('managedSlotUid')
    if not uid or record.get('status') not in ('searching', 'waiting'):
        return False
    verify_identity(record, data)
    ctx = data['familyContext']
    personal_rows = ctx.get('personalTasks')
    if (not isinstance(personal_rows, list) or any(p.get('status') not in (3, 4) for p in personal_rows)
            or any(owned(t, ctx) for t in data['family']['tasks'])):
        return False
    actions = record['actions']
    if not actions or any(a.get('status') != 'confirmed' for a in actions):
        return False
    last = actions[-1]
    source = last.get('sourceTask') or {}
    if (last.get('action') != 'accept' or last.get('slotUid') != uid or source.get('uid') != uid
            or source.get('taskItemId') != last['taskItemId'] or source.get('slot') != last['slot']
            or (source.get('requirement') or {}).get('kind') != 'regular_harvest'):
        return False
    prev = last['after']
    prior = prev['familyContext']
    row = personal(source, prev)
    released = next((t for t in data['family']['tasks'] if t['slot'] == last['slot']), None)
    old_cd, cd = prior.get('quitStartedUnix'), ctx.get('quitStartedUnix')
    if (not released or released.get('uid') != uid or released.get('taskItemId') != last['taskItemId']
            or not available(released, ctx) or type(old_cd) is not int or type(cd) is not int
            or not old_cd < cd <= time.time() + 5
            or any(prior.get(k) != ctx[k] for k in ('selfUid', 'familyUid', 'season'))
            or prev.get('packageVersion') != data['packageVersion']
            or any(r['uid'] == row['uid'] for r in data['inventory']['records'])
            or any(decoded.item_count(k, prev) != decoded.item_count(k, data) for k in (3956, 4030, 2))):
        return False
    actions.append(dict(action='manual_quit', status='confirmed', slot=last['slot'], slotUid=uid,
                        taskItemId=last['taskItemId'], personalUid=row['uid'], cost=0,
                        quitStartedUnix=cd, checkedAt=data['capturedAt']))
    if last['slot'] not in record['skipped']:
        record['skipped'].append(last['slot'])
    record.update(managedSlotUid=None, status='searching')
    save(record)
    print(f"[狮王] 已核对手动退出{last['slot']}号，原接取记录保留，跳过这张普通任务卡。", flush=True)
    return True


def bound_task(record,data):
    """Current personal bag + the confirmed physical slot, never a chosen heap version."""
    ctx=data.get('familyContext') or {}
    items=ctx.get('personalTasks')
    uid=record.get('managedSlotUid')
    if not uid or items is None:
        return None
    current=[p for p in items if p.get('slotUid')==uid and p.get('status') in (1,2)]
    if (len(current)!=1 or sum(p.get('status') in (1,2) for p in items)!=1
            or any(p.get('status') not in (1,2,3,4) for p in items)):
        raise decoded.DecodeError('已接任务的当前个人实例缺失或重复，不能接新任务')
    proof=next((a for a in reversed(record['actions']) if a['slotUid']==uid and a['status']=='confirmed'),None)
    if proof is None:
        raise decoded.DecodeError('没有已确认槽位的操作证据')
    task=deepcopy(current[0])
    task.update(uid=uid,slot=proof['slot'],personalUid=current[0]['uid'],status='occupied',
                acceptor=dict(uid=ctx['selfUid']),upgrader=None,source='personal_bag_with_confirmed_slot')
    if type(task.get('deadlineUnix')) is not int or task['deadlineUnix']<=0:
        raise decoded.DecodeError('个人任务截止时间未确认')
    return task


def save(record):
    write_json(Path(record['folder']) / 'acquisition.json', record)


def expired_selection(previous, identity, data):
    """An older season's confirmed selection is history, never a new authorization."""
    old = previous.get('identity') or {}
    task = previous.get('readyTask') or {}
    actions = previous.get('actions')
    personal = data['familyContext'].get('personalTasks')
    return (old.get('packageVersion') in decoded.VERIFIED_LION_PACKAGES
            and all(old.get(k) == identity[k] for k in ('selfUid', 'familyUid'))
            and type(old.get('season')) is int and 0 < old['season'] < identity['season']
            and previous.get('status') == 'ready' and previous.get('returned_to_farm') is True
            and type(previous.get('readyPersonalUid')) is int and previous['readyPersonalUid'] > 0
            and type(task.get('deadlineUnix')) is int and 0 < task['deadlineUnix'] < time.time()
            and isinstance(actions, list) and all(a.get('status') == 'confirmed' for a in actions)
            and isinstance(personal, list) and all(p.get('status') in (3, 4) for p in personal)
            and not any(row['uid'] == previous.get('readyPersonalUid') for row in data['inventory']['records'])
            and not (Path(previous['folder']) / 'execution' / 'active.json').exists())


def begin(data, options, root=ROOT):
    bound = identity(data)
    root = Path(root)
    pointer = read(root / 'active.json')
    if pointer:
        key = pointer.get('id')
        if not isinstance(key, str) or len(key) != 32 or any(c not in '0123456789abcdef' for c in key):
            raise decoded.DecodeError('狮王选取记录指针损坏')
        record = read(root / key / 'acquisition.json')
        if not record or record.get('id') != key or record.get('folder') != str(root / key):
            raise decoded.DecodeError('狮王选取记录损坏，保留原记录')
        if record.get('identity') == bound:
            if record['options'] != options:
                raise decoded.DecodeError('恢复须使用原选取配置；预算不能通过重启重置')
            return record
        if not expired_selection(record, bound, data):
            raise decoded.DecodeError('狮王选取记录与账户／期数不符，保留原记录')
    key = uuid4().hex
    record = dict(id=key, folder=str(root / key), identity=bound, options=deepcopy(options),
                  budgetScope='refresh', actions=[], skipped=[], spent=0, refreshes=0,
                  status='searching', managedSlotUid=None)
    save(record)
    write_json(root / 'active.json', dict(id=key))
    return record


def verify_identity(record, data):
    if identity(data) != record['identity']:
        raise decoded.DecodeError('狮王账户、家族、期数或版本改变')


def action_evidence(snapshot, slot_uid):
    """Store only evidence for this slot and wallet. Never use it as a live board."""
    context = snapshot['familyContext']
    items = []
    for row in snapshot['inventory']['records']:
        extra = row.get('extra') or {}
        if row.get('itemId') not in (2,3956,4030) and str(extra.get('r_id')) != str(slot_uid):
            continue
        item = {k:row[k] for k in ('uid','itemId','count') if k in row}
        item['extra'] = {k:extra[k] for k in ('status','r_id','tk_c') if k in extra}
        items.append(item)
    receipt = {k:snapshot[k] for k in ('capturedAt','storageSequence','packageVersion') if k in snapshot}
    receipt['inventory'] = dict(records=items)
    receipt['familyContext'] = {k:context.get(k) for k in ('selfUid','familyUid','season','quitStartedUnix')}
    receipt['evidenceOnly'] = True
    return receipt


def intent(record, action, task, before, cost=0):
    verify_identity(record, before)
    if record['actions'] and record['actions'][-1]['status'] == 'intent':
        raise decoded.DecodeError('上次操作尚未确认，禁止再次点击')
    entry = dict(action=action, status='intent', slot=task['slot'], slotUid=task['uid'],
                 taskItemId=task['taskItemId'], cost=cost, before=action_evidence(before,task['uid']),
                 sourceTask=deepcopy(task))
    if action in ('refresh', 'upgrade', 'quit'):
        entry['personalUid'] = personal(task, before)['uid']
    record['actions'].append(entry)
    save(record)  # Must precede the first business click.
    return entry


def confirm(record, after):
    """Never click on recovery. A same-ID refresh needs personal-instance evidence."""
    verify_identity(record, after)
    entry = record['actions'][-1]
    if entry['status'] != 'intent':
        return True
    before = entry['before']
    ctx = after['familyContext']
    current = next((t for t in (after.get('family') or {}).get('tasks',[]) if t['uid'] == entry['slotUid']),None)
    # The personal MMKV instance is authoritative for our result even when a
    # different family's board row is changing or our old heap tuple survives.
    personal_rows=[p for p in ctx.get('personalTasks') or [] if p.get('slotUid')==entry['slotUid'] and p.get('status') in (1,2)]
    if len(personal_rows)>1:
        raise decoded.DecodeError('本人操作后的个人实例重复，禁止重发')
    if personal_rows:
        current={**personal_rows[0], 'uid':entry['slotUid'],'acceptor':dict(uid=ctx['selfUid']),
                 'upgrader':dict(uid=ctx['selfUid']) if entry['action']=='upgrade' else None}
    quota_same = decoded.item_count(3956, before) == decoded.item_count(3956, after)
    voucher_delta = decoded.item_count(4030, before) - decoded.item_count(4030, after)
    # No pearl fallback, purchases, or unrelated account changes may be hidden.
    pearls_same = decoded.item_count(2, before) == decoded.item_count(2, after)
    action = entry['action']
    proven = False
    if action == 'quit':
        prior_cd = (before.get('familyContext') or {}).get('quitStartedUnix')
        cd = ctx.get('quitStartedUnix')
        gone = not any(r['uid'] == entry['personalUid'] for r in after['inventory']['records'])
        cleared=(ctx.get('personalTasks') is not None and not personal_rows or
                 current is not None and current.get('acceptor') is None and current['taskItemId']==entry['taskItemId'])
        proven = (cleared and gone and type(cd) is int and cd > (prior_cd or 0)
                  and quota_same and voucher_delta == 0 and pearls_same)
    elif current is not None and owned(current, ctx):
        try:
            row = personal(current, after)
        except decoded.DecodeError:
            return False
        if action == 'accept':
            proven = current['taskItemId'] == entry['taskItemId'] and quota_same and voucher_delta == 0 and pearls_same
        elif action == 'upgrade':
            source = entry.get('sourceTask') or next((t for t in before['family']['tasks'] if t['uid'] == entry['slotUid']),None)
            proven = (source is not None and current['taskItemId'] == source['upgradeItemId'] and current.get('isUpgraded') is True
                      and (current.get('upgrader') or {}).get('uid') == ctx['selfUid'])
        elif action == 'refresh':
            proven = current['taskItemId'] != entry['taskItemId'] or row['uid'] != entry['personalUid']
        if action in ('upgrade', 'refresh'):
            proven = proven and quota_same and pearls_same and voucher_delta == entry['cost']
    if not proven:
        return False
    entry.update(status='confirmed', after=action_evidence(after,entry['slotUid']))
    record['spent'] += entry['cost']
    if action == 'refresh':
        record['refreshes'] += 1
    if action == 'accept':
        record['managedSlotUid'] = entry['slotUid']
    if action == 'quit':
        record['skipped'].append(entry['slot'])
        record['managedSlotUid'] = None
    save(record)
    return True


def budget_used(record):
    # Existing receipts have a combined limit. Preserve it on resume.
    if record.get('budgetScope') != 'refresh':
        return record['spent']
    upgrades = sum(a['cost'] for a in record['actions']
                   if a['status'] == 'confirmed' and a['action'] == 'upgrade')
    if upgrades > record['spent']:
        raise decoded.DecodeError('升级支出与账本不一致')
    return record['spent'] - upgrades


def cost_allowed(record, cost, data, *, upgrade=False):
    rules = data['familyContext'].get('rules') or {}
    if type(cost) is not int or cost <= 0 or rules.get('voucherItemId') != 4030:
        raise decoded.DecodeError('礼券费用或道具编号未知')
    if not (upgrade and record.get('budgetScope') == 'refresh') and budget_used(record) + cost > record['options']['budget']:
        raise decoded.DecodeError('本次礼券预算已达上限，保留当前任务')
    if decoded.item_count(4030, data) < cost:
        raise decoded.DecodeError('礼券不足，禁止改用珍珠')


def refresh_tier(record, data):
    if record['refreshes'] >= record['options']['max_refreshes']:
        raise decoded.DecodeError('刷新次数已达上限，保留当前任务')
    tiers = (data['familyContext'].get('rules') or {}).get('refreshTiers') or []
    if (data['familyContext'].get('rules') or {}).get('voucherItemId') != 4030:
        raise decoded.DecodeError('礼券道具未核对，未支付')
    if data.get('packageVersion')=='108' and [t.get('cost') for t in tiers]!=[2,20]:
        raise decoded.DecodeError('刷新档位顺序与108版配置不符，未点击')
    selected = [t['cost'] for t in tiers if t.get('cost') in record['options']['tiers']]
    if set(selected) != set(record['options']['tiers']):
        raise decoded.DecodeError('当前等级刷新档位尚未核对')
    # Explicitly selected lower tiers are a fallback when higher tiers exceed funds/budget.
    for cost in sorted(selected, reverse=True):
        if budget_used(record) + cost <= record['options']['budget'] and decoded.item_count(4030, data) >= cost:
            return cost
    raise decoded.DecodeError('所选刷新档位预算／礼券不足，不使用珍珠')
