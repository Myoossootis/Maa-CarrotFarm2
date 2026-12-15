"""Directed restaurant UP acceptance. Never upgrades, refreshes or submits an order."""
import argparse
from pathlib import Path
import time

from tools import decoded_runtime as decoded, lion_acquisition as policy, lion_loop_operation as loop
from tools import lion_orders as orders, lion_wait, employee_operation
from tools.run_lion_task import full_snapshot
from tools.run_lion_acquisition import recover, wait_confirmation
from tools.task_control import stop_on_escape

ROOT = Path(__file__).resolve().parents[1] / '.tmp/lion_restaurant'


def candidate(data, slot, task_id):
    ctx = policy.context(data)
    current = ctx.get('personalTasks')
    tasks = data['family']['tasks']
    task = next((x for x in tasks if x['slot'] == slot), None)
    req = (task or {}).get('requirement') or {}
    if (data['packageVersion'] != '108' or not task or task['taskItemId'] != task_id
            or req.get('kind') != 'party_takeout' or req.get('workplace') != 'restaurant'
            or not policy.available(task, ctx) or task.get('deadlinePassed')
            or not policy.suitability(task, ctx)[0] or not isinstance(current, list)
            or any(p.get('status') not in (3,4) for p in current)
            or any(policy.owned(t, ctx) for t in tasks) or decoded.item_count(3956, data) < 1):
        raise decoded.DecodeError('指定任务已变更、被占用、有在途任务或不是合格餐厅UP')
    if not any(staff['itemId'] == req['staffItemId'] and
               any(post['buildingItemId'] == 5 for post in staff.get('posts', [])) for staff in ctx['staff']):
        raise decoded.DecodeError('指定员工未在餐厅工作')
    period = loop.period(data)
    count = req.get('count')
    if (type(count) is not int or not 1 <= count <= 6 or count != task.get('target')
            or period['completed'] >= 26 or period['endsUnix'] - time.time() < 120*count):
        raise decoded.DecodeError('任务目标、时间或本期剩余次数不足')
    return task


def proposal(data, count, capacity):
    result = orders.plan(data, count, capacity)
    if result['busy'] or result['missing'] or result['needsQuota'] or result['shortage']:
        raise decoded.DecodeError('聚会、外卖次数或番茄和小麦不足，请用狮王连续循环自动备料')
    return result['selected']


def read_capacity(ui, data, count):
    owner = orders.identity(data)
    plan = orders.plan(data, count)
    counts = plan['limits']
    for category in plan['needsQuota']:
        current = orders.fresh()
        if orders.identity(current) != owner:
            raise decoded.DecodeError('订单次数核对期间账号发生变化')
        counts[category] = orders.available(ui, category, current)
        if counts[category] is None:
            raise decoded.DecodeError('订单次数未核清，不接受任务')
    return {k:n for k,n in counts.items() if n is not None}


def accept_slot(ui, record, task, capacity, jobs, observed, read=full_snapshot):
    def verify():
        data = read()
        policy.verify_identity(record, data)
        latest = candidate(data, task['slot'], task['taskItemId'])
        if (latest != task or proposal(data, latest['target'], capacity) != jobs
                or not 0 <= time.monotonic()-observed <= 120):
            raise decoded.DecodeError('任务或可用订单变化，重新核对后再执行')
        return data
    if record['actions']:
        recover(record, read)
        return policy.bound_task(record, read())
    ui.open_board()
    ui.show_tasks()
    ui.select_slot(task['slot'])
    verify()
    ui.check_accept(task)
    before = verify()
    record.update(orders=jobs, orderCapacity=capacity)
    policy.intent(record, 'accept', task, before)
    lion_wait.send_once(record, record['actions'], policy.save, lambda: ui.accept(task))
    wait_confirmation(record, read)
    own = policy.bound_task(record, read())
    if not own or own['taskItemId'] != task['taskItemId']:
        raise decoded.DecodeError('未确认本人餐厅任务，禁止重发')
    record['status'] = 'accepted'
    policy.save(record)
    return own


def run(slot, task_id, apply=False):
    from tools.lion_task_ui import LionUI
    from tools.ui_worker import workflow_lock
    with workflow_lock(), stop_on_escape():
        loop.guard_independent()
        data = lion_wait.read_fresh(full_snapshot)
        target = next((t for t in data['family']['tasks'] if t.get('slot') == slot), None)
        if not target or type(target.get('uid')) is not int or target['uid'] <= 0:
            raise decoded.DecodeError('指定槽位缓存冲突，不猜测任务身份')
        root = ROOT / str(data['familyContext']['season']) / str(target['uid'])
        opts = dict(tiers=[], budget=0, max_refreshes=0)
        pointer = employee_operation.read(root / 'active.json')
        if apply and pointer:
            saved = policy.begin(data, opts, root)
            if saved['actions']:
                recover(saved)
                own = policy.bound_task(saved, full_snapshot())
                if not own or own['slot'] != slot or own['taskItemId'] != task_id:
                    raise decoded.DecodeError('原任务实例不一致，不重复接取')
                saved['status'] = 'accepted'
                policy.save(saved)
                print(f'[狮王] 已确认本人持有 {slot} 号任务，未重复接取。', flush=True)
                return
        task = candidate(data, slot, task_id)
        print(f"[狮王] 指定槽位 {slot}  {task['text']}", flush=True)
        if not apply:
            return
        record = policy.begin(data, opts, root)
        lion_wait.background(loop.period(data)['endsUnix'])
        ui = LionUI(root)
        try:
            if ui.board_visible():
                ui.leave_board()
            capacity = read_capacity(ui, orders.fresh(), task['target'])
            observed = time.monotonic()
            jobs = proposal(orders.fresh(), task['target'], capacity)
            orders.return_farm(ui)
            own = accept_slot(ui, record, task, capacity, jobs, observed)
            print(f"[狮王] 已确认本人接取 {slot} 号 {own['text']}，不升级、不交单。", flush=True)
            ui.leave_board()
            record['returned_to_farm'] = True
            policy.save(record)
        finally:
            ui.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--slot', required=True, type=int, choices=range(1,91))
    parser.add_argument('--task-id', required=True, type=int)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    run(args.slot, args.task_id, args.apply)
