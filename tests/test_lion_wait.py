import json
from pathlib import Path
import tempfile
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch

from tools import decoded_runtime as decoded, lion_wait as waits, lion_ranch as ranch
from tools.task_control import TaskCancelled


class LongRunTests(TestCase):
    def test_both_launchers_preserve_lion_actions_and_explicit_limits(self):
        from agent import task_settings
        from tools import hud_task_runner as hud, prepare_maa_ui as mfa
        entries = {'RunFarmReset':'run_farm_reset.py', 'RunLionRestaurant':'run_lion_restaurant.py', 'RunLionLoop':'run_lion_loop.py', 'RunLionAcquisition':'run_lion_acquisition.py',
                   'RunOwnLionUP':'run_lion_task.py'}
        with tempfile.TemporaryDirectory() as folder, patch.object(mfa.shutil, 'copytree'), \
                patch('agent.production_actions.run_cycle_worker', return_value=True) as worker:
            path = Path(folder)
            (path / 'MFAAvalonia.exe').touch()
            mfa.prepare(path)
            config = json.loads((path / 'interface.json').read_text(encoding='utf-8'))
            self.assertLessEqual(set(entries), {task['entry'] for task in config['task']})
            for entry, script in entries.items():
                opts = {k:task_settings.option_default(v) for k,v in task_settings.task_options(entry).items()}
                if entry == 'RunLionLoop':
                    opts['狮王循环参数']['maximum'] = '1'
                self.assertTrue(hud.execute(hud.make_request(entry, opts)))
                self.assertEqual(worker.call_args.kwargs['script'], script)
                args = worker.call_args.args[0]
                if entry == 'RunLionLoop':
                    self.assertEqual(args[args.index('--max-tasks') + 1], '1')
                    self.assertEqual(args[args.index('--tiers') + 1], '2')
                    self.assertNotIn('--goal', args)
                    for label, code in (('只完成一个牛肉UP','beef'), ('只完成一个餐厅UP','restaurant')):
                        opts['狮王运行目标']=label
                        self.assertTrue(hud.execute(hud.make_request(entry, opts)))
                        args=worker.call_args.args[0]
                        self.assertEqual(args[args.index('--goal')+1],code)
                        self.assertEqual(args[args.index('--tiers')+1],'2')

    def test_wait_checkpoint_reused_and_wake_never_exceeds_deadline(self):
        record = dict(binding=dict(deadlineUnix=300))
        save = Mock()
        sleep = Mock()
        with patch('time.time', return_value=100), patch('time.monotonic', return_value=10):
            waits.checkpoint(record, save, '磨坊', 90, sleep=sleep)
            self.assertEqual(record['wait']['wakeUnix'], 190)
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [30,30,30])
        with patch('time.time', return_value=190):
            waits.checkpoint(record, save, '磨坊', 3600, sleep=sleep)
        self.assertEqual(record['wait']['startedUnix'], 100)
        self.assertEqual(record['wait']['wakeUnix'], 300)
        waits.clear(record)
        self.assertNotIn('wait', record)

    def test_sleep_resume_beyond_deadline_or_cancel_stops_before_action(self):
        record = dict(binding=dict(deadlineUnix=300))
        clock = [100]
        with patch('time.time', side_effect=lambda: clock[0]):
            with self.assertRaises(decoded.DecodeError):
                waits.checkpoint(record, Mock(), '生长', 180, sleep=lambda _: clock.__setitem__(0, 305))
            self.assertEqual(record['wait']['checkedUnix'], 100)
        with self.assertRaises(TaskCancelled):
            waits.checkpoint(record, Mock(), '生长', 90, deadline=2**32, sleep=Mock(side_effect=TaskCancelled()))

    def test_transport_backoff_is_bounded_and_does_not_retry_semantic_errors(self):
        read = Mock(side_effect=[decoded.TransientDecodeError(), decoded.TransientDecodeError(), 42])
        with patch('time.sleep') as sleep:
            self.assertEqual(waits.read_fresh(read), 42)
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [2,5])
            for error, count in [(decoded.DecodeError(), 1), (decoded.TransientDecodeError(), 4),
                                 (TaskCancelled(), 1)]:
                read = Mock(side_effect=error)
                with self.assertRaises(type(error)):
                    waits.read_fresh(read)
                self.assertEqual(read.call_count, count)

    def test_failed_readback_or_cancel_never_repeats_input(self):
        for error in [decoded.DecodeError(), TaskCancelled()]:
            record = dict(binding={})
            history = []
            send = Mock()
            with patch.object(ranch.lion, 'save', side_effect=lambda x:history.append(deepcopy(x))), \
                    patch.object(decoded, 'snapshot', side_effect=error), patch('time.sleep'):
                with self.assertRaises(type(error)):
                    ranch.perform(record, 'feed', {}, send)
                self.assertEqual(history[0]['ranchActions'][0]['status'], 'intent')
                with self.assertRaises(decoded.DecodeError):
                    ranch.perform(record, 'feed', {}, send)
                send.assert_called_once()

    def test_decoder_restart_after_single_input_retries_only_the_read(self):
        send = Mock()
        record = dict(binding={})
        with patch.object(ranch.lion, 'save'), patch('time.sleep'), \
                patch.object(decoded, 'snapshot', side_effect=[decoded.TransientDecodeError(), {}]), \
                patch.object(ranch, 'observe', return_value={'feed':2}), \
                patch.object(ranch, 'reconcile', return_value=True):
            self.assertEqual(ranch.perform(record, 'feed', {}, send), {'feed':2})
        send.assert_called_once()

    def test_network_timeout_never_confirms_relaunch(self):
        import numpy as np
        ui = Mock()
        for height in (1348,1358):
            frame=np.zeros((height,720,3),np.uint8)
            self.assertFalse(waits.network_timeout(ui,frame))
            frame[885:962,251:469]=(10,210,255)
            ui.text.side_effect=['系统提示','网络超时，请重新登录。','确定']
            with self.assertRaisesRegex(decoded.DecodeError,'重开窗口'):
                waits.require_online(ui,frame)
            ui.text.side_effect=['系统提示','其他操作，请确认。']
            waits.require_online(ui,frame)
            ui.text.side_effect=['系统提示','网络超时，请重新登录。','取消']
            waits.require_online(ui,frame)
        self.assertFalse(waits.network_timeout(ui,None))
        self.assertFalse(waits.network_timeout(ui,object()))
        ui.click_label.assert_not_called()

    def test_wechat_foreground_not_a_wait_condition(self):
        window=dict(hwnd=123,visible=True,minimized=False)
        with patch('tools.game_launcher.game_windows', return_value=[window]), \
                patch('tools.maa_frame_normalize._foreground_window',return_value=456), \
                patch.object(waits.time,'sleep',side_effect=AssertionError('chat paused')):
            self.assertFalse(waits.background(2**32))

    def test_background_transition_only_withdraws_unsent_intent(self):
        from tools.maa_frame_normalize import BackgroundInputBlocked
        for state, keep in (({},False),({'confirmation':'intent'},True)):
            record=dict(actions=[dict(status='intent',**state)])
            save=Mock()
            send=Mock(side_effect=BackgroundInputBlocked())
            with self.assertRaises(BackgroundInputBlocked):
                waits.send_once(record,record['actions'],save,send)
            self.assertEqual(len(record['actions']),int(keep))
            self.assertEqual(save.called, not keep)
            send.assert_called_once()
