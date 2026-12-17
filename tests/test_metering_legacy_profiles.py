"""Metering replies must update raw-widget and logical camera profiles."""
import ast
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest

path = Path(__file__).resolve().parents[1] / 'digie35' / 'digie35_server.py'
tree = ast.parse(path.read_text(encoding='utf-8'))
names = {'get_metering_values', '_read_metering_values'}
methods = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in names]
ns = {'logging': logging, 'logical_catalog': lambda matched: [
    {'id': p['id'], 'kind': 'logical', 'value': p['camera_parameter']['value']}
    for p in matched['parameters']]}
exec(compile(ast.Module(body=methods, type_ignores=[]), str(path), 'exec'), ns)

class MeteringTests(unittest.TestCase):
    def test_refresh_updates_raw_and_logical_ids_without_metadata(self):
        raw = {'id': 'shutterspeed', 'occurrence': 0, 'value': '1/10', 'choices': ['1/10', '1/50']}
        hidden = {'id': 'focusmode', 'value': 'Manual'}
        matched = {'parameters': [
            {'id': 'shutter_speed', 'default': {'display': True}, 'camera_parameter': raw},
            {'id': 'focus_mode', 'default': {}, 'camera_parameter': hidden}]}
        reads = []
        def read(identifier):
            reads.append(identifier)
            return SimpleNamespace(get_value=lambda: '1/50')
        fake = SimpleNamespace(_match_default_camera_profile=lambda: matched,
                               _camera=SimpleNamespace(get_single_config=read),
                               _camera_config_value=lambda value: value)
        fake.get_metering_values = lambda: ns['get_metering_values'](fake)
        result = ns['_read_metering_values'](fake)
        self.assertEqual(reads, ['shutterspeed'])
        self.assertEqual(result, [
            {'id': 'shutterspeed', 'occurrence': 0, 'value': '1/50'},
            {'id': 'shutter_speed', 'value': '1/50', 'kind': 'logical'}])

if __name__ == '__main__':
    unittest.main()
