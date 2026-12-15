"""Season-bound Lion acquisition → harvest → reward → next-task campaign."""
import argparse
from pathlib import Path
import time

from tools import decoded_runtime as decoded, lion_loop_operation as campaign
from tools import lion_acquisition as acquisition, run_lion_acquisition as selection
from tools import lion_task_operation as lion, run_lion_task as task_runner, lion_wait
from tools.task_control import check_cancelled, TaskCancelled


class CounterUnavailable(decoded.DecodeError):
    pass


def local_counter(identity, *, read=None, expected=None):
    """Use independent 3921 + 3972 local reads. Never infer from a wallet delta."""
    previous = None
    for _ in range(4):
        check_cancelled()
        data = lion_wait.read_fresh(read or task_runner.counter_snapshot)
        if campaign.counter_identity(data) != identity:
            raise decoded.DecodeError('本地贡献读取期间本人、家族或期数改变')
        if not (data.get('family') or {}).get('period'):
            raise CounterUnavailable('本人贡献缓存尚未加载')
        value = campaign.period(data)
        stamp = data.get('capturedAt')
        if not isinstance(stamp,str) or not stamp:
            raise decoded.DecodeError('贡献快照缺少时间')
        key = (campaign.counter_values(value),value['endsUnix'])
        if previous and previous[0] == key and previous[1] < stamp:
            if expected is None or (value['completed'],value['points'])==expected:
                data['lionCounterLocal'] = dict(identity=identity,value=key[0],endsUnix=key[1],
                                                readAt=[previous[1],stamp])
                campaign.require_ui_counter(data)
                return data
            if value['completed']>expected[0] or value['points']>expected[1]:
                raise decoded.DecodeError('本地贡献超过当前任务可增加的次数或积分，不推进下一轮')
        previous = key,stamp
        time.sleep(.35)
    raise CounterUnavailable('本地贡献没有取得两份一致的最新记录')


def refresh_period(folder, *, expected=None):
    identity = campaign.counter_identity(lion_wait.read_fresh(decoded.snapshot))
    try:
        return local_counter(identity,expected=expected)
    except (CounterUnavailable, decoded.FamilyNotLoaded):
        print('[狮王] 贡献缓存待同步，打开贡献页更新后重新读取。',flush=True)
        if campaign.counter_identity(lion_wait.read_fresh(decoded.snapshot)) != identity:
            raise decoded.DecodeError('更新贡献缓存前身份改变')
        refreshed = refresh_on_board(folder)
        if campaign.counter_identity(refreshed) != identity:
            raise decoded.DecodeError('更新贡献缓存时身份改变')
        return local_counter(identity,expected=expected)


def refresh_on_board(folder):
    """Refresh a cold cache. Never retry an uncertain dispatch."""
    from tools.enter_farm import farm_visible
    from tools.lion_task_ui import LionUI, ScorePageChanged
    from tools.maa_frame_normalize import BackgroundInputBlocked
    identity = campaign.counter_identity(lion_wait.read_fresh(decoded.snapshot))
    deadline = time.time() + 1800
    for attempt in range(2):
        lion_wait.background(deadline)
        if campaign.counter_identity(lion_wait.read_fresh(decoded.snapshot)) != identity:
            raise decoded.DecodeError('核对贡献期间本人、家族或期数改变，已停止')
        ui = LionUI(folder)
        try:
            if attempt and not farm_visible(ui.frame()) and not ui.board_visible():
                raise RuntimeError('贡献核验中断，请回到农场后重新开始，未继续点击')
            print('[狮王] 正在核对本期贡献，请保持游戏在后台，暂勿切换游戏页面。', flush=True)
            data = ui.read_period(task_runner.counter_snapshot)
            campaign.period(data)
            if campaign.counter_identity(data) != identity:
                raise decoded.DecodeError('贡献核对前后身份或期数不一致')
            return data
        except ScorePageChanged:
            if attempt or not farm_visible(ui.frame()):
                raise
            print('[狮王] 已回到农场，重新核对一次贡献。', flush=True)
        except BackgroundInputBlocked:
            if attempt:
                raise
            print('[狮王] 已暂停核对贡献，等待游戏回到后台。', flush=True)
        finally:
            ui.close()


def verify_empty_progress(saved, ui=None, read=decoded.snapshot, *, persist=True):
    """108 sometimes saves an explicit empty tk_c on a freshly accepted UP."""
    if saved['identity']['packageVersion'] != '108':
        return
    task = saved['readyTask']
    proof = [saved['readyPersonalUid'], task['target']]
    previous = None
    for index in range(2):
        data = read()
        if campaign.counter_identity(data) != saved['identity']:
            raise decoded.DecodeError('核对起始进度时本人身份改变')
        row = acquisition.personal(task, data)
        if row['uid'] != proof[0]:
            raise decoded.DecodeError('核对起始进度时个人任务实例改变')
        if row['extra'].get('tk_c') != '':
            return
        pending = [p for p in data['familyContext'].get('personalTasks') or [] if p.get('status') in (1,2)]
        stamp = data.get('capturedAt')
        if (str(row['extra'].get('status'))!='1' or not isinstance(stamp,str) or not stamp
                or previous is not None and stamp<=previous or len(pending)!=1
                or any(pending[0].get(k)!=v for k,v in dict(uid=row['uid'],slotUid=task['uid'],
                    taskItemId=task['taskItemId'],target=task['target'],status=1).items())
                or pending[0].get('deadlinePassed') is True):
            raise decoded.DecodeError('未取得同一份个人任务的两次有效空进度记录')
        previous = stamp
        if not index:
            time.sleep(.35)
    saved['emptyProgressProof'] = proof
    if persist:
        acquisition.save(saved)


def resume_on_farm(saved, task, data, ui, goal):
    """An already accepted UP needs no board navigation from a verified farm."""
    from tools.enter_farm import farm_visible
    ctx = data['familyContext']
    if (task.get('canUpgrade') is not False or task.get('isUpgraded') is not True
            or not acquisition.owned(task, ctx) or not acquisition.matches_goal(task, goal)
            or not acquisition.suitability(task, ctx)[0] or not acquisition.executable(task, ctx)):
        return False
    if not farm_visible(ui.frame()):
        return False
    time.sleep(.25)
    if not farm_visible(ui.frame()):
        raise decoded.DecodeError('农场页面已变化，未打开任务板或操作游戏')
    person = acquisition.personal(task, data)
    ready = dict(saved, status='ready', readyTask=task, readyPersonalUid=person['uid'],
                 returned_to_farm=True)
    # Bind again from an independent, current personal record. The visual
    # check alone cannot establish ownership or authorize a second dispatch.
    verify_empty_progress(ready, persist=False)
    current = lion_wait.read_fresh(task_runner.counter_snapshot)
    if campaign.counter_identity(current) != saved['identity']:
        raise decoded.DecodeError('核对农场期间账号、期数或版本改变')
    tasks = current['familyContext'].get('personalTasks')
    if not isinstance(tasks, list) or any(type(p.get('status')) is not int or p['status'] not in (1,2,3,4) for p in tasks):
        raise decoded.DecodeError('个人任务列表不完整，未操作游戏')
    active = [p for p in tasks if p['status'] in (1, 2)]
    if len(active) != 1 or active[0].get('uid') != person['uid']:
        raise decoded.DecodeError('当前个人任务与已接槽位不一致，未操作游戏')
    lion.bind(current, selected=ready)
    saved.update(ready)
    acquisition.save(saved)
    print(f"[狮王] 已在农场，继续本人已接的 {task['slot']} 号 UP，跳过看板导航。", flush=True)
    return True


def selection_snapshot(record, entry):
    """Only warm a missing board before selection, never during a pending payment."""
    try:
        return lion_wait.read_fresh(task_runner.full_snapshot)
    except decoded.FamilyNotLoaded:
        pass
    if entry.get('acquisitionId'):
        prior = campaign.acquisition_record(record, entry)
        if any(a.get('status') != 'confirmed' for a in prior['actions']):
            raise decoded.DecodeError('选取仍有待核对操作，请先手动打开原任务页，未导航或重发')
    from tools.enter_farm import farm_visible
    from tools.enter_restaurant import restaurant_visible
    from tools.lion_task_ui import LionUI
    lion_wait.background(record['seasonEndsUnix'], record, campaign.save)
    if campaign.counter_identity(lion_wait.read_fresh(decoded.snapshot)) != record['identity']:
        raise decoded.DecodeError('打开看板前本人、家族、期数或版本改变')
    ui = LionUI(campaign.round_folder(record, entry) / 'selection_ui')
    try:
        frame = ui.frame()
        if not (farm_visible(frame) or restaurant_visible(frame) or ui.board_visible()):
            raise decoded.DecodeError('看板未加载，请先回到农场或餐厅，未点击未知页面')
        print('[狮王] 家族看板还未加载，打开任务页更新本地数据。', flush=True)
        ui.open_board()
        ui.show_tasks()
        data = lion_wait.read_fresh(task_runner.full_snapshot)
        if acquisition.identity(data) != record['identity']:
            raise decoded.DecodeError('看板更新后本人、家族、期数或版本改变')
        ui.leave_board()
    finally:
        ui.close()
    # Never authorize the next action from a report taken before navigation.
    return lion_wait.read_fresh(task_runner.full_snapshot)


def select_round(record, entry, data):
    from tools.lion_task_ui import LionUI
    if lion_wait.background(record['seasonEndsUnix'], record, campaign.save):
        data = lion_wait.read_fresh(task_runner.counter_snapshot)
        campaign.validate(record, data)
    if entry.get('acquisitionId'):
        saved=campaign.prepare_acquisition(record,entry,data)
        if saved['status']=='ready':
            if not saved.get('returned_to_farm'):
                ui = LionUI(campaign.round_folder(record, entry)/'selection_ui')
                try:
                    ui.leave_board()
                    saved['returned_to_farm'] = True
                    acquisition.save(saved)
                finally:
                    ui.close()
            if not saved.get('emptyProgressProof'):
                verify_empty_progress(saved)
            lion.bind(lion_wait.read_fresh(task_runner.counter_snapshot),selected=saved)
            return saved['readyTask']
    else:
        data=selection_snapshot(record,entry)
        saved=campaign.prepare_acquisition(record,entry,data)
    selection.recover(saved)
    data = selection_snapshot(record,entry)
    acquisition.verify_identity(saved, data)
    acquisition.reconcile_released(saved, data)
    goal = entry.get('goal')
    task = acquisition.bound_task(saved,data)
    if task is not None:
        choice='own'
    else:
        choice, task = acquisition.choose(data,skipped=saved['skipped'],supported_only=True,goal=goal)
    if task is None and choice in ('no_candidate', 'quota_empty'):
        selection.wait_for_candidates(saved, choice, data)
        return None
    if choice=='reserved_wait' and not saved.get('managedSlotUid'):
        pending = [t for t in acquisition.reservations(data,goal) if t['slot'] not in saved['skipped']
                   and acquisition.preparable(t,data)]
        if not pending:
            selection.wait_for_candidates(saved,choice,data)
            return None
        task = min(pending,key=lambda t:t['slot'])
    if (task and acquisition.matches_goal(task,goal) and acquisition.preparable(task,data)
            and data['packageVersion']=='108'):
        from tools import lion_orders, lion_supply
        final = task.get('upgrade') or task
        detail = ''
        if final['requirement'].get('needsFeed') and (choice!='own' or task.get('canUpgrade')):
            ready,detail=lion_supply.prepare(task,data)
        elif final['requirement']['kind']=='party_takeout' and (choice!='own' or task.get('canUpgrade')):
            ui=LionUI(campaign.round_folder(record,entry)/'orders')
            try:
                if ui.board_visible():
                    ui.leave_board()
                proof,detail=lion_orders.prepare(ui,final['target'])
                saved['ordersReady']=proof
                acquisition.save(saved)
                ready=bool(proof)
            finally:
                ui.close()
        else:
            ready=True
        if not ready:
            saved.update(status='waiting',waitReason='prepare',waitDetails=detail)
            acquisition.save(saved)
            return None
    ui=LionUI(campaign.round_folder(record,entry)/'selection_ui')
    try:
        if choice == 'own' and resume_on_farm(saved, task, data, ui, goal):
            return task
        ui.recover_prepared(task if choice=='own' else None)
        ui.open_board()
        ui.show_tasks()
        chosen=selection.run(saved,ui,supported_only=True,goal=goal,campaign=True)
        ui.leave_board()
        saved['returned_to_farm']=True
        acquisition.save(saved)
        if chosen:
            verify_empty_progress(saved, ui)
        return chosen
    finally:
        ui.close()


def recover_pending(record):
    """Read back uncertain business outcomes before any unrelated navigation."""
    if record['current'] is None:
        return
    entry=record['rounds'][record['current']-1]
    if not entry.get('acquisitionId'):
        return
    saved=campaign.acquisition_record(record,entry)
    selection.recover(saved)
    if entry['status']=='executing':
        task=campaign.execution_record(record,entry)
        if task and task.get('ranchActions') and task['ranchActions'][-1]['status'] == 'intent':
            from tools import lion_ranch
            if not lion_ranch.reconcile(task, lion_ranch.observe(task['binding'], decoded.snapshot())):
                raise decoded.DecodeError('牧场或磨坊操作尚未确认，停止导航，不重复输入')
        if task and task['status'] in ('reward_intent','reward_unconfirmed','reward_claimed'):
            task_runner.execute(task)


def run(record, *, read=task_runner.counter_snapshot, select=select_round, execute=task_runner.execute,
        read_counter=refresh_period, sleep=None, goal=None):
    from tools.maa_frame_normalize import BackgroundInputBlocked
    while True:
        try:
            return _run(record, read=read, select=select, execute=execute, read_counter=read_counter,
                        sleep=sleep, goal=goal)
        except BackgroundInputBlocked:
            record.update(status='waiting',error=None,waitMessage='等待游戏回到后台')
            campaign.save(record)
            if not lion_wait.background(record['seasonEndsUnix'],record,campaign.save):
                lion_wait.checkpoint(record,campaign.save,'等待前台窗口稳定',2,
                                     deadline=record['seasonEndsUnix'],sleep=sleep)
            # Resume exclusively from a fresh read + any unresolved action.
            check_cancelled()


def _run(record, *, read, select, execute, read_counter, sleep, goal):
    record.update(status='running',error=None)
    campaign.save(record)
    try:
        while True:
            check_cancelled()
            data=lion_wait.read_fresh(read)
            value=campaign.validate(record,data)
            if record['current'] is None:
                if value['completed']>=26:
                    record.update(status='period_target',observedPeriod=value)
                    break
                if len(record['completed'])>=record['options']['max_tasks']:
                    record.update(status='run_limit',observedPeriod=value)
                    break
                if decoded.item_count(3956,data)<1:
                    record.update(status='quota_exhausted',observedPeriod=value)
                    break
                entry=campaign.new_round(record,data)
            else:
                entry=record['rounds'][record['current']-1]
            if goal:
                if entry.get('goal') not in (None,goal):
                    raise decoded.DecodeError('上次定向任务尚未结算，不能改换类型')
                entry['goal']=goal
                campaign.save(record)
            if entry['status']=='acquiring':
                chosen=select(record,entry,data)
                campaign.totals(record)
                if chosen is None:
                    saved=campaign.acquisition_record(record,entry)
                    if saved.get('waitReason')=='quota_empty':
                        record.update(status='quota_exhausted',observedPeriod=value)
                        break
                    details = saved.get('waitDetails', '')
                    message = ('等待生产和备料' if saved.get('waitReason')=='prepare' else
                               '等待本人升级的UP' if details else '等待新候选')
                    record.update(status='waiting',waitMessage=message)
                    lion_wait.checkpoint(record, campaign.save, message, record['options']['poll_seconds'],
                                         detail=details, deadline=record['seasonEndsUnix'], sleep=sleep)
                    continue
                if not acquisition.matches_goal(chosen,entry.get('goal')):
                    raise decoded.DecodeError('选取结果与本轮目标不一致，保留并暂停')
                data=lion_wait.read_fresh(read)
                task=campaign.prepare_execution(record,entry,data)
            else:
                task=campaign.execution_record(record,entry)
                if task is None:
                    raise decoded.DecodeError('本轮执行记录缺失，不重绑或接取下一任务')
            if entry.get('goal') and not acquisition.matches_goal(campaign.acquisition_record(record,entry)['readyTask'],entry['goal']):
                raise decoded.DecodeError('已有任务与定向目标不符，未执行')
            lion_wait.clear(record)
            record.update(status='executing',waitMessage=None)
            campaign.save(record)
            if execute(task) is not True:
                raise decoded.DecodeError('本轮任务未取得完成结果，不能推进下一任务')
            # Reload canonical evidence: a click return value never counts.
            task=campaign.execution_record(record,entry)
            if not task or not lion.completed_receipt(task):
                raise decoded.DecodeError('本轮缺少领奖与返回证据，不计数或接新任务')
            folder = campaign.round_folder(record,entry)/'counter_ui'
            if read_counter is refresh_period:
                prior = entry['beforePeriod']
                data=read_counter(folder,expected=(prior['completed']+1,prior['points']+task['binding']['bellReward']))
            else:
                data=read_counter(folder)
            lion_wait.clear(record)
            campaign.count_completed(record,entry,task,data)
            spent,refreshes=campaign.totals(record)
            print(f"[狮王] 已确认本期{record['observedPeriod']['completed']}/26；本循环完成{len(record['completed'])}次，"
                  f"共用礼券{spent}，刷新{refreshes}/{record['options']['max_refreshes']}。",flush=True)
            if entry.get('goal'):
                record.update(status='run_limit')
                break
        spent,refreshes=campaign.totals(record)
        lion_wait.clear(record)
        print(f"[狮王] 循环停止：{record['status']}；本期{record['observedPeriod']['completed']}/26，"
              f"本循环完成{len(record['completed'])}次，礼券{spent}，刷新{refreshes}；不购买次数或珍珠。",flush=True)
        return record
    except TaskCancelled:
        record['status']='stopped'
        raise
    except BaseException as error:
        record.update(status='blocked',error=str(error))
        raise
    finally:
        campaign.save(record)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--goal',choices=('beef','restaurant'),help='限定本次只完成一个指定类型UP，继承原循环预算')
    parser.add_argument('--tiers',type=int,nargs='+',choices=(2,20),default=[2])
    parser.add_argument('--max-refreshes',type=int,default=20)
    parser.add_argument('--budget',type=int,default=600)
    parser.add_argument('--max-tasks',type=int,default=26)
    parser.add_argument('--poll-seconds',type=int,default=60)
    args=parser.parse_args()
    if (not 1<=args.max_tasks<=26 or not 1<=args.max_refreshes<=200 or not 2<=args.budget<=10000
            or not 10<=args.poll_seconds<=3600):
        parser.error('任务1–26，刷新1–200，礼券2–10000，候选等待间隔10–3600秒')
    options=dict(tiers=sorted(set(args.tiers)),max_refreshes=args.max_refreshes,budget=args.budget,
                 max_tasks=args.max_tasks,poll_seconds=args.poll_seconds)
    if not args.apply:
        print(f'预览：狮王收获与餐厅UP连续循环；{options}；本期到26或次数耗尽停止；不点击游戏。')
        return 0
    from tools.ui_worker import workflow_lock
    from tools.task_control import stop_on_escape
    with workflow_lock(), stop_on_escape():
        initial=decoded.snapshot()
        decoded.validate(initial)
        if initial.get('packageVersion') not in decoded.VERIFIED_LION_PACKAGES:
            raise decoded.DecodeError('狮王循环仅核对客户端100、108，未发送游戏输入')
        old=campaign.active()
        if old:
            # Identity is checked without asking a stale board to authorize input.
            ctx=initial.get('familyContext') or {}
            identity={k:ctx.get(k) for k in ('selfUid','familyUid','season')}
            identity['packageVersion']=initial['packageVersion']
            if identity!=old['identity']:
                if not campaign.can_rollover(old,identity):
                    raise decoded.DecodeError('旧循环与当前本人／家族／期数不符，旧轮次未清不能跨期')
            else:
                campaign.check_options(old,options)
                if args.goal and old.get('current') is not None:
                    prior = old['rounds'][old['current']-1]
                    if prior.get('goal') not in (None,args.goal):
                        raise decoded.DecodeError('上次定向任务尚未结算，保留原任务')
                    if prior['status']=='executing':
                        selected=campaign.acquisition_record(old,prior)
                        if not acquisition.matches_goal(selected['readyTask'],args.goal):
                            raise decoded.DecodeError('本人已有其他执行中任务，请先从连续执行恢复')
                recover_pending(old)
                # A live round already has a confirmed starting score. Resume its
                # own receipt without navigating away from the current farm UI.
                if (old['current'] is not None and old['rounds'][old['current']-1]['status'] == 'executing'
                        and old['options'] == options):
                    campaign.validate(old, lion_wait.read_fresh(task_runner.counter_snapshot))
                    run(old,goal=args.goal)
                    return 0
        data=refresh_period(campaign.ROOT/'startup_counter')
        record=campaign.begin(data,options)
        print(f"[狮王] 当前贡献次数{data['family']['period']['completed']}/26；只接已支持产物且指定员工已上阵的UP。",flush=True)
        run(record,goal=args.goal)
        return 0


if __name__=='__main__':
    raise SystemExit(main())
