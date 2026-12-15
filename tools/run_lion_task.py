"""Execute one bound harvest UP through audited employee production and rewards."""
import argparse
from pathlib import Path
import time

from tools import decoded_runtime as decoded, employee_operation as employees
from tools import lion_task_operation as lion, lion_wait
from tools.runtime_state import write_json
from tools.task_control import check_cancelled


def full_snapshot(*,board=True):
    data = decoded._request_report('all') if board else decoded.snapshot()
    decoded.validate(data)
    return data


def counter_snapshot():
    data=decoded._request_report('lion_counter')
    # An exhaustive miss can take longer than the allowed snapshot age.
    # Discard the entire report. A fresh identity check precedes any navigation.
    if data.get('family') == {'period': None}:
        raise decoded.FamilyNotLoaded('本期贡献尚未加载')
    decoded.validate(data)
    return data


def read_capacities(binding, slots, folder):
    from tools.lion_task_ui import LionUI
    from tools.configure_field_employee import SLOTS, open_plan, editor_capacity, close_plan_dialog, close_employee_menu
    if binding.get('packageVersion') == '108':
        data = lion_wait.read_fresh(decoded.snapshot)
        lion.validate_task(binding, data, producing=True)
        return {slot: decoded.employee_wave_limit(slot, data, SLOTS[slot]['capacity'])
                for slot in slots if decoded.assignment_blocker(slot, data) is None}
    ui = LionUI(folder)
    result = {}
    try:
        for slot in slots:
            data = decoded.snapshot()
            lion.validate_task(binding, data, producing=True)
            if decoded.assignment_blocker(slot, data):
                continue
            frame, _ = open_plan(ui.controller, slot)
            observed = editor_capacity(ui.tasker, frame, slot)
            if observed is None or observed[0] != 0 or not 1 <= observed[1] <= 1000:
                raise decoded.DecodeError('员工当前空闲容量无法确认：' + slot)
            result[slot] = observed[1]
            close_plan_dialog(ui.controller)
        close_employee_menu(ui.controller)
        return result
    finally:
        ui.close()


def wave_allocation(binding, data, capacities):
    state = lion.validate_task(binding, data, producing=True)
    missing = binding['target'] - state['current']
    product = binding['productName']
    available = {s:c for s,c in capacities.items() if s in lion.production_slots(binding)
                 and type(c) is int and 0 < c <= 1000 and decoded.assignment_blocker(s, data) is None}
    counts = dict.fromkeys(available, 0)
    while missing and any(counts[s] < c for s,c in available.items()):
        for slot, cap in available.items():
            if missing and counts[slot] < cap:
                counts[slot] += 1
                missing -= 1
    jobs = [dict(slot_id=s, items={product:n}, capacity_limit=available[s]) for s,n in counts.items() if n]
    if not jobs:
        raise decoded.DecodeError('没有已核对空闲生产岗位，保留在产及未知区域，不排产')
    return dict(ready=True, jobs=jobs, bound_lion=binding, target_order=None, target_items=[],
                production_targets=[dict(name=product, needed=sum(j['items'][product] for j in jobs))],
                source_generated_at_utc=data['capturedAt'])


def execute(record, *, prepare_only=False):
    from tools import lion_ranch
    from tools.run_employee_order_plan import apply_jobs
    from tools.monitor_employee_products import monitor
    root = Path(record['folder']) / 'production'
    binding = record['binding']
    product = binding['productName']
    slots = lion.production_slots(binding)
    if record['status'] == 'completed':
        print('[狮王] 这一绑定任务已确认领奖，本次不重复执行。', flush=True)
        return True
    if record['status'] in ('reward_intent', 'reward_unconfirmed', 'reward_claimed'):
        return claim(record)
    last_state = None
    while True:
        check_cancelled()
        data = lion_wait.read_fresh(decoded.snapshot)
        state = lion.validate_task(record['binding'], data)
        if state != last_state:
            print(f"[狮王] 槽位{binding['slot']} {product} {state['current']}/{binding['target']}，个人状态={state['status']}", flush=True)
            last_state = state
        operation = employees.unfinished_active(root)
        if operation:
            if operation['allocation'].get('bound_lion') != record['binding']:
                raise decoded.DecodeError('生产记录与本人任务不一致')
        actions = record.get('ranchActions') or []
        if actions and actions[-1]['status'] == 'intent':
            if not lion_ranch.reconcile(record, lion_ranch.observe(binding, data)):
                raise decoded.DecodeError('上一笔牧场或磨坊操作未确认，禁止重发')
            continue
        if binding['packageVersion'] == '108' and not prepare_only:
            if lion_wait.background(binding['deadlineUnix'], record, lion.save):
                continue  # Revalidate the account, task, employees and stock after a long pause.
        if binding.get('kind')=='party_takeout':
            from tools import lion_orders
            if prepare_only:
                return False
            if not record.get('ordersReturned') or lion_orders.has_pending(record):
                lion_orders.advance(record,data)
                continue
        if state['status'] == 2 and state['current'] >= record['binding']['target']:
            lion_wait.clear(record)
            record['unfinished_production_preserved'] = operation['assignment_id'] if operation else None
            lion.save(record)
            return claim(record)
        if binding.get('kind')=='party_takeout':
            raise decoded.DecodeError('返回后餐厅进度发生改变，未重复交单')
        if not operation and product == '牛肉' and (actions or lion_ranch.enabled(data)):
            if employees.unfinished_active():
                raise decoded.DecodeError('员工仍有未决操作，不能使用一键养殖')
            if prepare_only:
                return False
            lion_ranch.advance(record, data)
            continue
        if (operation is None and binding['packageVersion']=='108' and not prepare_only
                and binding.get('needsFeed') is True and any(s.startswith('ranch_') for s in slots)):
            from tools import lion_supply
            remaining = binding['target']-state['current']
            if decoded.item_count(19,data)<remaining or lion_supply.in_progress(record):
                lion_supply.resume_bound(record,data,remaining)
                continue
        if operation is None:
            old = employees.unfinished_active()
            if old:
                # Only a positively cleared saved record can be archived, never an intent.
                employees.supersede_cleared_plans(old, data)
            if not any(decoded.assignment_blocker(slot, data) is None for slot in slots):
                lion_wait.checkpoint(record, lion.save, '等待生产岗位空闲', 60, detail=product)
                continue
            lion_wait.clear(record)
            caps = read_capacities(binding, slots, Path(record['folder']) / 'capacity')
            operation = employees.begin(wave_allocation(record['binding'], decoded.snapshot(), caps), root=root)
            record['waves'].append(operation['assignment_id'])
            lion.save(record)
        elif operation['status'] == 'saved':
            # Complete an interrupted/partial initial wave without re-saving any
            # previously saved slot. Never change a wave after a collection intent.
            jobs = operation['allocation']['jobs']
            pending = record['binding']['target'] - state['current'] - sum(sum(j['items'].values()) for j in jobs)
            extras = [s for s in slots if s not in {j['slot_id'] for j in jobs}
                      and decoded.assignment_blocker(s, data) is None]
            if pending > 0 and extras and not any(employees.collection_record(operation, j['slot_id']) for j in jobs):
                caps = read_capacities(record['binding'], extras, Path(record['folder']) / 'capacity_extend')
                data = decoded.snapshot()
                lion.validate_task(record['binding'], data, producing=True)
                added = []
                for slot in extras:
                    if decoded.assignment_blocker(slot, data) is None and caps.get(slot) and pending > 0:
                        count = min(pending, caps[slot])
                        added.append(dict(slot_id=slot, items={product: count}, capacity_limit=caps[slot]))
                        pending -= count
                if added:
                    write_json(Path(operation['operation_dir']) / 'before_extend.json', operation)
                    operation['allocation']['jobs'] = jobs + added
                    operation['status'] = 'applying'
                    write_json(Path(operation['operation_dir']) / 'assignment.json', operation)
        if operation['status'] == 'applying':
            for job in operation['allocation']['jobs']:
                entry = employees.read(employees.job_path(operation, job['slot_id']))
                if entry and entry['status'] == 'save_intent':
                    before = decoded.snapshot()
                    if decoded.plan_items(job['slot_id'], before) != entry['items']:
                        time.sleep(.5)
                        lion.reconcile_partial_save(operation, job['slot_id'], before, decoded.snapshot())
            apply_jobs(operation['allocation'], operation=operation)
            operation = employees.active(root)
        if operation['status'] != 'saved':
            raise decoded.DecodeError('员工计划保存未确认，禁止监控或新排产')
        record.update(status='producing')
        lion.save(record)
        if prepare_only:
            return False
        plans = {j['slot_id']: sum(j['items'].values()) for j in operation['allocation']['jobs']}
        result = monitor(plans, 20, 60, {j['slot_id']: j['items'] for j in operation['allocation']['jobs']}, operation)
        if not result['complete']:
            if result.get('recipe_conflict_slots'):
                raise decoded.DecodeError('狮王在产配方冲突，保留记录，不排新计划')
            continue  # Waiting is not a failed wave or permission to re-save.
        check_cancelled()
        # Never derive task progress from inventory or production counts.


def claim(record):
    from tools.lion_task_ui import LionUI
    binding = record['binding']
    if record['status'] == 'reward_claimed':
        return return_after_reward(record)
    if record['status'] in ('reward_intent', 'reward_unconfirmed'):
        after = lion_wait.read_fresh(decoded.snapshot)
        if lion.reward_confirmed(binding, record['reward_before'], after):
            record.update(status='reward_claimed', completed_tasks=1, reward_recovered=True, reward_after=after)
            lion.save(record)
            return return_after_reward(record)
        raise decoded.DecodeError('上次狮王领奖结果未确认；保留意图，禁止重复领取')
    ui = LionUI(Path(record['folder']) / 'reward_ui')
    try:
        ui.open_board()
        ui.show_tasks()
        ui.select_slot(binding['slot'])
        before = full_snapshot(board=False)
        state = lion.validate_task(binding, before)
        if state['status'] != 2 or state['current'] < binding['target']:
            raise decoded.DecodeError('领奖前本人任务身份／FINISH状态未确认')
        frame = ui.frame('reward_ready')
        ui.check_detail(binding['slot'])
        button = ui.text((245, 1025, 235, 65), frame)
        if button not in ('领取', '领取奖励'):
            raise decoded.DecodeError('未定位到领奖控件，未点击')
        before = full_snapshot(board=False)
        if lion.validate_task(binding,before) != state:
            raise decoded.DecodeError('点击领奖前任务进度改变')
        # The immutable before state and intent precede the only reward click.
        from tools.maa_frame_normalize import BackgroundInputBlocked
        old_status = record['status']
        record.update(status='reward_intent', reward_before=before, automatic_retry_allowed=False)
        lion.save(record)
        try:
            ui.click_label(button, (245, 1025, 235, 65))
        except BackgroundInputBlocked:
            record['status'] = old_status
            record.pop('reward_before', None)
            lion.save(record)
            raise
        deadline = time.monotonic() + 15
        while True:
            check_cancelled()
            after = lion_wait.read_fresh(decoded.snapshot)
            if lion.reward_confirmed(binding, before, after):
                record.update(status='reward_claimed', completed_tasks=1, reward_after=after)
                lion.save(record)
                print(f"[狮王] 本人任务已确认完成1次，铃铛+{binding['bellReward']}，次数道具-1；继续核验返回农场。", flush=True)
                break
            if time.monotonic() >= deadline:
                raise decoded.DecodeError('狮王领奖未取得一致回读，不重发')
            time.sleep(.5)
    except BaseException:
        if record['status'] == 'reward_intent':
            record['status'] = 'reward_unconfirmed'
            lion.save(record)
        raise
    finally:
        ui.close()
    return return_after_reward(record)


def return_after_reward(record):
    from tools.lion_task_ui import LionUI
    data = decoded.snapshot()
    decoded.validate(data)
    if any((data.get('familyContext') or {}).get(key) != record['binding'][key] for key in ('selfUid', 'familyUid', 'season')):
        raise decoded.DecodeError('领奖后账户或期数改变，不导航')
    ui = LionUI(Path(record['folder']) / 'return_ui')
    try:
        reward_footer = (170, 1037, 385, 75)
        if ui.text(reward_footer) == '点击空白区域继续':
            ui.click_label('点击空白区域继续', reward_footer)
        if ui.text((229, 1202, 228, 40)) == '点击空白区域继续':
            ui.click_label('点击空白区域继续', (229, 1202, 228, 40))
        ui.leave_board()
        record.update(status='completed', returned_to_farm=True)
        lion.save(record)
        return True
    finally:
        ui.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--prepare-production-only', action='store_true')
    args = parser.parse_args()
    if not args.apply:
        print('预览：仅一个本人已接收获或餐厅UP，核对岗位和任务进度，不接新任务。')
        return 0
    from tools.lion_task_ui import LionUI
    from tools.ui_worker import workflow_lock
    from tools.task_control import stop_on_escape
    with workflow_lock(), stop_on_escape():
        from tools.lion_loop_operation import guard_independent
        guard_independent()
        # Resolve a completed acquisition before consulting the older one-task
        # pointer. Old reward/production evidence is never deleted or replayed.
        data = full_snapshot() if employees.read(Path(__file__).resolve().parents[1] / '.tmp/lion_acquisition/active.json') else decoded.snapshot()
        root = lion.acquisition_root(data)
        pointer = employees.read(root / 'active.json')
        if not pointer:
            ui = LionUI(root / 'navigation')
            try:
                ui.open_board()
                data = full_snapshot()
                selected = None
                if root != lion.ROOT:
                    selected = employees.read(root.parent / 'acquisition.json')
                record = lion.begin(data, root=root, selected=selected)
                ui.leave_board()
            finally:
                ui.close()
        else:
            record = lion.begin(decoded.snapshot(), root=root)
        return 0 if execute(record, prepare_only=args.prepare_production_only) else 2


if __name__ == '__main__':
    raise SystemExit(main())
