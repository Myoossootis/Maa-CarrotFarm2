"""No game discovery, capture, or input is allowed in these controller tests."""
import ast
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from maa.define import MaaWin32ScreencapMethodEnum
from tools import game_controller as game, maa_frame_normalize as frames


class WindowBindingTests(unittest.TestCase):
    def setUp(self):
        for name, value in [('require_open', 100), ('_owner', (301, 401))]:
            replacement = patch.object(game, name, return_value=value)
            setattr(self, name, replacement.start())
            self.addCleanup(replacement.stop)
        init = patch.object(game._NativeController, '__init__', return_value=None)
        self.create = init.start()
        self.addCleanup(init.stop)

    def test_only_null_input_methods_allowed(self):
        game.Win32Controller(hWnd=100)
        self.create.assert_called_once_with(hWnd=100, screencap_method=MaaWin32ScreencapMethodEnum.FramePool,
                                            mouse_method=0, keyboard_method=0)
        with self.assertRaises(TypeError):
            game.Win32Controller(hWnd=100, mouse_method=1)

    def test_window_change_before_construction_prevents_native_bind(self):
        with self.assertRaisesRegex(RuntimeError, '窗口'):
            game.Win32Controller(hWnd=101)
        self.create.assert_not_called()

    def test_changed_before_or_during_native_work_cannot_supply_a_frame(self):
        for action in ['post_connection', 'post_screencap']:
            for moment in ['before', 'during']:
                for reason in ['minimized', 'window', 'process', 'thread']:
                    with self.subTest(action=action, moment=moment, reason=reason), \
                            patch.object(game._NativeController, action) as native:
                        self.require_open.side_effect = None
                        self.require_open.return_value = 100
                        self._owner.return_value = (301, 401)
                        controller = game.Win32Controller(hWnd=100)
                        if moment == 'during':
                            job = getattr(controller, action)()
                        if reason == 'minimized':
                            self.require_open.side_effect = RuntimeError('窗口已最小化')
                        elif reason == 'window':
                            self.require_open.return_value = 101
                        else:
                            self._owner.return_value = (302, 401) if reason == 'process' else (301, 402)
                        with self.assertRaisesRegex(RuntimeError, '窗口'):
                            if moment == 'before':
                                getattr(controller, action)()
                            else:
                                job.wait().get()
                        self.assertEqual(native.call_count, int(moment == 'during'))
                        native.return_value.wait.return_value.get.assert_not_called()

    def test_passes_completed_jobs_through_unchanged(self):
        controller = game.Win32Controller(hWnd=100)
        with patch.object(game._NativeController, 'post_screencap') as native:
            completed = controller.post_screencap().wait()
            self.assertIs(completed, native.return_value.wait.return_value)
            native.return_value.wait.assert_called_once_with()

    def test_capture_cannot_authorize_input_on_another_handle(self):
        controller = SimpleNamespace(info={'hwnd': 111}, require_bound_window=Mock(return_value=100))
        with patch.object(frames, '_lock_foreground') as guard, \
                patch.object(frames, 'install_foreground_safe_inputs'):
            for operation, args in [(frames.post_click_normalized, (2, 5)),
                                    (frames.post_swipe_normalized, (1, 2, 3, 4, 100))]:
                with self.assertRaises(frames.BackgroundInputBlocked):
                    operation(controller, *args)
            guard.assert_not_called()

    def test_tools_create_native_window_controllers_only_at_the_capture_boundary(self):
        root = Path(__file__).resolve().parents[1] / 'tools'
        for path in root.glob('*.py'):
            if path.stem.startswith(('cocos_', '_pkg')) or path.stem == 'game_controller':
                continue
            code = path.read_text(encoding='utf-8-sig')
            if 'Win32Controller(' not in code:
                continue
            for node in ast.walk(ast.parse(code)):
                if isinstance(node, ast.ImportFrom) and node.module == 'maa.controller':
                    self.assertNotIn('Win32Controller', {alias.name for alias in node.names}, path.name)
                if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'Win32Controller':
                    self.assertEqual([k.arg for k in node.keywords], ['hWnd'], path.name)


@unittest.skipUnless(os.name == 'nt', 'requires Win32 message queues')
class HiddenMessageTests(unittest.TestCase):
    def test_click_and_swipe_target_only_a_private_hidden_child(self):
        from tools.probe_foreground_safe_click import verify
        with patch.object(game, 'require_open', side_effect=AssertionError('no game discovery')):
            result = verify()
        self.assertEqual((result['click_messages'], result['swipe_messages']), (3, 7))
        self.assertGreater(result['foreground_samples'], 10)
        self.assertTrue(result['windows_destroyed'])
