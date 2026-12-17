"""Bind abilities to the selected USB port, never the first detected camera."""
import ast
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest

path = Path(__file__).resolve().parents[1] / 'digie35/digie35_server.py'
method = next(n for n in ast.walk(ast.parse(path.read_text(encoding='utf-8')))
              if isinstance(n, ast.FunctionDef) and n.name == '_create_camera')

class Detected(list):
    def count(self): return len(self)
    def get_name(self, i): return self[i][0]
    def get_value(self, i): return self[i][1]

class SelectionTests(unittest.TestCase):
    def create(self, detected, selected):
        models = [entry[0] for entry in detected]
        class Ports:
            def load(self): pass
            def count(self): return 0
            def lookup_path(self, path): return path
            def __getitem__(self, path): return path
        class Abilities:
            def load(self): pass
            def detect(self, ports): return Detected(detected)
            def lookup_model(self, model): return models.index(model)
            def __getitem__(self, i): return models[i]
        class Camera:
            def set_port_info(self, port): self.port = port
            def set_abilities(self, model): self.model = model
        ns = {'logging': logging, 'CameraControlError': RuntimeError,
              'gp': SimpleNamespace(PortInfoList=Ports, CameraAbilitiesList=Abilities, Camera=Camera)}
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), 'exec'), ns)
        wrapper = SimpleNamespace(_dump=str)
        ns['_create_camera'](wrapper, selected)
        return wrapper._camera

    def test_switch_stops_old_preview_before_opening_new_camera(self):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        switch = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'set_camera')
        ns = {'CameraControlError': RuntimeError}
        exec(compile(ast.Module(body=[switch], type_ignores=[]), str(path), 'exec'), ns)
        events = []
        class OpenReached(Exception): pass
        def open_camera(identifier):
            events.append(('open', identifier))
            raise OpenReached()
        wrapper = SimpleNamespace(_camera_id='old', _capture_in_progress=False,
            _camera_preview=True, stop_preview=lambda identifier: events.append(('stop', identifier)),
            _open_camera=open_camera)
        with self.assertRaises(OpenReached): ns['set_camera'](wrapper, 'new')
        self.assertEqual(events, [('stop', 'old'), ('open', 'new')])
        events.clear()
        wrapper._capture_in_progress = True
        with self.assertRaisesRegex(RuntimeError, 'Cannot switch'):
            ns['set_camera'](wrapper, 'new')
        self.assertEqual(events, [])

    def test_selects_each_camera_regardless_of_detection_order(self):
        entries = [('Canon', 'usb:001,010'), ('Sony', 'usb:001,020')]
        for detected in (entries, entries[::-1]):
            for model, port in entries:
                with self.subTest(detected=detected, model=model):
                    camera = self.create(detected, port + '|' + model)
                    self.assertEqual((camera.port, camera.model), (port, model))

    def test_reinit_port_without_model(self):
        camera = self.create([('Canon', 'usb:1'), ('Sony', 'usb:2')], 'usb:2')
        self.assertEqual(camera.model, 'Sony')

    def test_missing_port_does_not_select_another_camera(self):
        with self.assertRaisesRegex(RuntimeError, 'not connected'):
            self.create([('Canon', 'usb:1')], 'usb:2|Sony')

if __name__ == '__main__': unittest.main()
