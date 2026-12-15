"""Party and takeout UP. State comes from the local client, controls from Maa."""
from pathlib import Path
import time

from tools import decoded_runtime as d, employee_operation, lion_fields as fields, lion_wait
from tools import lion_task_operation as lion
from tools.runtime_state import write_json
from tools.task_control import check_cancelled

ROOT = Path(__file__).resolve().parents[1] / '.tmp/lion_restaurant'
TYPES = ('party','takeout')
INGREDIENTS = {14:'番茄',154:'小麦'}
PROTECTED = (2,4030,287,5897)
ORDER_COUNTERS = {'party':239, 'takeout':240}


def fresh():
    return lion_wait.read_fresh(d.snapshot)


def identity(data):
    d.validate(data)
    ctx = data['familyContext']
    keys = ('selfUid','familyUid','season')
    if data.get('packageVersion')!='108' or any(type(ctx.get(k)) is not int or ctx[k]<=0 for k in keys):
        raise d.DecodeError('餐厅UP需要108版及当前本人、家族和赛季')
    return {k:ctx[k] for k in keys}


def order_table(data):
    identity(data)
    result = {}
    for category in TYPES:
        rows = [o for o in data['orders'] if o.get('category')==category]
        if (len(rows)!=9 or {o.get('slot') for o in rows}!=set(range(1,10))
                or any(type(o.get('uid')) is not int or o['uid']<=0 or o.get('statusCode') not in (1,2,3,4,5,88,99)
                       for o in rows)):
            raise d.DecodeError('餐厅订单不完整或状态未知')
        for row in rows:
            if row['uid'] in result:
                raise d.DecodeError('餐厅订单实例重复')
            result[row['uid']] = row
    return result


def cost(order):
    values = order.get('costs') or []
    if (len(values)!=2 or {x.get('itemId') for x in values}!=set(INGREDIENTS)
            or any(type(x.get('count')) is not int or x['count']<=0 for x in values)):
        return None
    return [next(x['count'] for x in values if x['itemId']==i) for i in INGREDIENTS]


def suitable(order):
    menus = order.get('menuEligibility') or {}
    return (order.get('category') in TYPES and order.get('statusCode')==1
            and order.get('requiredStaff') is None and cost(order) is not None
            and menus.get('unlocked') is True and menus.get('levelSufficient') is True)


def fingerprint(order):
    return {k:order.get(k) for k in ('uid','slot','category','rareType','requiredStaff','requiredLevel',
                                    'guestCount','menuIds','rewards')} | dict(
        recipe=sorted([[x.get('itemId'),x.get('count')] for x in order['costs']]))


def limits(data):
    result = {}
    for kind in TYPES:
        entry = d.order_capacity(kind,data)
        if entry['limit']!=6 or type(entry.get('emptyTokenCache')) is not bool:
            raise d.DecodeError('订单次数上限或恢复状态未确认')
        result[kind] = None if entry['emptyTokenCache'] else entry['remaining']
    return result


def plan(data, count, capacity=None):
    """Allocate distinct cards and shared stock. Missing quota is a pending check."""
    if type(count) is not int or not 1<=count<=6:
        raise d.DecodeError('餐厅任务次数必须为1到6')
    rows = order_table(data)
    counts = limits(data)
    if capacity is not None:
        for kind,value in capacity.items():
            if kind not in TYPES or type(value) is not int or not 0<=value<=6:
                raise d.DecodeError('无效的餐厅可用次数')
            if counts[kind] is not None and counts[kind]!=value:
                raise d.DecodeError('餐厅可用次数改变，重新读取')
            counts[kind] = value
    busy = [o['uid'] for o in rows.values() if o['statusCode'] in (2,3,99)]
    candidates = sorted((o for o in rows.values() if suitable(o)),
        key=lambda o:(sum(cost(o)),TYPES.index(o['category']),o['slot']))
    selected = []
    totals = [0,0]
    used = {k:0 for k in TYPES}
    for row in candidates:
        kind = row['category']
        if counts[kind] is not None and used[kind]>=counts[kind]:
            continue
        used[kind]+=1
        selected.append(fingerprint(row))
        totals = [a+b for a,b in zip(totals,cost(row))]
        if len(selected)==count:
            break
    shortage = {name:required-d.item_count(i,data)
                for (i,name),required in zip(INGREDIENTS.items(),totals) if required>d.item_count(i,data)}
    # No existing matching card, occupied order, or staff-bound card may be replaced.
    replacements = [o for o in rows.values() if o['statusCode']==1 and cost(o) is None and o.get('costs')
                    and o.get('requiredStaff') is None and (counts[o['category']] is None
                    or used[o['category']] < counts[o['category']])]
    replacements.sort(key=lambda o:(o.get('rareType')!=0,TYPES.index(o['category']),o['slot']))
    replace = fingerprint(replacements[0]) if len(selected)<count and replacements and not busy else None
    return dict(selected=selected,used=used,limits=counts,busy=busy,missing=count-len(selected),replace=replace,
                totals=totals,shortage=shortage,
                needsQuota=[k for k,n in used.items() if n and counts[k] is None])


def readiness(data,count):
    try:
        p = plan(data,count)
    except d.DecodeError as error:
        return str(error)
    if p['busy']:
        return '已有其他聚会或外卖订单进行中或待领取'
    if p['missing']:
        return f"缺 {p['missing']} 张酿番茄订单，等待免费更换或次数恢复"
    if p['shortage']:
        return '备料中，缺'+'、'.join(f'{name}{n}' for name,n in p['shortage'].items())
    return None


def save(record):
    if 'folder' in record:
        lion.save(record)
    else:
        write_json(Path(record['path']),record)


def begin(data, *, root=ROOT):
    path = root/'preparation.json'
    value = employee_operation.read(path)
    if value and value.get('status')!='done':
        if value.get('identity')!=identity(data) or value.get('path')!=str(path):
            raise d.DecodeError('原餐厅备料尚未结束，保留原记录')
        return value
    return dict(identity=identity(data),path=str(path),status='preparing',orderActions=[])


def validate(record,data):
    who = identity(data)
    if 'binding' in record:
        return lion.validate_task(record['binding'],data)
    if record['identity']!=who:
        raise d.DecodeError('餐厅准备期间账号、家族或期数改变')
    return None


def full_control(frame):
    """Compare both halves of the full-capacity control (same glyph on both sides)."""
    import cv2
    gray = cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
    denominator = gray[335:359,444:465]
    numerator = gray[330:364,404:436]
    if denominator.shape!=(24,21) or denominator.std()<28 or numerator.std()<28:
        return False
    return cv2.minMaxLoc(cv2.matchTemplate(numerator,denominator,cv2.TM_CCOEFF_NORMED))[1]>=.93


def open_orders(ui, category):
    from tools import order_template_click as nav
    from tools.enter_farm import farm_visible
    from tools.enter_restaurant import restaurant_visible
    if category not in TYPES:
        raise d.DecodeError('餐厅UP只使用聚会和外卖订单')
    frame = ui.frame()
    if farm_visible(frame):
        if not nav.click_template_node(ui.controller,'ClickRestaurantEntry',frame):
            raise d.DecodeError('未找到餐厅入口')
        for _ in range(50):
            time.sleep(.55)
            if restaurant_visible(ui.frame()):
                break
        else:
            raise d.DecodeError('餐厅未加载，未发送订单操作')
    if not nav.open_orders(ui.controller,category):
        raise d.DecodeError('未到达对应的订单页')
    return board_frame(ui,category)


def board_frame(ui, category):
    from tools import order_template_click as nav
    frame = ui.frame()
    if [k for k,v in nav._READY_NODE.items() if nav.template_hit(frame,v)]!=[category]:
        raise d.DecodeError('订单页签不唯一')
    return frame


def return_farm(ui):
    from tools import order_template_click as nav, order_board_helpers as board
    from tools.enter_farm import enter_farm,farm_visible
    from tools.enter_restaurant import restaurant_visible
    frame=ui.frame()
    if farm_visible(frame):
        return
    if any(nav.template_hit(frame,v) for v in nav._READY_NODE.values()):
        if not board.close_order_board(ui.controller):
            raise d.DecodeError('未确认订单面板关闭控件')
        time.sleep(.6)
        frame=ui.frame()
    if not restaurant_visible(frame):
        raise d.DecodeError('未确认返回农场入口')
    enter_farm(ui.controller)


def available(ui, category, data):
    who = identity(data)
    count = limits(data)[category]
    if count is not None:
        return count
    # The token row is absent at full capacity on 108. No synthetic 6 or 0.
    first = open_orders(ui,category)
    time.sleep(.35)
    second = board_frame(ui,category)
    if full_control(first) and full_control(second):
        latest = fresh()
        if who!=identity(latest) or limits(latest)[category] not in (6,None):
            raise d.DecodeError('订单次数核对期间账户或余额变化')
        return 6
    return None


def stock_step(record,ui,count,capacity=None):
    from tools.enter_farm import farm_visible
    fields.harvest(record,ui,validate,save)
    data = fresh()
    validate(record,data)
    p = plan(data,count,capacity)
    if p['busy'] or p['missing']:
        return p
    if p['shortage']:
        if not farm_visible(ui.frame()):
            return_farm(ui)
        fields.arrange(record,ui,p['shortage'],validate,save)
    return p


def inspect(record, uid, data):
    progress = validate(record,data)
    row = order_table(data).get(uid)
    if row is None:
        raise d.DecodeError('餐厅卡片实例已经变更')
    return dict(card=fingerprint(row),status=row['statusCode'],items=[d.item_count(i,data) for i in INGREDIENTS],
                protected=[d.item_count(i,data) for i in PROTECTED],
                counter=d.item_count(ORDER_COUNTERS[row['category']],data),
                progress=progress['current'] if progress else None)


def reconcile(record,data):
    """Read-only recovery. A claim requires both a card transition and UP progress."""
    actions = record.get('orderActions') or []
    if not actions or actions[-1]['status']!='intent':
        return True
    action = actions[-1]
    before = action['before']
    uid = before['card']['uid']
    after = inspect(record,uid,data)
    kind = action['kind']
    if (before['protected']!=after['protected']
            or any(before['card'][key]!=after['card'][key] for key in ('category','slot'))):
        raise d.DecodeError('订单变动期间道具、余额或槽位改变，暂停核对')
    if kind in ('replace','free'):
        if before['items']!=after['items'] or before['progress']!=after['progress']:
            raise d.DecodeError('免费更换期间材料或进度改变')
        if after['status']==1 and (kind=='free' or after['card']!=before['card']):
            record.pop('pendingRefresh',None)
        elif kind=='replace' and after['status'] in (4,88):
            record['pendingRefresh']=uid
        else:
            return False
    elif kind=='accept':
        expected = dict(before['card']['recipe'])
        if (after['status'] not in (2,3,99) or after['card']['recipe']!=before['card']['recipe']
                or [a-b for a,b in zip(before['items'],after['items'])]!=[expected[k] for k in INGREDIENTS]
                or after['progress'] not in (before['progress'],before['progress']+1)):
            return False
        record['delivery']=dict(uid=uid,previous=before['progress'],category=before['card']['category'],
                                slot=before['card']['slot'])
    elif kind=='claim':
        pending = record['delivery']
        expected = pending['previous']+1
        if (pending['uid']!=uid or after['status'] not in (1,4,88)
                or after['progress']!=expected or after['items']!=before['items']):
            return False
        record.setdefault('delivered',[]).append(dict(pending,progress=expected))
        record.pop('delivery')
        record['binding'].pop('emptyProgressProof',None)
    else:
        raise d.DecodeError('未知的餐厅订单动作')
    action.update(status='confirmed',after=after)
    save(record)
    return True


def dispatch(record,kind,before,send):
    if kind not in ('accept','claim','replace','free'):
        raise d.DecodeError('未知的订单操作')
    actions = record.setdefault('orderActions',[])
    if any(a['status']=='intent' for a in actions):
        raise d.DecodeError('存在未决订单操作，不重发')
    uid = before['card']['uid']
    latest = fresh()
    if inspect(record,uid,latest)!=before:
        raise d.DecodeError('订单、库存或任务进度已变，未发送操作')
    row = order_table(latest)[uid]
    if kind=='accept':
        if (not record.get('binding') or record.get('delivery') or record.get('pendingRefresh')
                or not suitable(row) or not row['materialsSufficient']
                or any(a<b for a,b in zip(before['items'],cost(row)))):
            raise d.DecodeError('当前订单不符合任务或双料库存不足')
        lion.validate_task(record['binding'],latest,producing=True)
    elif kind=='claim':
        if before['status']!=3 or (record.get('delivery') or {}).get('uid')!=uid:
            raise d.DecodeError('未绑定当前可领奖订单')
    elif kind=='replace':
        if (record.get('pendingRefresh') or record.get('delivery') or before['status']!=1
                or cost(row) is not None or row.get('requiredStaff') is not None):
            raise d.DecodeError('仅更换未接、非目标且未绑定员工的订单')
    elif record.get('pendingRefresh')!=uid or before['status'] not in (4,88):
        raise d.DecodeError('仅确认本次免费更换中的卡片')
    entry = dict(kind=kind,before=before,status='intent')
    actions.append(entry)
    save(record)
    result = lion_wait.send_once(record, actions, save, send)
    if not result:
        raise d.DecodeError('未确认订单输入结果，保留原意图')
    for _ in range(18):
        check_cancelled()
        time.sleep(.6)
        if reconcile(record,fresh()):
            return entry['after']
    raise d.DecodeError('尚未核清订单材料、状态或进度，保留记录，不重复操作')


def select(ui,card, *, pending=False):
    from tools import refresh_order as ref
    from tools.configure_field_employee import click
    kind,number=card['category'],card['slot']
    frame=open_orders(ui,kind)
    if not ref.card_selected(frame,number):
        click(ui.controller,*ref.card_center(number))
    for _ in range(8):
        frame=board_frame(ui,kind)
        selected=[i for i in range(1,10) if ref.card_selected(frame,i)]
        if selected==[number] or pending and ref.card_pending(frame,number) and not selected:
            return frame
        time.sleep(.3)
    raise d.DecodeError('未定位到唯一指定订单卡片')


def prepare_single(ui,card):
    from tools import scan_normal_orders as scan, configure_field_employee as field
    from tools import order_template_click as nav, refresh_order as ref
    frame = select(ui,card)
    if not scan.completion_control_visible(frame):
        raise d.DecodeError('未确认订单倍数开关')
    if scan.completion_checked(frame)[0]:
        field.click(ui.controller,516,1218)
        frame=board_frame(ui,card['category'])
    if (not scan.completion_control_visible(frame) or scan.completion_checked(frame)[0]
            or not ref.card_selected(frame,card['slot'])
            or not nav.template_hit(frame,'AcceptNormalOrderStart')):
        raise d.DecodeError('未确认单次接受按钮')
    # Only a geometry cross-check. Item identity and quantities come from the
    # same local order UID, rechecked immediately before submission.
    for x,name in ((80,'番茄'),(188,'小麦')):
        if field.match(frame,field.CROPS[name][0],(x,945,105,120))<.85:
            raise d.DecodeError('目标材料控件与订单卡片位置不一致')
    return frame


def refresh(record,ui,proposal):
    """Replace only to fill a missing recipe. No Lion vouchers or speed items."""
    from tools import order_template_click as nav, scan_normal_orders as scan
    data = fresh()
    if not reconcile(record,data):
        raise d.DecodeError('上次更换结果未确认，未重复刷新')
    uid=record.get('pendingRefresh')
    if not uid:
        card = proposal.get('replace')
        if not card or not proposal['missing'] or proposal['busy']:
            return False
        uid=card['uid']
        frame=select(ui,card)
        before=inspect(record,uid,fresh())
        if before['card']!=card or not nav.template_hit(frame,'ClickNormalOrderReplace'):
            raise d.DecodeError('更换前卡片或按钮已改变')
        def replace():
            if not nav.click_template_node(ui.controller,'ClickNormalOrderReplace',frame):
                return False
            # This separate prompt is possible on an unaccepted rare card.
            # Record confirmation before dispatch, never replay an ambiguous click.
            if card.get('rareType') and scan.rare_abandon_dialog_visible(ui.frame()):
                if inspect(record,uid,fresh())!=before:
                    return True
                record['orderActions'][-1]['confirmation']='intent'
                save(record)
                scan.resolve_rare_abandon_dialog(ui.controller,confirm=True)
            return True
        dispatch(record,'replace',before,replace)
    if not record.get('pendingRefresh'):
        return True
    data=fresh()
    before=inspect(record,uid,data)
    if before['status']==1:
        record.pop('pendingRefresh')
        save(record)
        return True
    frame=select(ui,before['card'],pending=True)
    if not nav.template_hit(frame,'ClickNormalOrderFreeAccelerate'):
        # Some cards refresh on their own. Wait for the stored UID instead
        # of using a different accelerate control.
        return False
    dispatch(record,'free',before,lambda:nav.click_template_node(ui.controller,'ClickNormalOrderFreeAccelerate',frame))
    return True


def submit(record,ui,card):
    from tools import order_template_click as nav
    frame = prepare_single(ui,card)
    before = inspect(record,card['uid'],fresh())
    if before['card']!=card or before['status']!=1:
        raise d.DecodeError('提交前目标卡片已变化')
    dispatch(record,'accept',before,lambda:nav.click_template_node(ui.controller,'AcceptNormalOrderStart',frame))
    print(f"[狮王] 已核对{label(card)}扣料，等待配送和领奖",flush=True)


def label(card):
    return f"{'聚会' if card['category']=='party' else '外卖'} {card['slot']} 号"


def finish_delivery(record,ui,data):
    from tools import order_board_helpers as normal
    from tools.maa_frame_normalize import post_click_normalized
    ongoing=record['delivery']
    before=inspect(record,ongoing['uid'],data)
    if before['status'] in (2,99):
        return False
    if before['status']!=3:
        raise d.DecodeError('已提交的卡片状态发生变化，不重复交单')
    frame=select(ui,before['card'])
    target=normal._claim_reward_button(frame)
    if target is None:
        raise d.DecodeError('已提交订单未显示领奖按钮，不重复接受')
    dispatch(record,'claim',before,lambda:post_click_normalized(ui.controller,*target).wait().succeeded)
    for _ in range(10):
        frame=ui.frame()
        if normal.reward_overlay_visible(frame):
            normal.dismiss_reward_overlay(ui.controller)
            break
        time.sleep(.25)
    print(f"[狮王] {label(ongoing)} 领奖后任务进度 {record['delivered'][-1]['progress']}/{record['binding']['target']}",flush=True)
    return True


def check_observed(counts,chosen,record):
    """When a full tab has no token row, subtract our own confirmed uses."""
    proof = record.get('orderCapacityProof') or {}
    for kind,full in proof.get('limits',{}).items():
        if (counts[kind] is None and kind in chosen and 0<=time.time()-proof.get('observedUnix',0)<=1800):
            used=sum(o['category']==kind for o in record.get('delivered',[])[proof.get('offset',0):])
            counts[kind]=max(0,full-used)
    return counts


def verify_capacity(record,ui,data,count):
    p = plan(data,count)
    counts = check_observed(dict(p['limits']),p['needsQuota'],record)
    if any(counts[k] is None for k in p['needsQuota']):
        for kind in p['needsQuota']:
            latest = fresh()
            validate(record,latest)
            counts[kind]=available(ui,kind,latest)
        if any(counts[k] is None for k in p['needsQuota']):
            return None
        record['orderCapacityProof'] = dict(limits={k:n for k,n in counts.items() if n is not None},
                    observedUnix=time.time(),offset=len(record.get('delivered',[])))
        save(record)
    data=fresh()
    validate(record,data)
    return plan(data,count,{k:n for k,n in counts.items() if n is not None})


def prepare(ui,count,*,root=ROOT):
    """Top up crops and verify all six usable orders before committing a slot."""
    data=fresh()
    record=begin(data,root=root)
    if not reconcile(record,data):
        raise d.DecodeError('餐厅备料仍有在途订单，禁止重发')
    p=plan(data,count)
    if record.get('pendingRefresh') or p['replace']:
        changed=refresh(record,ui,p)
        return_farm(ui)
        return None,'订单已免费更换，重新检查配方' if changed else '等待订单自然刷新'
    if p['busy']:
        return None,'已有其他订单在配送或待领取，保留原订单'
    if p['missing']:
        return None,'等待订单次数或符合条件的卡片'
    if fields.unfinished(record) or p['shortage']:
        return_farm(ui)
        p=stock_step(record,ui,count)
        if fields.unfinished(record) or p['shortage']:
            return None,'等待餐厅原料 '+'、'.join(f'{k}{v}' for k,v in p['shortage'].items())
    p=verify_capacity(record,ui,fresh(),count)
    return_farm(ui)
    if p is None or p['busy'] or p['missing'] or p['shortage']:
        return None,'等待聚会或外卖次数恢复'
    record.update(status='done')
    save(record)
    return dict(selected=p['selected'],limits={k:n for k,n in p['limits'].items() if n is not None},
                observedUnix=time.time(),offset=0),''


def verify_proposal(proof,data,count):
    if not proof or not 0<=time.time()-proof.get('observedUnix',0)<=180:
        raise d.DecodeError('餐厅准备记录已过期，重新核对后接取')
    p=plan(data,count,proof['limits'])
    if (p['busy'] or p['missing'] or p['shortage'] or p['needsQuota']
            or proof['selected']!=p['selected']):
        raise d.DecodeError('可用订单、次数或库存变化，未承诺任务')


def waiting(record,reason,seconds=30):
    lion_wait.checkpoint(record,lion.save,reason,seconds)


def has_pending(record):
    return bool(record.get('pendingRefresh') or record.get('delivery') or fields.unfinished(record)
                or any(a['status']=='intent' for a in record.get('orderActions',[])))


def advance(record,data):
    """Exactly one new card per pass. Complete a pending delivery before re-planning."""
    from tools.lion_task_ui import LionUI
    from tools import order_board_helpers as normal
    if not reconcile(record,data):
        raise d.DecodeError('餐厅订单仍待核对，不重复提交或领取')
    state=validate(record,data)
    left=record['binding']['target']-state['current']
    if record.get('delivery') and inspect(record,record['delivery']['uid'],data)['status'] in (2,99):
        waiting(record,'等待餐厅订单配送',12)
        return
    ui=LionUI(Path(record['folder'])/'order_ui')
    try:
        if normal.reward_overlay_visible(ui.frame()):
            normal.dismiss_reward_overlay(ui.controller)
        if record.get('delivery'):
            if not finish_delivery(record,ui,data):
                waiting(record,'等待餐厅配送完成',12)
            return
        if left<=0:
            if has_pending(record):
                raise d.DecodeError('任务已达标但餐厅仍有未核清动作，不再交单')
            return_farm(ui)
            if state['status']!=2:
                waiting(record,'等待餐厅任务达标状态',5)
            else:
                record['ordersReturned']=True
                lion.save(record)
            return
        p=plan(data,left)
        if p['busy']:
            waiting(record,'有非本轮的在途订单，不重复接受',30)
            return
        if record.get('pendingRefresh') or p['replace']:
            changed=refresh(record,ui,p)
            waiting(record,'等待订单列表刷新',3 if changed else 30)
            return
        if p['missing']:
            waiting(record,'等待餐厅配方或可用次数',60)
            return
        if p['shortage'] or fields.unfinished(record):
            return_farm(ui)
            p=stock_step(record,ui,left)
            if p['shortage'] or fields.unfinished(record):
                waiting(record,'等待番茄和小麦入库',45)
            return
        p=verify_capacity(record,ui,fresh(),left)
        if not p or p['missing'] or p['shortage'] or p['busy']:
            waiting(record,'等待餐厅订单次数恢复',60)
            return
        submit(record,ui,p['selected'][0])
    finally:
        ui.close()
