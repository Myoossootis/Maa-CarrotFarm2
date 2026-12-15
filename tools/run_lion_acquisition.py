"""Select one eligible Lion UP through Maa; upgrade/refresh with bounded vouchers."""
import argparse
from pathlib import Path
import time

from tools import decoded_runtime as decoded, lion_acquisition as acquisition, lion_wait
from tools.run_lion_task import full_snapshot
from tools.task_control import check_cancelled


def current_task(record, data, expected):
    acquisition.verify_identity(record, data)
    task = next((t for t in data['family']['tasks'] if t['uid'] == expected['uid']), None)
    if record.get('managedSlotUid')==expected['uid']:
        acquisition.reconcile_released(record, data)
        task=acquisition.bound_task(record,data) or task
    if not task or task['slot'] != expected['slot'] or task['taskItemId'] != expected['taskItemId']:
        raise decoded.DecodeError('选取期间槽位任务改变，未发出下一动作')
    return task


def wait_confirmation(record, read=full_snapshot):
    deadline = time.monotonic() + 15
    while True:
        check_cancelled()
        if acquisition.confirm(record, lion_wait.read_fresh(read)):
            return
        if time.monotonic() >= deadline:
            raise decoded.DecodeError('狮王操作结果未确认，保留意图；恢复只回读，禁止重复点击')
        time.sleep(.5)


def recover(record, read=full_snapshot):
    if record['actions'] and record['actions'][-1]['status'] == 'intent':
        if not acquisition.confirm(record, lion_wait.read_fresh(read)):
            raise decoded.DecodeError('上次狮王操作未确认，禁止重发；先对账原意图')


def quit_cooldown(data):
    ctx = acquisition.context(data)
    cd = (ctx.get('rules') or {}).get('quitCooldownSeconds')
    started = ctx.get('quitStartedUnix')
    if cd != 120 or type(started) is not int or started < 0:
        raise decoded.DecodeError('退出冷却字段未知，不退出任务')
    if started > time.time() + 5:
        raise decoded.DecodeError('退出时间在未来，不能用异常时钟持续等待')
    return max(0, started + cd - time.time())


def wait_for_candidates(record, choice, data):
    details = (acquisition.reservation_issues(data, record['skipped'])
               if choice == 'reserved_wait' else '')
    if choice=='prepare':
        details = '重新核对生产条件、订单次数与共享库存'
        if details != record.get('waitDetails'):
            print(f'[狮王] {details}',flush=True)
    elif details and details != record.get('waitDetails'):
        print(f'[狮王] 等待本人升级的UP。{details}。不接普通任务，不刷新。', flush=True)
    elif not details and choice != record.get('waitReason'):
        print('[狮王] 暂无可接候选或次数不足，保留记录。', flush=True)
    record.update(status='waiting', waitReason=choice, waitDetails=details)
    acquisition.save(record)


def run(record, ui, *, read=full_snapshot, supported_only=False, goal=None, campaign=False):
    recover(record, read)
    while True:
        check_cancelled()
        data = lion_wait.read_fresh(read)
        acquisition.verify_identity(record, data)
        acquisition.reconcile_released(record, data)
        task=acquisition.bound_task(record,data)
        choice='own' if task is not None else None
        if task is None:
            choice, task = acquisition.choose(data, skipped=record['skipped'], supported_only=supported_only,goal=goal)
        if choice=='prepare':
            wait_for_candidates(record,choice,data)
            return None
        if record['status'] == 'ready':
            if choice != 'own' or task['uid'] != record['readyTask']['uid'] or task['taskItemId'] != record['readyTask']['taskItemId']:
                raise decoded.DecodeError('已选任务改变，旧回执不能授权新任务')
            if acquisition.personal(task, data)['uid'] != record['readyPersonalUid']:
                raise decoded.DecodeError('已选任务个人实例改变，不沿用旧回执')
            if not acquisition.suitability(task, data['familyContext'])[0] or task.get('canUpgrade'):
                raise decoded.DecodeError('已选UP不再符合条件')
            if supported_only and not acquisition.executable(task, data['familyContext']):
                raise decoded.DecodeError('已选UP尚不支持自动执行，保留任务')
            return task
        if task is None:
            wait_for_candidates(record, choice, data)
            return None
        good, reason = acquisition.suitability(task, data['familyContext'])
        in_scope = acquisition.matches_goal(task,goal)
        if goal and choice=='own' and not in_scope and task['uid']!=record.get('managedSlotUid'):
            raise decoded.DecodeError('已有其他本人任务，未退出、刷新或升级')
        if campaign and in_scope and good and acquisition.executable(task,data['familyContext']):
            final = task.get('upgrade') or task
            if (final['requirement']['kind']=='party_takeout' and (choice!='own' or task.get('canUpgrade'))):
                from tools import lion_orders
                proof = record.get('ordersReady')
                if not proof or time.time()-proof.get('observedUnix',0)>180:
                    wait_for_candidates(record,'prepare',data)
                    return None
                lion_orders.verify_proposal(proof,data,final['target'])
            if task.get('canUpgrade') and acquisition.preparable(task,data) and not acquisition.feasible(task,data):
                wait_for_candidates(record,'prepare',data)
                return None
        label = {'own': '本人已接', 'candidate': '候选UP', 'garbage': '普通收获，准备刷新'}[choice]
        if choice == 'candidate' and acquisition.self_upgraded(task, data['familyContext']):
            label = '优先本人已升级'
        target = task.get('text') or reason
        print(f"[狮王] {task['slot']}号 · {label} · {target}。已用礼券{record['spent']}，"
              f"预算内支出{acquisition.budget_used(record)}/{record['options']['budget']}", flush=True)
        ui.select_slot(task['slot'])
        before = lion_wait.read_fresh(read)
        task = current_task(record, before, task)
        ctx = before['familyContext']
        if choice != 'own':
            # Recheck the entire priority decision after navigation, including a
            # newly accepted own task or another member's just-upgraded reserve.
            choice2, picked = acquisition.choose(before, skipped=record['skipped'], supported_only=supported_only,goal=goal)
            if choice2 != choice or picked != task:
                raise decoded.DecodeError('接取前候选或占用改变，未点击接受')
            if good and task.get('canUpgrade'):
                acquisition.cost_allowed(record, (task.get('upgradeCost') or {}).get('count'), before, upgrade=True)
            if not good:
                acquisition.refresh_tier(record, before)  # Do not take garbage without a funded refresh.
            from tools.lion_task_ui import ReservationConflict
            try:
                ui.check_accept(task)
            except ReservationConflict:
                record['skipped'].append(task['slot'])
                acquisition.save(record)
                continue
            # Navigation can take time. Recheck the whole decision before acting.
            before = lion_wait.read_fresh(read)
            latest_choice, latest = acquisition.choose(before, skipped=record['skipped'], supported_only=supported_only,goal=goal)
            acquisition.verify_identity(record, before)
            if latest_choice != choice or latest != task:
                raise decoded.DecodeError('接受按钮核对后任务已改变，未点击')
            if good and task.get('canUpgrade'):
                acquisition.cost_allowed(record, (task.get('upgradeCost') or {}).get('count'), before, upgrade=True)
            elif not good:
                acquisition.refresh_tier(record, before)
            if campaign and good and (task.get('upgrade') or task)['requirement']['kind']=='party_takeout':
                from tools import lion_orders
                lion_orders.verify_proposal(record.get('ordersReady'),before,(task.get('upgrade') or task)['target'])
            acquisition.intent(record, 'accept', task, before)
            lion_wait.send_once(record, record['actions'], acquisition.save, lambda: ui.accept(task))
            wait_confirmation(record, read)
            continue
        if not acquisition.owned(task, ctx):
            raise decoded.DecodeError('动作前本人占用改变')
        acquisition.personal(task, before)
        good, reason = acquisition.suitability(task, ctx)
        unsupported = good and (not in_scope or supported_only and not (
            acquisition.feasible(task, before) if task.get('canUpgrade') else acquisition.executable(task, ctx)))
        if (unsupported or not good) and task.get('isUpgraded') and (task.get('requirement') or {}).get('kind') in ('harvest','party_takeout'):
            blocker = acquisition.production_blocker(task, before) if good else reason
            raise decoded.DecodeError(f"本人已接升级任务{task['slot']}号，{blocker}。保留任务，不退出或刷新")
        if unsupported and record['managedSlotUid'] != task['uid']:
            raise decoded.DecodeError('本人任务产物或指定员工上阵条件尚不支持自动执行，保留任务')
        if good and not unsupported and not task.get('canUpgrade'):
            record.update(status='ready', readyTask=task, readyPersonalUid=acquisition.personal(task, before)['uid'])
            acquisition.save(record)
            print(f"[狮王] 已选定UP：槽位{task['slot']}，{task['bellReward']['count']}铃铛；选取阶段完成，任务尚未完成。", flush=True)
            return task
        if good and not unsupported:
            cost = (task.get('upgradeCost') or {}).get('count')
            acquisition.cost_allowed(record, cost, before, upgrade=True)
            ui.prepare_upgrade(task, cost)
            before = lion_wait.read_fresh(read)
            task = current_task(record, before, task)
            if not acquisition.owned(task, before['familyContext']):
                raise decoded.DecodeError('升级确认前本人占用改变')
            acquisition.cost_allowed(record, cost, before, upgrade=True)
            if supported_only and not acquisition.feasible(task, before):
                raise decoded.DecodeError('升级前上阵员工、可用区域或时间改变，不支付')
            if campaign and task['upgrade']['requirement']['kind']=='party_takeout':
                from tools import lion_orders
                lion_orders.verify_proposal(record.get('ordersReady'),before,task['upgrade']['target'])
            acquisition.intent(record, 'upgrade', task, before, cost)
            lion_wait.send_once(record, record['actions'], acquisition.save, lambda: ui.upgrade(task, cost))
            wait_confirmation(record, read)
            continue
        if record['managedSlotUid'] != task['uid']:
            raise decoded.DecodeError('本人已有不符合新策略的任务，保留；不擅自刷新或放弃历史任务')
        kind = (task.get('requirement') or {}).get('kind')
        if kind not in acquisition.KNOWN_KINDS:
            raise decoded.DecodeError('刷新结果类型未知，保留任务')
        if acquisition.reservations(before,goal):
            raise decoded.DecodeError('看板上有本人升级的UP，保留当前任务，不自动退出或刷新')
        if unsupported or kind == 'star_orders' and task['bellReward']['count'] >= 45:
            # Preserve a valuable star task even if the game's daily warning
            # has already been disabled. If visible, explicitly cancel it.
            ui.cancel_star_warning(task)
            remaining = quit_cooldown(before)
            if remaining:
                print(f'[狮王] 再次退出需等待约{int(remaining)+1}秒；保留任务与原操作记录。', flush=True)
                time.sleep(min(5, remaining))
                continue
            ui.prepare_quit(task)
            before = lion_wait.read_fresh(read)
            task = current_task(record, before, task)
            if not acquisition.owned(task, before['familyContext']) or quit_cooldown(before):
                raise decoded.DecodeError('退出确认前占用／冷却改变，未确认')
            acquisition.intent(record, 'quit', task, before)
            lion_wait.send_once(record, record['actions'], acquisition.save, lambda: ui.quit_task(task))
            wait_confirmation(record, read)
            continue
        acquisition.refresh_tier(record, before)
        if not ui.open_refresh(task):
            continue
        # A dialog is not proof that payment is still valid. Read again before
        # the sole tier-button click and persist intent with this exact state.
        before = lion_wait.read_fresh(read)
        task = current_task(record, before, task)
        if not acquisition.owned(task, before['familyContext']):
            raise decoded.DecodeError('刷新前本人占用改变')
        if acquisition.reservations(before,goal):
            raise decoded.DecodeError('刷新前发现本人升级的UP，不支付')
        cost = acquisition.refresh_tier(record, before)
        acquisition.cost_allowed(record, cost, before)
        ui.check_refresh(cost)
        acquisition.intent(record, 'refresh', task, before, cost)
        lion_wait.send_once(record, record['actions'], acquisition.save, lambda: ui.refresh(cost))
        wait_confirmation(record, read)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--tiers', type=int, nargs='+', choices=(2, 20), default=[2])
    parser.add_argument('--max-refreshes', type=int, default=20)
    parser.add_argument('--budget', type=int, default=600)
    args = parser.parse_args()
    if not 1 <= args.max_refreshes <= 200 or not 2 <= args.budget <= 10000:
        parser.error('刷新次数1–200，刷新礼券预算2–10000（旧记录含升级）')
    options = dict(tiers=sorted(set(args.tiers)), max_refreshes=args.max_refreshes, budget=args.budget)
    if not args.apply:
        print(f'预览：选取一个≥80铃铛、拥有员工的非星级UP；配置{options}；不点击游戏。')
        return 0
    from tools.lion_task_ui import LionUI
    from tools.ui_worker import workflow_lock
    from tools import employee_operation as employees, lion_task_operation as lion
    from tools.task_control import stop_on_escape
    with workflow_lock(), stop_on_escape():
        from tools.lion_loop_operation import guard_independent
        guard_independent()
        initial = decoded.snapshot()
        decoded.validate(initial)
        if initial.get('packageVersion') not in decoded.VERIFIED_LION_PACKAGES:
            raise decoded.DecodeError('狮王接取／刷新仅核对客户端100、108，未发送游戏输入')
        old = employees.read(lion.ROOT / 'active.json')
        if old:
            prior = lion.begin(decoded.snapshot())
            if prior['status'] != 'completed':
                raise decoded.DecodeError('旧本人任务仍有未决操作，先从本人UP入口恢复；不接新任务')
        pointer = employees.read(acquisition.ROOT / 'active.json')
        # Recover pending outcomes before attempting navigation into a possibly
        # still-open confirmation dialog. Recovery never repeats business input.
        if pointer:
            record = acquisition.begin(full_snapshot(), options)
            recover(record)
        ui = LionUI(acquisition.ROOT / 'navigation')
        try:
            if pointer:
                data = full_snapshot()
                acquisition.verify_identity(record, data)
                choice, task = acquisition.choose(data, skipped=record['skipped'], supported_only=True)
                ui.recover_prepared(task if choice == 'own' else None)
            ui.open_board()
            record = acquisition.begin(full_snapshot(), options)
            task = run(record, ui, supported_only=True)
            if task is None:
                return 2
            ui.leave_board()
            record['returned_to_farm'] = True
            acquisition.save(record)
            from tools.run_lion_loop import verify_empty_progress
            verify_empty_progress(record, ui)
            return 0
        finally:
            ui.close()


if __name__ == '__main__':
    raise SystemExit(main())
