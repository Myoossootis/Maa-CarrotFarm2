"""Pure read-only Lion King readiness review. Never authorizes UI input."""
from datetime import datetime, timezone

from tools import decoded_runtime as decoded, lion_acquisition as acquisition


def review(snapshot, *, now=None):
    result = dict(executionEnabled=False, periodTarget=26, completed=None, blockers=[], ownTasks=[],
                  candidates=[], excluded={}, next='只读刷新狮王任务',
                  capturedAt=snapshot.get('capturedAt') if isinstance(snapshot, dict) else None)
    try:
        if not isinstance(snapshot, dict) or snapshot.get('readOnly') is not True or snapshot.get('source') != 'local_client_cache':
            raise ValueError('需要本地只读解码快照')
        captured = datetime.fromisoformat(snapshot['capturedAt'].replace('Z', '+00:00'))
        if captured.tzinfo is None:
            raise ValueError('快照时间缺少时区')
        age = (datetime.now(timezone.utc).timestamp() if now is None else now) - captured.timestamp()
        if not -2 <= age <= 10:
            raise ValueError('快照超过10秒或时钟异常，旧记录不用于选择任务')
        context, board = snapshot.get('familyContext'), snapshot.get('family')
        if not isinstance(context, dict) or any(type(context.get(k)) is not int or context[k] <= 0 for k in ('selfUid', 'familyUid', 'season')):
            raise ValueError('本人UID、家族或期数未确认')
        tasks = board.get('tasks', []) if isinstance(board, dict) else []
        known = [t for t in tasks if isinstance(t, dict) and not (
            t.get('status') == 'unknown' and t.get('cacheConflict') is True and t.get('uid') is None
            and t.get('taskItemId') is None and t.get('conflictingUids'))]
        if (len(tasks) != 90 or any(not isinstance(t, dict) or type(t.get('slot')) is not int for t in tasks)
                or any(type(t.get('uid')) is not int for t in known)
                or {t['slot'] for t in tasks} != set(range(1, 91)) or len({t['uid'] for t in known}) != len(known)):
            raise ValueError('狮王看板必须是90个唯一槽位及任务UID')
        staff = context.get('staff')
        if not isinstance(staff, list) or any(not isinstance(s, dict) or type(s.get('itemId')) is not int for s in staff):
            raise ValueError('员工拥有列表未读取')
        result.update(selfUid=context['selfUid'], familyUid=context['familyUid'], season=context['season'])
        counter=board.get('period')
        current_time=datetime.now(timezone.utc).timestamp() if now is None else now
        if (isinstance(counter,dict) and counter.get('source')=='shared_3921_and_3972'
                and counter.get('selfUid')==context['selfUid'] and counter.get('season')==context['season']
                and counter.get('status')==1 and type(counter.get('endsUnix')) is int and counter['endsUnix']>current_time
                and type(counter.get('completed')) is int and 0<=counter['completed']<=26):
            result['completed']=counter['completed']
        else:
            result['blockers'].append('本期贡献次数未读取；循环启动会进入贡献页核对，不由剩余次数推算')
        result['blockers'].append('本页仅检查；实际执行入口为自动运行设置中的“狮王连续循环（收获与餐厅UP）”')
        for task in tasks:
            if task.get('cacheConflict'):
                result['blockers'].append(f"槽位{task['slot']}有多份缓存，保留并跳过")
                continue
            acceptor, upgrader = task.get('acceptor'), task.get('upgrader')
            if acceptor is not None and (not isinstance(acceptor, dict) or type(acceptor.get('uid')) is not int or acceptor['uid'] <= 0):
                raise ValueError('任务接取人身份无效')
            if upgrader is not None and (not isinstance(upgrader, dict) or type(upgrader.get('uid')) is not int or upgrader['uid'] <= 0):
                raise ValueError('任务升级人身份无效')
            own = acceptor is not None and acceptor['uid'] == context['selfUid']
            final = task.get('upgrade') if task.get('canUpgrade') is True else task
            if not isinstance(final, dict):
                raise ValueError('升级后的任务定义未知')
            if any(not isinstance(t.get('requirement') or {}, dict) for t in (task, final)):
                raise ValueError('任务条件格式未知')
            reason = ('other_acceptor' if acceptor and not own else
                      'other_upgrader_reserved' if not own and upgrader and upgrader['uid'] != context['selfUid'] else
                      'not_unclaimed' if not own and task.get('status') != 'unclaimed' else
                      'not_rare' if not own and final.get('isRare') is not True else None)
            if reason:
                result['excluded'][reason] = result['excluded'].get(reason, 0) + 1
                continue
            row = {key: task.get(key) for key in ('slot', 'uid', 'taskItemId', 'text', 'bellReward', 'progress', 'canUpgrade', 'upgradeItemId')}
            row['selfUpgraded'] = acquisition.self_upgraded(task, context)
            row['priority'] = row['selfUpgraded'] and not own and task.get('deadlinePassed') is not True and (
                task.get('requirement') or {}).get('kind') in ('harvest', 'party_takeout')
            row['blockers'] = []
            requirement = final.get('requirement') or {}
            kind = requirement.get('kind')
            row['requirement'] = requirement
            if (kind not in ('harvest', 'party_takeout')
                    or (task.get('requirement') or {}).get('kind') == 'star_orders'):
                row['blockers'].append('跳过星级和未知条件')
            if task.get('deadlinePassed') is True:
                row['blockers'].append('任务已超时，保留本人任务，不自动放弃')
            if own and not (task.get('progress') or {}).get('available'):
                row['blockers'].append('本人任务进度未知，不能按0或完成处理')
            if kind in ('harvest', 'party_takeout'):
                owned = [s for s in staff if s['itemId'] == requirement.get('staffItemId')]
                row['staffOwned'] = bool(owned)
                expected = {5} if kind == 'party_takeout' else {12, 284, 285, 17, 723, 28, 286}
                row['staffOnDuty'] = any(p.get('buildingItemId') in expected for s in owned for p in s.get('posts', []))
                if not owned:
                    row['blockers'].append('未拥有指定UP员工')
                elif not row['staffOnDuty']:
                    row['blockers'].append('指定UP员工未在所需区域上阵；不能静默换人')
                from tools.lion_task_operation import supports
                if not supports(final) or (kind == 'party_takeout' and snapshot.get('packageVersion') != '108'):
                    row['blockers'].append('该版本的任务条件或最终奖励尚不支持自动执行')
                elif not own and not row['blockers'] and snapshot.get('packageVersion') == '108':
                    reason = acquisition.production_blocker(task, snapshot)
                    if reason:
                        row['blockers'].append(reason)
            (result['ownTasks'] if own else result['candidates']).append(row)
        acquisition.current_owner(tasks, context)
        result['candidates'].sort(key=lambda r: (not r['priority'], bool(r['blockers']), r['slot']))
        if result['completed'] == result['periodTarget']:
            result.update(candidates=[], next='本期已完成 26 次，不再选取新任务')
        elif result['ownTasks']:
            result['next'] = '优先核对本人已接任务；不接新任务'
        elif result['candidates'] and result['candidates'][0]['priority']:
            first = result['candidates'][0]
            result['next'] = ('本人升级的UP暂时无法执行，等待条件满足，不接普通任务或刷新'
                              if first['blockers'] else f"优先核对本人升级的{first['slot']}号UP")
        elif result['candidates']:
            result['next'] = '核对候选UP的升级后条件、费用与执行能力'
        else:
            result['next'] = '无合格候选；等待任务变化，不抢他人升级任务'
    except (ValueError, TypeError, KeyError, AttributeError, decoded.DecodeError) as error:
        result.update(ownTasks=[], candidates=[], excluded={}, next='看板信息待核对，暂不推荐任务')
        result['blockers'].append(str(error))
    return result


def lines(result):
    completed=result.get('completed')
    text = ['狮王检查（只读，不接取／升级／提交）',
            f"每期目标26；已完成：{'未核对' if completed is None else completed}；期数：{result.get('season', '未确认')}",
            f"本人任务 {len(result['ownTasks'])}；待评估候选 {len(result['candidates'])}", result['next'], '']
    for row in result['ownTasks'] + result['candidates']:
        text.append(f"槽位{row['slot']}  编号{row['taskItemId']}  {row['text']}")
        text.extend('  · ' + reason for reason in row['blockers'])
    text += ['', '排除统计：' + str(result['excluded']), '', '执行阻塞：']
    text.extend('· ' + reason for reason in result['blockers'])
    return '\n'.join(text)
