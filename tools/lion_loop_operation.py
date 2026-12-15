"""One season-bound Lion campaign. Round receipts and budgets never reset on resume."""
from copy import deepcopy
from pathlib import Path
import time
from uuid import uuid4

from tools import decoded_runtime as decoded, lion_acquisition as acquisition, lion_task_operation as lion
from tools.employee_operation import read, unfinished_active
from tools.runtime_state import write_json

ROOT = Path(__file__).resolve().parents[1] / '.tmp/lion_loop'


def valid_id(value):
    return isinstance(value, str) and len(value) == 32 and all(c in '0123456789abcdef' for c in value)


def active(root=ROOT):
    root = Path(root)
    pointer = read(root / 'active.json')
    if pointer is None:
        return None
    if not isinstance(pointer, dict) or not valid_id(pointer.get('id')):
        raise decoded.DecodeError('狮王循环指针损坏')
    record = read(root / pointer['id'] / 'loop.json')
    if not record or record.get('id') != pointer['id'] or record.get('folder') != str(root / pointer['id']):
        raise decoded.DecodeError('狮王循环记录缺失，不能创建重复循环')
    return record


def summary(root=ROOT):
    """Read the last audited checkpoints for the HUD. Never authorize input here."""
    try:
        record = active(root)
        if not record:
            return '暂无狮王循环记录'
        period_state = record['observedPeriod']
        spent, refreshes = totals(record)
        rows = [f"上次核验  第{record['identity']['season']}期  {period_state['completed']}/26"
                f"    本轮已完成 {len(record['completed'])}    礼券 {spent}    刷新 {refreshes} 次"]
        wait = record.get('wait')
        if record['current'] is not None:
            entry = record['rounds'][record['current']-1]
            if entry['status'] == 'executing':
                task = execution_record(record, entry)
                binding = task['binding']
                rows.append(f"槽位 {binding['slot']}  {binding['productName']}  目标 {binding['target']}")
                actions = task.get('ranchActions') or []
                if actions and actions[-1]['status'] == 'confirmed':
                    state = actions[-1]['after']
                    rows.append(f"上次操作后  进度 {state['current']}/{binding['target']}    普通饲料 {state['feed']}")
                orders = task.get('orderActions') or []
                if binding.get('kind')=='party_takeout':
                    pending = task.get('delivery')
                    delivered = task.get('delivered') or []
                    if delivered:
                        rows.append(f"订单进度 {delivered[-1]['progress']}/{binding['target']}，本轮已核对 {len(delivered)} 单")
                    if pending:
                        name = '聚会' if pending['category']=='party' else '外卖'
                        rows.append(f"{name} {pending['slot']} 号已交单，等待配送和领奖")
                if (any(a['status'] == 'intent' for a in actions+orders)
                        or task['status'] in ('reward_intent', 'reward_unconfirmed')):
                    rows.append('有未确认操作，恢复时先核对回执，不重复执行')
                wait = wait or task.get('wait')
            else:
                if record.get('status') == 'waiting' and not wait and record.get('waitMessage'):
                    rows.append(record['waitMessage'])
                elif not wait:
                    rows.append('正在选取或核对任务')
        if record['status'] in ('blocked', 'stopped'):
            rows.append('已停止  ' + (record.get('error') or '保留断点，可从连续循环恢复'))
        elif wait:
            wake = wait['wakeUnix']
            when = time.strftime('%m-%d %H:%M:%S', time.localtime(wake))
            label = '计划检查' if time.time() < wake else '已到检查时间，请核对运行日志'
            rows.append(f"{wait['reason']} {wait['detail']}    {label} {when}")
        elif record['current'] is None:
            rows.append('当前没有在途轮次')
        return '\n'.join(rows)
    except (decoded.DecodeError, OSError, ValueError, IndexError, KeyError, TypeError, AttributeError):
        return '循环回执暂时无法核对，请查看运行日志'


def guard_independent():
    record = active()
    if record and record.get('current') is not None:
        raise decoded.DecodeError('狮王循环已有在途任务，请从“狮王连续循环”恢复，不能另开单任务入口')


def period(data):
    identity=counter_identity(data)
    ctx = data['familyContext']
    value = (data.get('family') or {}).get('period')
    if (not isinstance(value, dict) or value.get('source') != 'shared_3921_and_3972'
            or value.get('season') != ctx['season'] or value.get('selfUid') != ctx['selfUid']
            or value.get('status') != 1 or type(value.get('endsUnix')) is not int or value['endsUnix'] <= time.time()
            or type(value.get('completed')) is not int or not 0 <= value['completed'] <= 26
            or type(value.get('points')) is not int or value['points'] < 0):
        raise decoded.DecodeError('当前赛季本人贡献次数未确认；不由3956或累计5740推算')
    return value


def save(record):
    write_json(Path(record['folder']) / 'loop.json', record)


def validate(record, data):
    if counter_identity(data) != record['identity']:
        raise decoded.DecodeError('循环本人／家族／期数／客户端改变，保留旧轮次')
    value = period(data)
    if value['endsUnix'] != record['seasonEndsUnix']:
        raise decoded.DecodeError('狮王赛季结束时间改变，停止旧循环')
    return value


def counter_identity(data):
    decoded.validate(data)
    ctx=data.get('familyContext') or {}
    if data.get('packageVersion') not in decoded.VERIFIED_LION_PACKAGES or any(type(ctx.get(k)) is not int or ctx[k]<=0 for k in ('selfUid','familyUid','season')):
        raise decoded.DecodeError('本人计数的客户端／身份／期数未确认')
    return {**{k:ctx[k] for k in ('selfUid','familyUid','season')},'packageVersion':data['packageVersion']}


def begin(data, options, root=ROOT):
    value = period(data)
    require_ui_counter(data)
    root = Path(root)
    old = active(root)
    previous_id=None
    if old and counter_identity(data)!=old['identity'] and can_rollover(old,counter_identity(data)):
        previous_id=old['id']
        old=None
    if old:
        validate(old, data)
        check_options(old,options)
        if old['options']!=options:
            old.setdefault('limitChanges',[]).append(dict(before=deepcopy(old['options']),after=deepcopy(options)))
            old['options']=deepcopy(options)
            save(old)
        return old
    old_task = read(lion.ROOT / 'active.json')
    if old_task and lion.begin(data)['status'] != 'completed':
        raise decoded.DecodeError('早期本人UP仍有未决操作，请先恢复，不创建并行循环')
    key = uuid4().hex
    record = dict(schemaVersion=1, id=key, folder=str(root/key), identity=counter_identity(data),
                  options=deepcopy(options), seasonEndsUnix=value['endsUnix'], initialPeriod=deepcopy(value),
                  observedPeriod=deepcopy(value), completed=[], rounds=[], current=None, status='running',previousCampaignId=previous_id)
    save(record)
    write_json(root / 'active.json', dict(id=key))
    return record


def check_options(record, options):
    """Validate at preflight and again before adopting new limits in begin()."""
    previous = record['options']
    if set(previous) != set(options) or options.get('tiers') not in ([2], [20], [2, 20]):
        raise decoded.DecodeError('狮王循环配置不完整或刷新档位无效')
    limits = ('budget', 'max_refreshes', 'max_tasks')
    if record['current'] is not None:
        if previous['tiers'] != options['tiers']:
            tiers = '、'.join(str(n) for n in previous['tiers'])
            raise decoded.DecodeError(f"第{record['current']}轮仍在途，请先用原刷新档位（{tiers}礼券）恢复，结算后可换档")
        if (options['max_tasks'] < previous['max_tasks'] and options['max_tasks'] >= record['current']
                and all(options[k] >= previous[k] for k in ('budget', 'max_refreshes'))):
            # Lowering the run length after a verified external release must
            # not change the voucher tier, outstanding payments or counters.
            entry = record['rounds'][record['current'] - 1]
            if entry.get('acquisitionId') and entry['status'] == 'acquiring':
                selected = acquisition_record(record, entry)
                actions = selected['actions']
                if (selected.get('managedSlotUid') is None and selected['status'] in ('waiting', 'searching')
                        and actions and actions[-1].get('action') == 'manual_quit'
                        and all(a['status'] == 'confirmed' for a in actions)):
                    totals(record)
                    return
        if any(options[k] < previous[k] for k in limits):
            raise decoded.DecodeError(f"在途任务不能降低上限，请保留至少{previous['budget']}礼券、"
                                      f"{previous['max_refreshes']}次刷新、{previous['max_tasks']}个任务")
        return

    # Keep the season's ledger and all previous receipts. Only future rounds
    # inherit a new tier, even when the last run stopped at its task cap.
    if (len(record['completed']) != len(record['rounds'])
            or any(r['status'] != 'counted' or not r.get('acquisitionId') for r in record['rounds'])):
        raise decoded.DecodeError('有未结算的狮王轮次，保留原记录，不更改配置')
    charged, refreshes = totals(record, budget_only=True)
    completed = len(record['completed'])
    if (options['budget'] < charged or options['max_refreshes'] < refreshes
            or options['max_tasks'] < completed):
        raise decoded.DecodeError(f'累计已用预算{charged}礼券、刷新{refreshes}次、完成{completed}个任务，请勿把上限设得更低')


def counter_values(value):
    return {k:value[k] for k in ('season','selfUid','completed','points')}


def require_ui_counter(data):
    """Accept two independent local reads or a verified legacy screen receipt."""
    value = period(data)
    proof = data.get('lionCounterLocal') or {}
    times = proof.get('readAt')
    if (isinstance(times,list) and len(times)==2 and all(isinstance(t,str) and t for t in times)
            and times[0]<times[1] and times[1]==data.get('capturedAt')
            and proof.get('identity')==counter_identity(data)
            and proof.get('endsUnix')==value['endsUnix'] and proof.get('value')==counter_values(value)):
        return
    if data.get('lionCounterUi')!=counter_values(value):
        raise decoded.DecodeError('缺少本人当前贡献行的次数／积分核对，不能按旧计数启动或推进')


def can_rollover(record,identity):
    return (record['current'] is None and record['status'] in ('period_target','quota_exhausted','run_limit')
        and all(r['status']=='counted' for r in record['rounds'])
        and all(identity.get(k)==record['identity'][k] for k in ('selfUid','familyUid','packageVersion'))
        and type(identity.get('season')) is int and identity['season']>record['identity']['season'])


def round_folder(record, entry):
    if type(entry.get('number')) is not int or not 1 <= entry['number'] <= len(record['rounds']):
        raise decoded.DecodeError('循环轮次编号损坏')
    return Path(record['folder']) / 'rounds' / f"{entry['number']:04d}"


def acquisition_record(record, entry):
    folder = round_folder(record, entry)
    if entry.get('source') == 'legacy_acquisition':
        root = acquisition.ROOT
    elif entry.get('source') == 'campaign':
        root = folder / 'acquisition'
    else:
        raise decoded.DecodeError('选取记录来源未知')
    key = entry.get('acquisitionId')
    if not valid_id(key):
        raise decoded.DecodeError('循环选取记录ID损坏')
    result = read(root/key/'acquisition.json')
    if not result or result.get('id') != key or result.get('folder') != str(root/key) or result.get('identity') != record['identity']:
        raise decoded.DecodeError('循环选取记录身份／路径不符')
    return result


def totals(record, *, budget_only=False):
    spent = refreshes = charged = 0
    for entry in record['rounds']:
        if entry.get('acquisitionId'):
            saved = acquisition_record(record, entry)
            if (type(saved.get('spent')) is not int or saved['spent']<0 or type(saved.get('refreshes')) is not int
                    or saved['refreshes']<0 or not isinstance(saved.get('actions'),list)):
                raise decoded.DecodeError('循环费用／刷新账本损坏')
            confirmed=[a for a in saved['actions'] if a.get('status')=='confirmed']
            pending=[a for a in saved['actions'] if a.get('status')=='intent']
            if (any(a.get('status') not in ('confirmed','intent') or type(a.get('cost')) is not int or a['cost']<0 for a in saved['actions'])
                    or len(pending)>1 or pending and (entry['status']=='counted' or saved['actions'][-1] is not pending[0])
                    or sum(a['cost'] for a in confirmed)!=saved['spent']
                    or sum(a.get('action')=='refresh' for a in confirmed)!=saved['refreshes']):
                raise decoded.DecodeError('循环费用与逐次确认记录不一致，不能重置或继续支出')
            charged += acquisition.budget_used(saved)
            spent += saved['spent']
            refreshes += saved['refreshes']
    if charged > record['options']['budget'] or refreshes > record['options']['max_refreshes']:
        raise decoded.DecodeError('循环费用或刷新次数超出已授权总限额，不继续输入')
    return (charged if budget_only else spent), refreshes


def new_round(record, data):
    value = validate(record, data)
    if record['current'] is not None:
        return record['rounds'][record['current']-1]
    if value['completed'] >= 26 or len(record['completed']) >= record['options']['max_tasks']:
        raise decoded.DecodeError('已达到循环停止条件，不能创建下一任务')
    entry = dict(number=len(record['rounds'])+1, status='acquiring', source='campaign', beforePeriod=deepcopy(value))
    # Import only an unfinished/selected acquisition. A historical completed
    # receipt never counts as a newly completed task in this campaign.
    if not record['rounds'] and not record.get('previousCampaignId'):
        pointer = read(acquisition.ROOT/'active.json')
        if pointer:
            if not valid_id(pointer.get('id')):
                raise decoded.DecodeError('历史选取指针损坏')
            previous = read(acquisition.ROOT/pointer['id']/'acquisition.json')
            if (not previous or previous.get('id') != pointer['id']
                    or previous.get('folder') != str(acquisition.ROOT/pointer['id'])):
                raise decoded.DecodeError('历史选取记录路径或编号不符')
            if previous.get('identity') != record['identity']:
                if not acquisition.expired_selection(previous, record['identity'], data):
                    raise decoded.DecodeError('历史选取记录与当前身份不符或尚未对账')
                entry['expiredAcquisitionId'] = pointer['id']
        if pointer and 'expiredAcquisitionId' not in entry:
            own = [t for t in data['family'].get('tasks',[]) if acquisition.owned(t,data['familyContext'])]
            pending = previous['actions'] and previous['actions'][-1]['status']=='intent'
            selected = previous.get('readyTask')
            matches = len(own)==1 and selected and selected['uid']==own[0]['uid'] and selected['taskItemId']==own[0]['taskItemId']
            if selected and not own:
                try:
                    matches=acquisition.personal(selected,data)['uid']==previous['readyPersonalUid']
                except decoded.DecodeError:
                    matches=False
            if pending or previous['status']!='ready' or matches:
                if previous['status']!='ready' and previous['options'] != {
                        k:record['options'][k] for k in ('tiers','budget','max_refreshes')}:
                    raise decoded.DecodeError('历史选取尚未完成，须先按原预算与档位恢复')
                entry.update(source='legacy_acquisition',acquisitionId=pointer['id'])
    record['rounds'].append(entry)
    record['current']=entry['number']
    record['observedPeriod']=deepcopy(value)
    save(record)  # Round identity exists before any selection UI input.
    totals(record)
    return entry


def prepare_acquisition(record, entry, data):
    validate(record,data)
    if entry.get('acquisitionId'):
        result=acquisition_record(record,entry)
        if result['status']!='ready':
            spent,refreshes=totals(record, budget_only=True)
            options=dict(tiers=record['options']['tiers'],budget=record['options']['budget']-spent+acquisition.budget_used(result),
                max_refreshes=record['options']['max_refreshes']-refreshes+result['refreshes'])
            if options!=result['options']:
                if result['actions'] and result['actions'][-1]['status']=='intent':
                    raise decoded.DecodeError('先补证原支付意图，再提高当前选取额度')
                result.setdefault('limitChanges',[]).append(dict(before=deepcopy(result['options']),after=options))
                result['options']=options;acquisition.save(result)
        return result
    spent, refreshes = totals(record, budget_only=True)
    options=dict(tiers=record['options']['tiers'],budget=record['options']['budget']-spent,
                 max_refreshes=record['options']['max_refreshes']-refreshes)
    result=acquisition.begin(data,options,round_folder(record,entry)/'acquisition')
    # A regular card manually released by the player stays out of later
    # rounds while its board identity and task definition are unchanged.
    released = set()
    for prior in record['rounds'][:entry['number']-1]:
        if not prior.get('acquisitionId'):
            continue
        previous = acquisition_record(record,prior)
        released.update((a['slot'],a['slotUid'],a['taskItemId']) for a in previous['actions']
                        if a['action']=='manual_quit' and a['status']=='confirmed')
    for row in (data.get('family') or {}).get('tasks',[]):
        if ((row['slot'],row.get('uid'),row.get('taskItemId')) in released
                and (row.get('requirement') or {}).get('kind')=='regular_harvest'
                and row['slot'] not in result['skipped']):
            result['skipped'].append(row['slot'])
    if released:
        acquisition.save(result)
    entry['acquisitionId']=result['id'];save(record)
    return result


def execution_record(record, entry):
    selected=acquisition_record(record,entry)
    root=execution_root(record,entry,selected)
    pointer=read(root/'active.json')
    if not pointer or not valid_id(pointer.get('id')):
        return None
    result=read(root/pointer['id']/'task.json')
    if not result or result.get('id')!=pointer['id'] or result.get('folder')!=str(root/pointer['id']):
        raise decoded.DecodeError('循环任务执行记录损坏')
    if any(result['binding'].get(k)!=v for k,v in record['identity'].items()):
        raise decoded.DecodeError('循环任务执行身份不符')
    if (result['binding']['slotUid']!=selected['readyTask']['uid']
            or result['binding']['personalUid']!=selected['readyPersonalUid']):
        raise decoded.DecodeError('执行记录不属于本轮选取的个人任务实例')
    return result


def execution_root(record,entry,selected):
    # Keep new Windows paths short; preserve the already selected task's
    # historical root so existing saves/claims are adopted without copying.
    return (Path(selected['folder'])/'execution' if entry['source']=='legacy_acquisition'
            else round_folder(record,entry)/'execution')


def prepare_execution(record, entry, data):
    validate(record,data)
    selected=acquisition_record(record,entry)
    if selected['status']!='ready' or not lion.supports(selected['readyTask']):
        raise decoded.DecodeError('本轮选取尚未就绪或条件执行器不支持')
    root=execution_root(record,entry,selected)
    result=execution_record(record,entry)
    if result is None:
        result=lion.begin(data,root=root,selected=selected)
        # Reuse the same strict source check after binding, before production.
        result=execution_record(record,entry)
    entry.update(status='executing',executionId=result['id'])
    save(record)
    return result


def count_completed(record, entry, receipt, data):
    after=validate(record,data)
    require_ui_counter(data)
    if entry['status']=='counted':
        return False
    if not lion.completed_receipt(receipt):
        raise decoded.DecodeError('缺少精确领奖与返回回执，不进入下一任务')
    binding=receipt['binding']
    if any(r['personalUid']==binding['personalUid'] for r in record['completed']):
        raise decoded.DecodeError('个人任务实例已计数，拒绝重复轮次')
    prior=entry['beforePeriod']
    if after['completed']!=prior['completed']+1 or after['points']!=prior['points']+binding['bellReward']:
        raise decoded.DecodeError('领奖后的本期次数／积分未恰好增加，不接下一任务')
    if binding.get('kind')=='party_takeout':
        from tools import lion_orders
        if not receipt.get('ordersReturned') or lion_orders.has_pending(receipt):
            raise decoded.DecodeError('餐厅仍有未核清的配送或领奖，保留当前轮次')
    if any(a['status'] == 'intent' for a in receipt.get('ranchActions', [])):
        raise decoded.DecodeError('牧场或磨坊尚有未确认操作，不能接下一任务')
    if unfinished_active(Path(receipt['folder'])/'production') is not None:
        raise decoded.DecodeError('上一任务仍有未决生产，保留并停止跨任务推进')
    record['completed'].append(dict(personalUid=binding['personalUid'],taskItemId=binding['taskItemId'],
        executionId=receipt['id'],slot=binding['slot'],bells=binding['bellReward']))
    entry.update(status='counted',afterPeriod=deepcopy(after))
    record.update(current=None,observedPeriod=deepcopy(after),status='running')
    totals(record);save(record)
    return True
