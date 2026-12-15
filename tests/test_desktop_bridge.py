"""Test the desktop protocol without starting a game or touching user preferences."""
import base64
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from tools import desktop_bridge as desk
from test_hud_runtime import FIXTURE

ROOT = Path(__file__).resolve().parents[1]


class DesktopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT / '.tmp')
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        for key in ('SETTINGS', 'MAA_INSTANCE'):
            mock = patch.object(desk.settings, key, self.folder / key)
            mock.start()
            self.addCleanup(mock.stop)
        mock = patch.object(desk.loop, 'active', return_value=None)
        mock.start()
        self.addCleanup(mock.stop)
        self.ui = desk.Desktop()
        self.addCleanup(self.ui.close)
        self.ui.offline = False

    def test_all_forms_and_reject_invalid_before_save(self):
        for item in self.ui.dispatch('init')['tasks']:
            entry = item['entry']
            form = self.ui.dispatch('options', entry)
            self.assertEqual(set(form['values']), set(form['spec']))
            desk.make_request(entry, form['values'])
        with self.assertRaises(ValueError):
            self.ui.dispatch('start', 'RunLionLoop', {})
        with self.assertRaises(ValueError):
            self.ui.dispatch('options', 'OpenFarmHud')
        self.assertFalse(desk.settings.SETTINGS.exists())
        self.assertIsNone(self.ui.run.process)

    def test_retired_maa_button_cannot_clear_saved_settings(self):
        entry = 'RunLionLoop'
        options = self.ui.options(entry)['values']
        options['狮王刷新档位'] = ['2礼券', '20礼券']
        self.ui.dispatch('save', entry, options)
        self.assertEqual(self.ui.options(entry)['values'], options)
        with self.assertRaises(ValueError):
            self.ui.dispatch('maa', entry)
        self.assertEqual(self.ui.options(entry)['values'], options)

    def test_offline_blocks_every_mutation(self):
        self.ui.offline = True
        for action in ('save', 'maa', 'start', 'read', 'open', 'monitor', 'pause', 'stop', 'resume'):
            with self.assertRaises(ValueError):
                self.ui.dispatch(action, 'RunLionLoop')
        self.assertFalse(desk.settings.SETTINGS.exists())

    def test_frame_format(self):
        raw = b'P6\n1 1\n255\n' + bytes((42, 50, 80))
        self.assertTrue(base64.b64decode(desk.preview_png(raw)).startswith(b'\x89PNG'))

    def test_read_failure_discards_previous_result(self):
        with patch.object(desk, 'snapshot', side_effect=ValueError('过期快照')):
            self.ui.dispatch('read')
            self.ui.pending.exception(timeout=2)
        response = self.ui.poll()
        self.assertIn('过期', response['readError'])
        self.assertNotIn('background', response)
        self.assertNotIn('readError', self.ui.poll())

    def test_real_child_controls_during_background_read(self):
        runner = self.folder / 'worker.py'
        runner.write_text(FIXTURE.replace('ROOT', repr(str(ROOT))), encoding='utf8')
        self.ui.run = desk.hud.TaskRun(self.folder / 'runs', runner)
        self.ui.dispatch('start', 'CloseOfflineIncome', {})
        def wait(condition):
            for _ in range(300):
                if condition(self.ui.poll()):
                    return
                time.sleep(.02)
            self.fail(self.ui.run.phase)
        wait(lambda r: any('heartbeat' in line for line in r['lines']))
        event = threading.Event()
        with patch.object(desk, 'snapshot', side_effect=lambda _: event.wait(10)):
            try:
                self.ui.dispatch('read')
                with self.assertRaises(ValueError):
                    self.ui.dispatch('read')
                with self.assertRaises(ValueError):
                    self.ui.dispatch('start', 'CloseOfflineIncome', {})
                self.ui.dispatch('pause')
                wait(lambda r: r['phase'] == 'paused')
                self.ui.dispatch('resume')
                wait(lambda r: r['phase'] == 'running')
                self.ui.dispatch('stop')
                wait(lambda r: r['phase'] == 'stopped' and not r['active'])
            finally:
                event.set()
