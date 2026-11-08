import ast
from pathlib import Path
from types import SimpleNamespace
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'digie35/digie35_server.py'
tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
case = next(n for n in ast.walk(tree) if isinstance(n, ast.match_case)
            and isinstance(n.pattern, ast.MatchValue)
            and isinstance(n.pattern.value, ast.Constant) and n.pattern.value.value == 'CAPTURE')
code = compile(ast.Module(body=case.body, type_ignores=[]), str(SOURCE), 'exec')

class CaptureProfileBlockingTests(unittest.TestCase):
    def test_only_blocking_checks_prevent_capture(self):
        for blocked in (False, True):
            with self.subTest(blocked=blocked):
                calls = []
                report = {'blocking': [{'label': 'ISO', 'expected': '100', 'actual': '80'}] if blocked else [],
                          'mismatches': [{'label': 'ISO', 'expected': '100', 'actual': '80'}]}
                def capture(*args, **kwargs):
                    calls.append(kwargs)
                    return {'name': 'image.jpg'}
                ns = dict(params={'camera_profile_id': 'profile', 'camera_profile_mode': 'mf'}, websocket=None,
                    camera_profiles=SimpleNamespace(get=lambda key: {}),
                    camera=SimpleNamespace(check_camera_profile=lambda *args: report, capture=capture),
                    digitizer=SimpleNamespace(get_capability=lambda key: False, prolongBacklight=lambda: None,
                                              get_state=lambda: {'film_position': 1}),
                    CameraControlError=RuntimeError)
                exec(code, ns)
                self.assertEqual(len(calls), 0 if blocked else 1)
                self.assertEqual(ns['reply'].get('blocked', False), blocked)
                self.assertIs(ns['reply']['camera_profile_check'], report)

if __name__ == '__main__':
    unittest.main()
