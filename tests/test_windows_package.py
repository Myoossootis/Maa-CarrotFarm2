"""Exercise the distributable desktop file set without opening any window."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import install


class WindowsPackageTests(unittest.TestCase):
    def test_packaged_desktop_can_read_the_full_task_catalog_without_the_source_tree(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(install, 'install_path', Path(folder)):
            package = Path(folder)
            install.install_agent()
            install.install_desktop()
            for file in ('启动萝卜家园自动化.cmd', 'tools/start_automation_ui.ps1', 'app/main.cjs',
                         'app/index.html', 'app/preload.cjs', 'app/style.css', 'app/ui.js', 'app/valley.svg',
                         'app/seal.svg', 'tools/desktop_bridge.py', 'tools/game_controller.py',
                         'tools/read_only_game_state.cjs', 'tools/read_only_production.cjs'):
                self.assertTrue((package / file).is_file(), file)
            files = {f.relative_to(package).as_posix() for f in package.rglob('*')}
            self.assertFalse([p for p in files if any(fragment in p.lower() for fragment in
                              ('mumu', 'cocos_', '_pkg', 'latest_', 'test.cjs', '.tmp', '__pycache__'))])
            self.assertEqual((package / 'assets/interface.json').read_bytes(),
                             (install.working_dir / 'assets/interface.json').read_bytes())
            catalog = json.loads((package / 'assets/interface.json').read_text(encoding='utf-8'))
            check = 'from tools.farm_hud import load_interface, templates; print(len(templates(load_interface())))'
            result = subprocess.run([sys.executable, '-B', '-E', '-X', 'utf8', '-c', check],
                                    cwd=package, text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(int(result.stdout), 18)
            self.assertIn('RunLionLoop', [t['entry'] for t in catalog['task']])
