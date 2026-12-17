"""Unsupported profile fields must never reach gphoto2."""
import ast
import logging
import unittest
from pathlib import Path
from types import SimpleNamespace

source = Path(__file__).resolve().parents[1] / "digie35/digie35_server.py"
names = {"_profile_parameter_supported", "_profile_mode_setting", "_check_camera_profile_open", "_apply_camera_profile_open"}
methods = [node for node in ast.walk(ast.parse(source.read_text()))
           if isinstance(node, ast.FunctionDef) and node.name in names]
namespace = {"logging": logging}
exec(compile(ast.Module(body=methods, type_ignores=[]), str(source), "exec"), namespace)

class UnsupportedParametersTest(unittest.TestCase):
    def run_profile(self, fail_iso=False):
        calls = []
        def read(name):
            calls.append(name)
            if fail_iso:
                raise ValueError("Known parameter read failed")
            return SimpleNamespace(get_value=lambda: "100", get_readonly=lambda: False)
        camera = SimpleNamespace(
            _camera_config_catalog=[{"id": "iso"}, {"id": "f-number"}],
            _read_camera_config_catalog=lambda: None,
            _match_default_camera_profile=lambda: {"parameters": []},
            _camera_config_value=lambda value: value,
            _camera=SimpleNamespace(get_single_config=read),
            get_metering_values=lambda: [])
        for name in names:
            if name == "_profile_mode_setting":
                setattr(camera, name, namespace[name])
            else:
                setattr(camera, name, namespace[name].__get__(camera))
        parameters = {name: {"id": name, "modes": {"mf": {
            "set": True, "check": True, "blocking": True, "value": "100"}}}
            for name in ("autoexposuremode", "aperture", "iso", "unknown_logical")}
        parameters["unknown_logical"]["kind"] = "logical"
        report = camera._apply_camera_profile_open({"parameters": parameters}, "mf")
        self.assertEqual(calls, ["iso", "iso"])
        return report

    def test_unknown_fields_are_skipped_in_apply_and_check(self):
        report = self.run_profile()
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["check"]["errors"], [])
        self.assertTrue(report["check"]["ok"])
        self.assertEqual(report["check"]["blocking"], [])

    def test_known_parameter_failure_is_not_silenced(self):
        with self.assertLogs(level="ERROR"):
            report = self.run_profile(fail_iso=True)
        self.assertEqual(len(report["errors"]), 1)
        self.assertEqual(len(report["check"]["blocking"]), 1)
        self.assertFalse(report["check"]["ok"])

if __name__ == "__main__":
    unittest.main()
