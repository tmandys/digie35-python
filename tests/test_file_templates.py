"""User YAML persistence and compatibility with bundled templates."""
from pathlib import Path
import tempfile
import unittest

from digie35.file_templates import FileTemplates
from digie35.storage import LocalStorage


class FileTemplateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.templates = FileTemplates(LocalStorage(self.temp.name),
                                       Path(__file__).parents[1] / "digie35" / "file_template")
        self.text = '# Keep this comment\nname: My template\nparts:\n  frame:\n    type: counter\n    digits: 4\n'

    def test_save_edit_copy_delete_preserves_text_and_identity(self):
        id = self.templates.save(self.text)["id"]
        self.assertRegex(id, r"^user:[a-f0-9]{32}$")
        path = Path(self.temp.name) / "file_templates" / (id[5:] + ".ftpl.yaml")
        self.assertEqual(path.read_text(), self.text)
        updated = self.text.replace("My template", "Renamed")
        self.assertEqual(self.templates.save(updated, id)["id"], id)
        self.assertEqual(self.templates.get(id)["text"], updated)
        copied = self.templates.save(updated)["id"]
        self.assertNotEqual(id, copied)
        self.templates.delete(id)
        self.assertFalse(path.exists())
        self.assertEqual(self.templates.get(copied)["name"], "Renamed")

    def test_all_bundled_templates_load_and_are_read_only(self):
        paths = list(self.templates.builtin_directory.glob("*.ftpl.yaml"))
        self.assertEqual(len(self.templates.list()["templates"]), len(paths))
        for path in paths:
            id = path.name.removesuffix(".ftpl.yaml")
            self.assertEqual(self.templates.get(id)["source"], "builtin")
            with self.assertRaises(ValueError):
                self.templates.save(self.text, id)
            with self.assertRaises(ValueError):
                self.templates.delete(id)

    def test_invalid_save_keeps_existing_text(self):
        id = self.templates.save(self.text)["id"]
        for text in ('name: [', '[]', 'parts: {}', 'name: X\nparts: []',
                     'name: X\nparts:\n  frame:\n    type: unknown'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.templates.save(text, id)
        self.assertEqual(self.templates.get(id)["text"], self.text)

    def test_invalid_ids_cannot_access_other_files(self):
        for id in ('../outside', 'user:../outside', '/absolute', 'user:abc', None):
            with self.subTest(id=id), self.assertRaises(ValueError):
                self.templates.get(id)


if __name__ == "__main__":
    unittest.main()
