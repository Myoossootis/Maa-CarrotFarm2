"""Local desktop protocol. The renderer never supplies commands or filesystem paths."""
import base64
from concurrent.futures import ThreadPoolExecutor
import os
import queue
import time

from agent import task_settings as settings
from tools import decoded_runtime as decoder, desktop_watch, farm_hud as hud, lion_loop_operation as loop, lion_workflow
from tools.hud_task_runner import make_request
from tools.desktop_protocol import serve


def ledger():
    try:
        record = loop.active()
        if not record:
            return {}
        p = record['observedPeriod']
        spent, refreshes = loop.totals(record)
        return dict(season=p['season'], count=p['completed'], points=p['points'], spent=spent,
                    refreshes=refreshes, completed=len(record['completed']), current=record['current'],
                    details=loop.summary().splitlines()[1:])
    except (RuntimeError, OSError, KeyError, TypeError, IndexError, ValueError) as exc:
        return dict(error=f'循环记录不可用，请保留记录并检查。{exc}')


def preview_png(payload):
    import cv2
    import numpy as np
    image = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError('监控画面解码失败')
    return base64.b64encode(cv2.imencode('.png', image)[1]).decode('ascii')


def project(data, full=False):
    result = dict(stats=hud.farm_status(data)[:5], orders=hud.order_rows(data), posts=hud.post_rows(data),
                  inventory=hud.inventory_rows(data), version=data['packageVersion'],
                  overview=desktop_watch.overview(data), capturedAt=data['capturedAt'])
    if full and not data.get('family'):
        result['lion'] = dict(next='共享看板尚未加载完整，已单独读取个人任务。', blockers=[], rows=[],
                              completed=None)
    elif full:
        if data['packageVersion'] not in decoder.VERIFIED_LION_PACKAGES:
            result['lion'] = dict(next='当前游戏版本未核对，不评估候选。', blockers=[], rows=[], completed=None)
            return result
        review = lion_workflow.review(data)
        result['lion'] = dict(next=review['next'], completed=review['completed'],
                              blockers=[s for s in review['blockers'] if not s.startswith('本页仅检查')],
                              rows=[dict(slot=row['slot'], id=row['taskItemId'], text=row['text'], blockers='，'.join(row['blockers']),
                                         kind='本人升级' if row['selfUpgraded'] and key == 'candidates' else label)
                                    for label, key in [('本人', 'ownTasks'), ('待评估', 'candidates')]
                                    for row in review[key]])
    return result


def report(full):
    if not full:
        return decoder.snapshot()
    try:
        data = decoder._request_report('all')
    except decoder.FamilyNotLoaded:
        # An incomplete board must never imply zero personal tasks or an empty season.
        return decoder.snapshot()
    decoder.validate(data)
    return data


def snapshot(full):
    return project(report(full), full)


def open_game():
    from tools.game_launcher import request_open
    from tools.ui_worker import workflow_lock
    with workflow_lock():
        return request_open()


class Desktop:
    def __init__(self):
        self.catalog = hud.load_interface()
        self.tasks = hud.templates(self.catalog)
        self.run = hud.TaskRun()
        self.monitor = None
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.pending = None
        self.watch = self.reading_watch = None
        self.check_time = 0
        self.offline = os.environ.get('CARROT_DESKTOP_TEST') == '1'

    def options(self, entry):
        spec = settings.task_options(entry, self.catalog)
        values, source = settings.editor_values(entry, catalog=self.catalog)
        defaults = {key: settings.option_default(opt) for key, opt in spec.items()}
        return dict(values=values, source=source, defaults=defaults,
                    spec={k: dict(type=v['type'], description=v.get('description'),
                                  cases=[dict(name=c['name'], label=c.get('label', c['name'])) for c in v.get('cases', [])],
                                  inputs=[dict(name=i['name'], label=i.get('label', i['name'])) for i in v.get('inputs', [])])
                          for k, v in spec.items()})

    def poll(self):
        lines = self.run.poll()
        result = dict(lines=lines, phase=self.run.phase, message=self.run.message,
                      active=self.run.process is not None, entry=self.run.entry)
        if not self.offline and time.monotonic() >= self.check_time:
            result['ledger'] = ledger()
            self.check_time = time.monotonic() + (3 if self.run.active else 10)
        if self.pending and self.pending.done():
            future, self.pending = self.pending, None
            reader, self.reading_watch = self.reading_watch, None
            if reader is not None and reader is not self.watch:
                result['discarded'] = True
            else:
                try:
                    payload = future.result()
                    if isinstance(payload, dict):
                        decoder.validate_timestamp(payload.get('capturedAt'))
                    if reader:
                        reader.schedule(payload['overview'])
                    result['background'] = payload
                except Exception as exc:
                    result['readError'] = str(exc)[:500]
                    if reader:
                        if isinstance(exc, decoder.TransientDecodeError):
                            reader.schedule(None)
                        else:
                            self.watch = None
        if self.watch and not self.pending and self.watch.due_now():
            self._sample()
        result['tracking'] = self.watch is not None
        result['reading'] = self.pending is not None
        result['nextCheck'] = self.watch.due if self.watch and not self.pending else None
        if self.monitor:
            try:
                kind, payload = self.monitor.frames.get_nowait()
                if kind == b'E':
                    result['monitorError'] = hud.monitor_error_text(payload.decode('utf-8', 'replace'))
                    self.monitor.stop()
                    self.monitor = None
                else:
                    result['png'] = preview_png(payload)
            except queue.Empty:
                if self.monitor.process.poll() is not None:
                    self.monitor.stop()
                    self.monitor = None
                    result['monitorError'] = '画面进程已退出，请重新连接。'
        return result

    def _sample(self, full=False):
        self.reading_watch = self.watch
        self.pending = self.executor.submit(self.watch.read, report, project, full)

    def dispatch(self, action, entry=None, values=None, full=False, enabled=None):
        if action == 'init':
            return dict(tasks=self.tasks, version=self.catalog['version'], offline=self.offline,
                        settings=hud.settings_lines(self.catalog), diagnostics=hud.dev_task_names(self.catalog),
                        ledger={} if self.offline else ledger())
        if action == 'poll':
            return self.poll()
        if action in ('options', 'save', 'start'):
            if entry not in {task['entry'] for task in self.tasks}:
                raise ValueError('请选择有效的任务模板')
            if action == 'options':
                return self.options(entry)
        if self.offline:
            raise ValueError('界面测试期间已禁用游戏操作和配置写入')
        if action == 'track':
            if type(enabled) is not bool:
                raise ValueError('请指定是否开启只读跟踪')
            if not enabled:
                self.watch = None
                return True
            if self.run.process is not None or self.pending or self.monitor or self.watch:
                raise ValueError('请先结束当前操作，再启动只读跟踪。')
            self.watch = desktop_watch.Watch()
            self._sample()
            return True
        if self.watch and (action in ('start', 'open') or action == 'monitor' and full):
            raise ValueError('只读跟踪期间不启动其他操作，请先结束跟踪。')
        if action in ('pause', 'resume', 'stop'):
            getattr(self.run, action)()
        elif action in ('start', 'save'):
            if self.run.process is not None:
                raise ValueError('请先结束当前任务')
            request = make_request(entry, values)
            if request['app_version'] != self.catalog['version']:
                raise ValueError('程序已更新，请重新打开界面')
            if action == 'start' and self.pending:
                raise ValueError('请等待读取结束后开始')
            if action == 'start' and self.monitor:
                raise ValueError('请先关闭画面预览再运行任务。')
            settings.save_task(entry, values)
            if action == 'start':
                self.run.start(entry, values)
        elif action in ('read', 'open'):
            if self.pending:
                raise ValueError('正在读取，请稍候')
            if self.watch:
                self._sample(full is True)
                return True
            if action == 'open' and self.run.process is not None:
                raise ValueError('已有任务运行，不能重复打开游戏')
            self.pending = (self.executor.submit(snapshot, full is True) if action == 'read'
                            else self.executor.submit(open_game))
        elif action == 'monitor':
            if self.monitor:
                self.monitor.stop()
                self.monitor = None
            if full:
                if self.run.process is not None or self.pending:
                    raise ValueError('已有任务或读取正在进行，不能连接第二个画面控制器。')
                monitor = hud.MonitorStream(width=360)
                monitor.start()
                self.monitor = monitor
        else:
            raise ValueError('未知界面操作')
        return True

    def close(self):
        self.watch = None
        self.run.stop()
        if self.monitor:
            self.monitor.stop()
        while self.run.process is not None:
            self.run.poll()
            time.sleep(.1)
        self.executor.shutdown(wait=True, cancel_futures=True)


if __name__ == '__main__':
    serve(Desktop())
