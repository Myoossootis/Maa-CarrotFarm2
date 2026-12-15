"""One-shot ingredient jobs shared by the mill and restaurant."""
import time

from tools import decoded_runtime as d, employee_operation, run_farm_reset as farm
from tools.task_control import check_cancelled


def allowed(slot, data):
    if not d.enabled() or employee_operation.unfinished_active():
        raise d.DecodeError('需要本地解码且无其他在途员工操作')
    repeat = data['employees'].get('repeatEnabled')
    if type(repeat) is not bool or (repeat and any(
            p.get('targets') or p.get('heldProducts') for p in d.plans(data).values())):
        raise d.DecodeError('其他员工仍有工作计划，保留重复生产设置')
    return slot in farm.FIELDS and not d.assignment_blocker(slot,data)


def allocate(recipes, data):
    """Distribute distinct crops first. Future rounds recalculate from stock."""
    from tools.configure_field_employee import SLOTS
    if not recipes or any(type(n) is not int or n <= 0 for n in recipes.values()):
        raise d.DecodeError('种植需求必须是正整数')
    free = [slot for slot in farm.FIELDS if allowed(slot,data)]
    limits = {slot:d.employee_wave_limit(slot,data,SLOTS[slot]['capacity']) for slot in free}
    result = {}
    for name,count in recipes.items():
        if not free:
            break
        slot = free.pop(0)
        result[slot] = {name:min(limits[slot],count)}
    for slot in free:
        for name,count in recipes.items():
            left = count - sum(job.get(name,0) for job in result.values())
            if left > 0:
                result[slot] = {name:min(limits[slot],left)}
                break
    return result


def inspect(job, data):
    seen = farm.observe(job['slot'],data)
    if seen['identity'] != job['identity'] or seen['owner'] != job['owner']:
        raise d.DecodeError('补料期间员工或农田身份变更')
    phase = job['phase']
    if phase == 'collect_intent':
        if not farm.collected(job['before'],job['slot'],data) or seen['plan'] or seen['busy']:
            raise d.DecodeError('补料领取未核清，未重复领取')
        job.update(phase='done', collectedSequence=seen['sequence'])
    elif phase in ('save_intent','growing'):
        if data['employees'].get('repeatEnabled') is not False:
            raise d.DecodeError('一次性生产未核清，不重排')
        if seen['plan'] != job['items']:
            # A missed draft + can result in a smaller job. Adopt only the
            # exact same crop on the reserved worker, never a changed recipe.
            if (phase != 'save_intent' or len(job['items']) != 1 or seen['plan'].keys() != job['items'].keys()
                    or not all(type(n) is int and 0 < n < job['items'][k] for k,n in seen['plan'].items())):
                raise d.DecodeError('原料配方改变，保留当前计划')
            job.update(requested=job['items'],items=seen['plan'])
            print(f"[员工安排] 已核对部分排产 {job['items']}，领取后按库存补足",flush=True)
        job.update(phase='growing',savedSequence=job.get('savedSequence',seen['sequence']))
    elif phase != 'done':
        raise d.DecodeError('未知的补料计划状态')
    return seen


def unfinished(record):
    return [job for job in record.get('fieldJobs',[]) if job['phase'] != 'done']


def arrange(record, ui, recipes, validate, save):
    from tools import configure_field_employee as field
    data = farm.fresh()
    validate(record,data)
    remaining = dict(recipes)
    for job in unfinished(record):
        inspect(job,data)
        save(record)
        for name,n in job['items'].items():
            remaining[name] = remaining.get(name,0)-n
    active = {name for j in unfinished(record) for name in j['items']}
    recipes = {k:v for k,v in remaining.items() if v>0 and (v>=4 or k not in active)}
    jobs = allocate(recipes,data) if recipes else {}
    for slot,items in jobs.items():
        check_cancelled()
        data = farm.fresh()
        validate(record,data)
        if not allowed(slot,data):
            raise d.DecodeError('农田不再空闲，未改动在产计划')
        initial = farm.observe(slot,data)
        def reserve(snapshot):
            validate(record,snapshot)
            if (not allowed(slot,snapshot) or farm.owner(slot,snapshot) != initial['owner']
                    or farm.identity(snapshot) != initial['identity']):
                raise d.DecodeError('员工计划已改变，保留原计划')
            job = dict(slot=slot, owner=initial['owner'], identity=initial['identity'],
                       items=items, phase='save_intent')
            record.setdefault('fieldJobs',[]).append(job)
            save(record)
        try:
            field.configure_items(ui.controller,ui.tasker,slot,items,repeat=False,before_save=reserve)
        except d.DecodeError:
            if not any(job['slot']==slot and job['phase']=='save_intent' for job in unfinished(record)):
                raise
        job = record['fieldJobs'][-1]
        inspect(job,farm.fresh())
        save(record)
        print(f"[员工安排] {field.SLOTS[slot]['label']} 已确认一次性计划 {job['items']}",flush=True)
    if jobs:
        field.close_employee_menu(ui.controller)
    return jobs


def unchanged_claim(before,after):
    return (before.get('complete') is True and bool(before.get('held')) and not before['busy']
            and after['sequence']>before['sequence']
            and all(after.get(k)==before.get(k) for k in
                ('owner','identity','held','stock','plan','busy','complete')))


def resolve_claim(record,job,ui,validate,save):
    """Only the same one-shot job still visibly collectible after re-opening
    the employee list AND independently updated cache reads prove non-delivery.
    Every other uncertain outcome stays pending.
    """
    from tools import configure_field_employee as field
    before=job['before']
    data=farm.fresh()
    validate(record,data)
    seen=farm.observe(job['slot'],data)
    if not seen['held']:
        inspect(job,data)
        save(record)
        return
    if (job.get('unapplied') or not unchanged_claim(before,seen)
            or data['employees'].get('repeatEnabled') is not False):
        raise d.DecodeError('原料上次领取未确认，不重复点击')
    field.close_employee_menu(ui.controller)
    field.open_employee_list(ui.controller)
    target = field.find_slot_action(ui.controller,job['slot'])
    if target[1]!='collect_supplies':
        raise d.DecodeError('未确认原卡片仍可领取')
    checks=[]
    for _ in range(2):
        time.sleep(.65)
        data=farm.fresh()
        validate(record,data)
        seen=farm.observe(job['slot'],data)
        frame=ui.frame()
        if (not unchanged_claim(before,seen) or data['employees'].get('repeatEnabled') is not False
                or field.visible_slot_action(frame,job['slot'])!=target):
            raise d.DecodeError('领取结果不明，保留原意图')
        checks.append(data['capturedAt'])
    if checks[0]>=checks[1]:
        raise d.DecodeError('原料核对没有两次独立读数')
    job.update(phase='growing',unapplied=dict(original=before,reopened=True,checkedAt=checks,
                                          checkedSequence=seen['sequence']))
    save(record)
    print(f"[员工安排] 重新打开后确认 {job['slot']} 原计划完整待领、背包未增加",flush=True)


def harvest(record, ui, validate, save):
    from tools import configure_field_employee as field
    changed = False
    for job in unfinished(record):
        if job['phase']=='collect_intent':
            resolve_claim(record,job,ui,validate,save)
            changed=True
        data = farm.fresh()
        validate(record,data)
        state = inspect(job,data)
        save(record)
        if job['phase'] == 'done' or not state['complete'] or not state['held']:
            continue
        slot = job['slot']
        def reserve(snapshot):
            validate(record,snapshot)
            before = inspect(job,snapshot)
            if not before['complete'] or not before['held']:
                raise d.DecodeError('原料领取条件改变')
            job.update(phase='collect_intent',before=before)
            save(record)
        for _ in range(3):
            try:
                result = field.collect_finished_slot(ui.controller,slot,tasker=ui.tasker,
                            required_progress=sum(job['items'].values()),before_click=reserve)
            except field.CollectionUnconfirmedError:
                if job['phase']!='collect_intent':
                    raise
                resolve_claim(record,job,ui,validate,save)
                if job['phase']=='done':
                    break
                continue
            if result['collected']:
                break
            if job['phase']!='growing':
                raise d.DecodeError('已有领取意图，保留状态不重试')
            # No reservation and no input. The employee list can lag the local
            # production clock or the previous card's collection animation.
            time.sleep(1)
        else:
            print(f"[员工安排] {slot} 等待领取按钮同步，未点击",flush=True)
            field.close_employee_menu(ui.controller)
            return changed
        inspect(job,farm.fresh())
        save(record)
        changed = True
        print(f"[员工安排] {field.SLOTS[slot]['label']} 已核对入库 {job['before']['held']}",flush=True)
    if changed:
        field.close_employee_menu(ui.controller)
    return changed
