"""Collect completed field plans once. Only the explicit reset action may clear a repeated job."""
from pathlib import Path
import argparse
import time

from tools import decoded_runtime as d, employee_operation as employees, lion_wait
from tools.runtime_state import write_json
from tools.task_control import check_cancelled, stop_on_escape

FIELDS = ('field_1', 'field_2', 'field_3')
ROOT = Path(__file__).resolve().parents[1] / '.tmp/farm_reset'


def identity(data):
    d.validate(data)
    ctx = data.get('familyContext') or {}
    if data.get('packageVersion') != '108' or type(ctx.get('selfUid')) is not int or ctx['selfUid'] <= 0:
        raise d.DecodeError('农田复原需要核对客户端108和本人身份')
    return dict(packageVersion='108', selfUid=ctx['selfUid'])


def fresh():
    return lion_wait.read_fresh(d.snapshot)


def owner(slot, data):
    plan = employees.owner(slot, data)
    if slot not in FIELDS or not plan['employees']:
        raise d.DecodeError('农田或员工不完整')
    return [plan['buildingUid'], plan['buildingItemId'], [e['uid'] for e in plan['employees']]]


def observe(slot, data):
    plan = d.plan(slot, data)
    held = {str(p['itemId']):p['count'] for p in plan['heldProducts']}
    if len(held) != len(plan['heldProducts']) or any(type(v) is not int or v <= 0 for v in held.values()):
        raise d.DecodeError('待领物资未核清')
    return dict(identity=identity(data), owner=owner(slot, data), plan=d.plan_items(slot, data),
                held=held, stock={k:d.item_count(int(k), data) for k in held},
                busy=bool(plan.get('productionOperations') or any(p['count'] for p in plan.get('accumulated', []))),
                complete=complete(slot, data), sequence=data['storageSequence'])


def complete(slot, data):
    counts = d.progress(slot, data=data)
    return bool(counts and counts[0] == counts[1] and counts[1] > 0)


def collected(before, slot, data):
    after = observe(slot, data)
    if after['identity'] != before['identity'] or after['owner'] != before['owner']:
        raise d.DecodeError('领取前后农田或员工身份改变')
    if not before['held'] or after['held'] or after['plan'] not in ({}, before['plan']):
        return False
    return all(d.item_count(int(k), data) - before['stock'][k] >= n for k, n in before['held'].items())


def make_record(data, slots=FIELDS):
    return dict(identity=identity(data), status='running',
                fields={k:dict(source=observe(k, data), phase='inspect') for k in slots})


def check(record, slot, data):
    if identity(data) != record['identity'] or owner(slot, data) != record['fields'][slot]['source']['owner']:
        raise d.DecodeError('复原时账户、农田或员工改变')
    current = observe(slot, data)
    if current['plan'] not in ({}, record['fields'][slot]['source']['plan']):
        raise d.DecodeError('农田出现其他计划，保留原状')
    return current


def reconcile(record, slot, data):
    job = record['fields'][slot]
    current = check(record, slot, data)
    if job['phase'] == 'collect_intent':
        if not collected(job['before'], slot, data):
            raise d.DecodeError('上次领取尚未确认，保留记录，不重复领取')
        job.update(phase='collected', collectedSequence=current['sequence'])
    if job['phase'] == 'clear_intent' and current['plan']:
        raise d.DecodeError('清空计划未确认，保留记录，不重复操作')
    if not current['plan'] and not current['held'] and not current['busy']:
        job.update(phase='done', clearedSequence=current['sequence'])
    return current


def run_field(record, slot, ui, save):
    from tools import configure_field_employee as field
    job = record['fields'][slot]
    current = reconcile(record, slot, fresh())
    save(record)
    if job['phase'] == 'done':
        return
    if job['phase'] == 'inspect':
        if not current['complete'] or not current['held']:
            raise d.DecodeError(f'{slot} 尚未生产完毕，保留进行中的计划')
        def reserve(data):
            proof = check(record, slot, data)
            if not proof['complete'] or proof['plan'] != current['plan'] or proof['held'] != current['held']:
                raise d.DecodeError('领取前进度或物资发生变化，保留任务')
            job.update(phase='collect_intent', before=proof)
            save(record)
        try:
            result = field.collect_finished_slot(ui.controller, slot, tasker=ui.tasker,
                                                 required_progress=sum(current['plan'].values()), before_click=reserve)
            if not result['collected']:
                raise d.DecodeError('未确认可领物资按钮，未执行领取')
        except field.CollectionUnconfirmedError:
            if job['phase'] != 'collect_intent':
                raise
        current = reconcile(record, slot, fresh())
        save(record)
        print(f"[员工安排] {field.SLOTS[slot]['label']} 已核对入库 {job['before']['plan']}", flush=True)
    if job['phase'] == 'collected':
        def reserve_clear(data):
            state = check(record, slot, data)
            if not state['plan'] or state['held'] or state['busy']:
                raise d.DecodeError('出现新物资或在产操作，未清空计划')
            job.update(phase='clear_intent', beforeClear=state)
            save(record)
        field.reset_plan(ui.controller, ui.tasker, slot, before_reset=reserve_clear)
        reconcile(record, slot, fresh())
        save(record)
    if job['phase'] != 'done':
        raise d.DecodeError('复原结果未确认')


def run(*, apply=False, root=ROOT):
    from tools.ui_worker import workflow_lock
    from tools.lion_task_ui import LionUI
    from tools import configure_field_employee as field
    path = root / 'reset.json'
    with workflow_lock(), stop_on_escape():
        data = fresh()
        if employees.unfinished_active():
            raise d.DecodeError('已有员工操作在途，先恢复原操作')
        record = employees.read(path)
        if not record or record.get('status') == 'done':
            record = make_record(data)
        for slot in FIELDS:
            state = check(record, slot, data)
            print(f"[员工安排] {field.SLOTS[slot]['label']} {state['plan']} 可领={state['complete']}", flush=True)
        if not apply:
            return
        if not d.enabled():
            raise d.DecodeError('复原必须使用本地解码')
        save = lambda r: write_json(path, r)
        save(record)
        ui = None
        deferred = []
        try:
            for slot in FIELDS:
                check_cancelled()
                current = reconcile(record, slot, fresh())
                save(record)
                if record['fields'][slot]['phase'] == 'done':
                    continue
                if record['fields'][slot]['phase']=='inspect' and (not current['complete'] or not current['held']):
                    deferred.append(field.SLOTS[slot]['label'])
                    continue
                if not ui:
                    lion_wait.background(time.time()+1800)
                    ui = LionUI(root)
                run_field(record, slot, ui, save)
            if ui:
                field.close_employee_menu(ui.controller)
            if deferred:
                record.update(status='waiting')
                save(record)
                raise d.DecodeError('已处理可领农田，保留未完成计划 ' + '、'.join(deferred))
            data = fresh()
            for slot in FIELDS:
                state = check(record, slot, data)
                if state['plan'] or state['held'] or state['busy']:
                    raise d.DecodeError('复原后计划发生改变，停止后续输入')
            record.update(status='done')
            save(record)
            print('[员工安排] 三块农田已核对清空，未取消在产任务。', flush=True)
        finally:
            if ui:
                ui.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    run(apply=parser.parse_args().apply)
