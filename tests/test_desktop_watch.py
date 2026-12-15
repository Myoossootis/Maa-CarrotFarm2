"""Only synthetic reports, mocked window handles, and fake time. No live clients."""
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import Mock, patch

from tools import capture_current_frame_with_maa as camera
from tools import desktop_bridge as desk, desktop_watch as watch
from tools import decoded_runtime as decoder, game_launcher


def sample(now=None):
    now = int(time.time()) if now is None else now
    task = dict(uid=9733412, slotUid=9733414, taskItemId=3879, deadlineUnix=now+7200, target=172,
                status=1, progress=dict(current=50, available=True),
                requirement=dict(kind='harvest', productName='牛肉', productItemId=173))
    ranch = dict(buildingItemId=17, buildingUid=1003, targets=[], employees=[],
                 heldProducts=[dict(itemId=173,count=44),dict(itemId=12,count=1)], productionOperations='')
    mill = dict(buildingItemId=32, buildingUid=1004, targets=[], heldProducts=[],
                employees=[dict(itemId=2388,level=37)], productionOperations='',
                extra={'ops':'','status':'2','lv':'6','cd':'710','rws':'19_6'})
    stock = [dict(itemId=item, count=count) for item,count in
             [(19,0),(155,44),(156,1),(157,3),(31,0),(4030,100),(173,201),(3956,20)]]
    return dict(schemaVersion=1, mode='automation', readOnly=True, source='local_client_cache',
                capturedAt=datetime.fromtimestamp(now,timezone.utc).isoformat(), packageVersion='108',
                familyContext=dict(selfUid=897234, familyUid=897235, season=126, personalTasks=[task]),
                inventory=dict(records=stock, products=[]), orders=[], employees=dict(plans=[ranch,mill]),
                production=dict(semanticsPackageVersion='108',buildings=[dict(buildingUid=1003,
                    complete=True,slots=[dict(status='growing',timingReliable=True,productItemId=173,
                                              matureAtUnix=now+25)])]))


class WindowsOverviewTests(unittest.TestCase):
    def test_distinguish_pending_stock_and_progress_without_leaking_raw_rows(self):
        data = sample()
        decoder.validate(data)
        result = desk.project(data)
        view = result['overview']
        self.assertEqual(view['title'],'牛肉收获 UP')
        self.assertEqual((view['progress'],view['target'],view['remaining']), (50,172,122))
        self.assertEqual(view['feed'], 0)
        self.assertIn('待领 44', view['notes'][0])
        self.assertIn('甘蔗 1、土豆 2', view['notes'][1])
        self.assertEqual(view['event']['label'], '首批预计成熟')
        for private in ['9733412','9733414','897234','897235','familyContext','personalTasks','storageSequence']:
            self.assertNotIn(private,json.dumps(result))

    def test_unknown_and_expired_never_show_zero_or_done(self):
        for change in ['expired','two','incomplete','negative','future','identity','unknown','boolean']:
            data = sample(300)
            ctx = data['familyContext']
            task = ctx['personalTasks'][0]
            if change == 'expired':
                task['deadlineUnix'] = 300
            elif change == 'two':
                ctx['personalTasks'].append(task.copy())
            elif change == 'incomplete':
                task['progress'].update(available=False, current=None)
            elif change == 'negative':
                task['progress']['current'] = -1
            elif change == 'future':
                task['progress']['current'] = 173
            elif change == 'identity':
                ctx['selfUid'] = 0
            elif change == 'boolean':
                task['status'] = True
            else:
                data['packageVersion'] = '999'
            with self.subTest(change=change):
                view = watch.overview(data, now=300)
                self.assertIsNone(view['remaining'])
                self.assertIsNone(view['progress'])
                self.assertIsNone(view['event'])

    def test_confirmed_final_harvest_can_exceed_target_without_proving_reward(self):
        data = sample(1000)
        task = data['familyContext']['personalTasks'][0]
        task.update(status=2, progress=dict(current=184, available=True))
        view = watch.overview(data, now=1000)
        self.assertEqual((view['progress'], view['target'], view['remaining']), (184, 172, 0))
        self.assertIn('领奖结果待核对', view['notes'][0])
        self.assertIsNone(view['event'])
        task['progress']['current'] = 2**53
        self.assertIsNone(watch.overview(data, now=1000)['progress'])

    def test_mill_due_does_not_confirm_output_or_change_a_production_plan(self):
        data = sample(1000)
        data['inventory']['records'][4]['count'] = 45
        data['employees']['plans'][1]['productionOperations'] = '546_480'
        before = json.dumps(data)
        self.assertEqual(watch.overview(data, now=1000)['event'], dict(at=1005,label='磨坊预计出料'))
        view = watch.overview(data, now=1005)
        self.assertIn('待核对产出', view['notes'][1])
        self.assertEqual(view['feed'], 0)
        self.assertEqual(json.dumps(data),before)

    def test_shared_cache_unavailable_returns_only_fresh_personal_information(self):
        data = sample()
        with patch.object(decoder,'_request_report',side_effect=[decoder.FamilyNotLoaded(),data]) as read:
            result = desk.snapshot(True)
        self.assertEqual([c.args[0] for c in read.call_args_list], ['all','automation'])
        self.assertEqual(result['lion']['rows'], [])
        self.assertIsNone(result['lion']['completed'])
        self.assertEqual(result['overview']['progress'], 50)

    def test_evidence_required_for_restaurant_and_reward(self):
        data = sample(300)
        task = data['familyContext']['personalTasks'][0]
        task.update(requirement={'kind':'party_takeout'},target=6,progress=dict(available=True,current=2))
        self.assertIn('不完整', watch.overview(data, now=300)['notes'][0])
        task['progress']['current'] = 6
        self.assertIn('不同步',watch.overview(data, now=300)['notes'][0])
        task['status'] = 2
        self.assertIn('领奖结果待核对',watch.overview(data, now=300)['notes'][0])

    def test_restaurant_projection_shares_recipe_and_quota_checks_with_runner(self):
        from test_lion_restaurant import restaurant_board
        board = restaurant_board()
        data = sample()
        task = data['familyContext']['personalTasks'][0]
        task.update(requirement={'kind':'party_takeout'},target=6,progress=dict(available=True,current=0))
        data.update(orders=board['orders'], orderCapacity=board['orderCapacity'])
        for order in data['orders']:
            for item in order['costs']:
                item['name'] = {14:'番茄',154:'小麦',15:'其他'}[item['itemId']]
        data['inventory']['records'].extend([dict(itemId=14,count=214),dict(itemId=154,count=338)])
        decoder.validate(data)
        view = desk.project(data)['overview']
        self.assertIn('6 / 6',view['notes'][0])
        self.assertIn('可用次数待核对',view['notes'])
        self.assertIn('番茄 136、小麦 12',view['notes'][-1])

    def test_waits_are_bounded_and_derived_from_events_not_input(self):
        reader = watch.Watch()
        self.assertEqual(reader.schedule({'expires':2000},now=100), 160)
        self.assertEqual(reader.schedule({'event':{'at':120}},now=100), 121)
        self.assertEqual(reader.schedule({'expires':101},now=100), 105)
        self.assertEqual([reader.schedule(None,now=100) for _ in range(5)], [115,130,160,220,220])
        self.assertEqual(reader.schedule({},now=100),160)
        self.assertEqual(reader.schedule(None,now=100),115)

    def test_forward_and_backward_clock_changes_do_not_extend_wait(self):
        reader = watch.Watch()
        with patch.object(watch.time,'monotonic',return_value=500):
            reader.schedule({},now=1000)
        for wall,steady,ready in [(1001,501,False), (999,560,True), (4600,502,True)]:
            with patch.object(watch.time,'time',return_value=wall), \
                    patch.object(watch.time,'monotonic',return_value=steady):
                self.assertIs(reader.due_now(),ready)


class WatchLifecycleTests(unittest.TestCase):
    def setUp(self):
        for target, name, value in [
                (desk, 'ledger', {}), (decoder, '_request_report', sample()),
                (game_launcher, 'game_windows', [dict(hwnd=123,visible=True,minimized=True)]),
                (desk.hud,'MonitorStream',None), (desk,'open_game',None)]:
            swap = patch.object(target, name, return_value=value)
            setattr(self,name,swap.start())
            self.addCleanup(swap.stop)
        self.ui = desk.Desktop()
        self.ui.offline = False
        self.addCleanup(self.ui.close)

    def step(self):
        if self.ui.pending:
            self.ui.pending.exception(timeout=5)
        return self.ui.poll()

    def test_explicit_start_no_auto_launch_no_preview_no_game_input(self):
        self.ui.dispatch('init')
        self.step()
        self.game_windows.assert_not_called()
        self._request_report.assert_not_called()
        for flag in [1,0,'yes',None]:
            with self.assertRaises(ValueError):
                self.ui.dispatch('track',enabled=flag)
        self.ui.dispatch('track',enabled=True)
        result = self.step()
        self.assertTrue(result['tracking'])
        self.assertGreater(result['nextCheck'], time.time())
        self.assertEqual(result['background']['overview']['remaining'],122)
        for _ in range(4):
            self.assertNotIn('background',self.step())
        self._request_report.assert_called_once_with('automation')
        for action in ('open','start','monitor','track'):
            with self.assertRaises(ValueError):
                self.ui.dispatch(action,entry='RunLionLoop',enabled=True,full=True)
        self.open_game.assert_not_called()
        self.MonitorStream.assert_not_called()
        self.assertIsNone(self.ui.run.process)
        self.ui.watch.due = 1
        self.assertTrue(self.step()['reading'])
        self.assertTrue(self.step()['tracking'])
        self.assertEqual(self._request_report.call_count,2)
        self.ui.dispatch('track',enabled=False)
        self.assertFalse(self.step()['tracking'])

    def test_explicit_board_read_stays_bound_in_tracking(self):
        self.ui.dispatch('track',enabled=True)
        self.step()
        self._request_report.side_effect = [decoder.FamilyNotLoaded(), sample()]
        self.ui.dispatch('read',full=True)
        result = self.step()
        self.assertTrue(result['tracking'])
        self.assertIn('尚未加载',result['background']['lion']['next'])
        self.assertEqual([c.args[0] for c in self._request_report.call_args_list],['automation','all','automation'])

    def test_stop_discards_late_result_and_never_rearms(self):
        done = threading.Event()
        try:
            self._request_report.side_effect = lambda mode: done.wait(4) and sample()
            self.ui.dispatch('track',enabled=True)
            self.ui.dispatch('track',enabled=False)
            with self.assertRaises(ValueError):
                self.ui.dispatch('track',enabled=True)
            done.set()
            result = self.step()
            self.assertTrue(result['discarded'])
            self.assertNotIn('background',result)
            self.assertFalse(result['reading'] or result['tracking'])
        finally:
            done.set()

    def test_completed_read_expires_during_sleep_no_backlog_after_wake(self):
        self.ui.dispatch('track',enabled=True)
        ready = self.ui.pending.result(timeout=3)
        ready['capturedAt'] = datetime.fromtimestamp(time.time()-3600, timezone.utc).isoformat()
        result = self.ui.poll()
        self.assertNotIn('background',result)
        self.assertIn('stale', result['readError'])
        self.assertTrue(result['tracking'])
        self.assertGreater(result['nextCheck'],time.time())
        self.ui.watch.due = time.time()-3000
        self._request_report.return_value = sample()
        self.assertTrue(self.ui.poll()['reading'])
        self.assertIn('background',self.step())
        for _ in range(3):
            self.assertNotIn('background', self.step())
        self.assertEqual(self._request_report.call_count, 2)

    def test_virtual_day_spans_timeout_burst_sleep_and_task_retirement(self):
        start = int(time.time())
        elapsed = 0
        clock = SimpleNamespace(time=lambda: start + elapsed, monotonic=lambda: elapsed)
        attempts = []
        failures = []

        class VirtualDate(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromtimestamp(clock.time(), tz)

        def read(mode):
            self.assertEqual(mode, 'automation')
            attempts.append(elapsed)
            if elapsed >= 3600 and len(failures) < 5:
                failures.append(elapsed)
                raise decoder.TransientDecodeError('timeout')
            data = sample(clock.time())
            data['production']['buildings'][0]['slots'] = []
            if elapsed >= 18 * 3600:
                data['familyContext']['personalTasks'] = []
            return data

        self._request_report.side_effect = read
        slept = False
        with patch.object(watch, 'time', clock), patch.object(desk, 'time', clock), \
                patch.object(decoder, 'datetime', VirtualDate):
            self.ui.dispatch('track', enabled=True)
            while True:
                result = self.step()
                self.assertTrue(result['tracking'])
                self.assertFalse(result['reading'])
                if 'readError' in result:
                    self.assertNotIn('background', result)
                else:
                    view = result['background']['overview']
                    self.assertEqual(view['progress'], 50 if elapsed < 18 * 3600 else None)
                    self.assertEqual(result['nextCheck'], clock.time() + 60)
                if elapsed >= 86400:
                    break
                elapsed = int(result['nextCheck'] - start) - 1
                self.assertFalse(self.ui.poll()['reading'])
                elapsed += 1
                if not slept and elapsed >= 9 * 3600:
                    elapsed += 3600
                    slept = True
                self.assertTrue(self.ui.poll()['reading'])
            self.ui.dispatch('track', enabled=False)
            elapsed += 86400
            self.assertFalse(self.ui.poll()['reading'])
        self.assertEqual(failures, [3600, 3615, 3645, 3705, 3825])
        self.assertEqual(attempts, sorted(set(attempts)))
        self.assertTrue(1370 <= len(attempts) <= 1390)
        self.open_game.assert_not_called()
        self.MonitorStream.assert_not_called()
        self.assertIsNone(self.ui.run.process)

    def test_identity_window_and_freshness_recovery(self):
        self.ui.dispatch('track',enabled=True)
        self.step()
        self._request_report.return_value = sample(10)
        self.ui.watch.due = 1
        self.step()
        error = self.step()
        self.assertTrue(error['tracking'])
        self.assertIn('readError',error)
        self.assertNotIn('background',error)
        self.assertGreater(error['nextCheck'], time.time())
        new = sample()
        new['familyContext']['selfUid'] += 1
        self._request_report.return_value = new
        self.ui.watch.due = 1
        self.step()
        error = self.step()
        self.assertFalse(error['tracking'])
        self.assertNotIn('background',error)
        self.ui.dispatch('track',enabled=True)
        self.step()
        self.game_windows.return_value = [dict(hwnd=111)]
        self.ui.watch.due = 1
        self.step()
        self.assertFalse(self.step()['tracking'])
        self.assertEqual(self._request_report.call_count,4)

    def test_unsupported_or_ambiguous_never_reuses_a_snapshot(self):
        for windows in [[],[dict(hwnd=1),dict(hwnd=2)]]:
            self.game_windows.return_value = windows
            self.ui.dispatch('track',enabled=True)
            result = self.step()
            self.assertFalse(result['tracking'])
            self.assertNotIn('background',result)
        self._request_report.assert_not_called()
        self.game_windows.return_value = [dict(hwnd=1)]
        self._request_report.return_value.update(packageVersion='999')
        self.ui.dispatch('track',enabled=True)
        self.assertFalse(self.step()['tracking'])


class PreviewTests(unittest.TestCase):
    def test_hidden_minimized_and_replaced_stop_capture(self):
        for windows in [[],[dict(hwnd=1, visible=True,minimized=True)],
                        [dict(hwnd=1,visible=False,minimized=False)],
                        [dict(hwnd=2,visible=True,minimized=False)]]:
            controller, stream = Mock(), BytesIO()
            with patch.object(game_launcher, 'game_windows',return_value=windows):
                camera.stream_frames(controller, stream, handle=1)
            self.assertTrue(stream.getvalue().startswith(b'E'))
            controller.post_screencap.assert_not_called()

    def test_changed_window_discards_frame_and_uses_shared_controller(self):
        class TestController(Mock):
            def __del__(self):
                pass
        controller = TestController()
        with patch.object(camera,'find_window',side_effect=[9,9,9,10]), \
                patch.object(camera,'Win32Controller',return_value=controller) as build, \
                patch.object(camera.sys,'argv',['capture']), self.assertRaisesRegex(RuntimeError,'窗口'):
            camera.main()
        build.assert_called_once_with(hWnd=9)
        controller.post_screencap.assert_called_once()

    def test_production_entry_only_selects_the_windows_workbench(self):
        root = Path(__file__).resolve().parents[1]
        launch = (root/'tools/start_automation_ui.ps1').read_text(encoding='utf8')
        self.assertIn('--launch --page lion',launch)
        main = (root/'app/main.cjs').read_text(encoding='utf8')
        self.assertNotIn('mumu',main.lower())
        self.assertIn('tools.desktop_bridge',main)
        self.assertNotIn('win.restore()',main)
