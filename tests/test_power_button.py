"""Desktop power-key round trips; no compositor or shutdown commands execute."""
import ast
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from digie35 import power_button as power

XML = '''<?xml version="1.0"?>
<openbox_config xmlns="http://openbox.org/3.4/rc"><keyboard>
<!-- <keybind key="XF86PowerOff"><action name="Ignore"/></keybind> -->
<keybind key="C-A-Delete"><action name="Execute"><command>pishutdown</command></action></keybind>
<keybind key="XF86PowerOff" onRelease="yes"><action name="Execute"><command>pwrkey</command></action></keybind>
</keyboard></openbox_config>
'''
INI = '''[command]
binding_quit = <ctrl> <alt> KEY_DELETE
command_quit = lxde-pi-shutdown-helper
binding_power = KEY_POWER
command_power = pwrkey
[input]
xkb_layout = cz
'''


class PowerButtonTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(power.os.environ, {}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_reload_labwc_in_active_session(self):
        from types import SimpleNamespace
        with patch.dict(power.os.environ, {'WAYLAND_DISPLAY':'wayland-0', 'DESKTOP_SESSION':'LXDE-pi-labwc'}), patch.object(power.shutil, 'which', return_value='/usr/bin/labwc'), patch.object(power.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stderr='')) as run:
            self.assertTrue(power.reload_labwc(lambda _: None))
            run.assert_called_once_with(['/usr/bin/labwc', '--reconfigure'], capture_output=True, text=True, timeout=5, check=False)

    def test_no_reload_in_other_compositor(self):
        with patch.dict(power.os.environ, {'WAYLAND_DISPLAY':'wayland-0', 'DESKTOP_SESSION':'wayfire'}, clear=True), patch.object(power.subprocess, 'run') as run:
            self.assertFalse(power.reload_labwc(lambda _: None))
            run.assert_not_called()

    def test_ssh_reload_only_single_same_user_process(self):
        from types import SimpleNamespace
        for stdout, code, expected in [('812\n', 0, True), ('', 1, False), ('812\n913\n', 0, False), ('oops', 0, False), ('-1', 0, False), ('', 2, False)]:
            with self.subTest(stdout=stdout, code=code), patch.object(power.os, 'geteuid', return_value=1000, create=True), patch.object(power.signal, 'SIGHUP', 1, create=True), patch.object(power.subprocess, 'run', return_value=SimpleNamespace(returncode=code, stdout=stdout, stderr='')) as run, patch.object(power.os, 'kill') as kill:
                self.assertEqual(power.reload_labwc(lambda _: None), expected)
                run.assert_called_once_with(['pgrep', '-u', '1000', '-x', 'labwc'], capture_output=True, text=True, timeout=5, check=False)
                if expected:
                    kill.assert_called_once_with(812, 1)
                else:
                    kill.assert_not_called()

    def test_ssh_disappearing_process_is_nonfatal(self):
        from types import SimpleNamespace
        messages = []
        with patch.object(power.os, 'geteuid', return_value=1000, create=True), patch.object(power.signal, 'SIGHUP', 1, create=True), patch.object(power.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='812', stderr='')), patch.object(power.os, 'kill', side_effect=ProcessLookupError('already exited')):
            self.assertFalse(power.reload_labwc(messages.append))
        self.assertIn('Settings are saved', messages[-1])

    def test_reload_failure_is_actionable_and_nonfatal(self):
        from types import SimpleNamespace
        messages = []
        with patch.dict(power.os.environ, {'WAYLAND_DISPLAY':'wayland-0', 'LABWC_PID':'123'}), patch.object(power.shutil, 'which', return_value='/usr/bin/labwc'), patch.object(power.subprocess, 'run', return_value=SimpleNamespace(returncode=1, stderr='no session')):
            self.assertFalse(power.reload_labwc(messages.append))
        self.assertIn('Settings are saved', messages[-1])

    def test_reload_runs_after_install_and_uninstall(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(power, 'reload_labwc') as reload:
            home = Path(folder)
            target = home/'labwc/rc.xml';target.parent.mkdir();target.write_text(XML)
            power.configure_power_button(True, home, home/'etc', lambda _: None)
            self.assertEqual(reload.call_count, 1)
            self.assertIn('/usr/bin/true', target.read_text())
            power.configure_power_button(True, home, home/'etc', lambda _: None)
            self.assertEqual(reload.call_count, 2)
            power.configure_power_button(False, home, home/'etc', lambda _: None)
            self.assertEqual(reload.call_count, 3)
            self.assertEqual(target.read_text(), XML)

    def test_labwc_and_openbox_round_trip(self):
        changed = power.disable_bindings(XML, True)
        self.assertIn('onRelease="yes"', changed)
        self.assertIn('<command>/usr/bin/true</command>', changed)
        self.assertIn('<command>pishutdown</command>', changed)
        self.assertEqual(changed.count(power.MARK + ' BEGIN'), 1)
        self.assertEqual(power.disable_bindings(changed, True), changed)
        self.assertEqual(power.restore_bindings(changed, True), XML)

    def test_wayfire_round_trip(self):
        changed = power.disable_bindings(INI, False)
        self.assertIn('command_power = /usr/bin/true', changed)
        self.assertIn('command_quit = lxde-pi-shutdown-helper', changed)
        self.assertEqual(power.disable_bindings(changed, False), changed)
        self.assertEqual(power.restore_bindings(changed, False), INI)

    def test_inherited_wayfire_command(self):
        for original in ('[command]\nbinding_power = KEY_POWER\n', '[command]\nbinding_power = KEY_POWER', '[command]\nbinding_power = KEY_POWER\n[input]\nxkb_layout=cz\n'):
            with self.subTest(original=original):
                changed = power.disable_bindings(original, False)
                self.assertIn('command_power = /usr/bin/true', changed)
                self.assertEqual(power.restore_bindings(changed, False), original)

    def test_unrelated_changes_survive(self):
        for original, xml in ((XML, True), (INI, False)):
            with self.subTest(xml=xml):
                changed = power.disable_bindings(original, xml)
                changed = changed.replace('C-A-Delete', 'C-A-End') if xml else changed.replace('xkb_layout = cz', 'xkb_layout = de')
                expected = original.replace('C-A-Delete', 'C-A-End') if xml else original.replace('xkb_layout = cz', 'xkb_layout = de')
                self.assertEqual(power.restore_bindings(changed, xml), expected)

    def test_modified_managed_block_is_not_overwritten(self):
        for original, xml in ((XML, True), (INI, False)):
            changed = power.disable_bindings(original, xml).replace('/usr/bin/true', '/usr/bin/custom')
            with self.assertRaises(ValueError):
                power.restore_bindings(changed, xml)
            with self.assertRaises(ValueError):
                power.disable_bindings(changed, xml)

    def test_commented_and_modified_keys_are_untouched(self):
        self.assertEqual(power.disable_bindings(XML.replace('key="XF86PowerOff" onRelease', 'key="S-XF86PowerOff" onRelease'), True), XML.replace('key="XF86PowerOff" onRelease', 'key="S-XF86PowerOff" onRelease'))
        text = '[command]\n# binding_power = KEY_POWER\nbinding_other = <ctrl> KEY_POWER\ncommand_other = custom\n'
        self.assertEqual(power.disable_bindings(text, False), text)

    def test_missing_desktops_are_noop(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(power.configure_power_button(True, Path(folder)/'user', Path(folder)/'etc'), 0)

    def test_install_uninstall_existing_configs(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)/'user'
            fixtures = {'labwc/rc.xml': XML, 'openbox/lxde-pi-rc.xml': XML, 'wayfire.ini': INI}
            for name, content in fixtures.items():
                path = home/name;path.parent.mkdir(parents=True, exist_ok=True);path.write_text(content)
            apply = lambda enabled: power.configure_power_button(enabled, home, Path(folder)/'etc', lambda _: None)
            self.assertEqual(apply(True), 3)
            self.assertEqual(apply(True), 0)
            self.assertEqual(apply(False), 3)
            self.assertEqual(apply(False), 0)
            for name, content in fixtures.items():
                self.assertEqual((home/name).read_text(), content)

    def test_created_config_removed_only_without_other_edits(self):
        for modified in (False, True):
            with self.subTest(modified=modified), tempfile.TemporaryDirectory() as folder:
                home = Path(folder)/'user';system = Path(folder)/'etc'
                template = system/'xdg/labwc/rc.xml';template.parent.mkdir(parents=True);template.write_text(XML)
                apply = lambda enabled: power.configure_power_button(enabled, home, system, lambda _: None)
                self.assertEqual(apply(True), 1)
                path = home/'labwc/rc.xml'
                self.assertEqual(apply(True), 0)
                if modified:
                    path.write_text(path.read_text().replace('C-A-Delete', 'C-A-End'))
                self.assertEqual(apply(False), 1)
                self.assertEqual(path.exists(), modified)
                if modified:
                    self.assertEqual(path.read_text(), XML.replace('C-A-Delete', 'C-A-End'))
                self.assertEqual(template.read_text(), XML)

    def test_all_configs_validated_before_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home/'labwc').mkdir();(home/'labwc/rc.xml').write_text(XML)
            (home/'openbox').mkdir();(home/'openbox/lxde-pi-rc.xml').write_text('<broken>')
            with self.assertRaises(Exception):
                power.configure_power_button(True, home, home/'etc')
            self.assertEqual((home/'labwc/rc.xml').read_text(), XML)

    def test_helper_selection_bookworm_and_trixie(self):
        for available, expected in (({'pishutdown'}, '/usr/bin/pishutdown'), ({'lxde-pi-shutdown-helper'}, '/usr/bin/lxde-pi-shutdown-helper'), ({'pishutdown', 'lxde-pi-shutdown-helper'}, '/usr/bin/pishutdown'), (set(), None)):
            with patch.object(power.shutil, 'which', side_effect=lambda name: '/usr/bin/'+name if name in available else None):
                self.assertEqual(power.find_shutdown_helper(), expected)

    def test_server_uses_helper_only_for_requested_long_press(self):
        source = Path(__file__).resolve().parents[1]/'digie35/digie35_server.py'
        tree = ast.parse(source.read_text(encoding='utf-8'))
        method = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'on_sleep_button')
        from types import SimpleNamespace
        from unittest.mock import Mock
        subprocess = Mock();subprocess.call.return_value = 1
        board = Mock();board.get_io_state.return_value = False
        env = dict(digitizer=board, camera=SimpleNamespace(_capture_in_progress=False), last_button_state={'state':True, 'time':0},
                   SHUTDOWN_OPTION='HELPER', SHUTDOWN_HELPER='/usr/bin/pishutdown', SLEEP_INTERVAL=[.2,1,3],
                   logging=Mock(), time=SimpleNamespace(monotonic=lambda:1.5), subprocess=subprocess,
                   digie35core=SimpleNamespace(StepperMotorAdapter=type('Stepper', (), {})), re=__import__('re'))
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(source), 'exec'), env)
        self.assertTrue(env['on_sleep_button']())
        subprocess.Popen.assert_called_once_with(['/usr/bin/pishutdown'])
        self.assertNotIn('shutdown_helper_process', source.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
