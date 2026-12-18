import ast
import logging
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import yaml
from digie35.gallery_settings import GallerySettings


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.store = GallerySettings(self.path)

    def test_legacy_migration_and_preserve_values(self):
        text = "Archive & family\nSecond line\n"
        self.store.legacy.write_text(text)
        self.assertEqual(self.store.load(), {'description': text})
        self.store.update({'film_name_pattern':'H4-{n:03d}', 'persons':['A','B'], 'marked':False})
        self.assertFalse(self.store.legacy.exists())
        self.store.update(description='New')
        self.assertEqual(self.store.load()['film_name_pattern'],'H4-{n:03d}')
        self.assertEqual(self.store.load()['description'],'New')
        self.assertFalse(self.store.load()['marked'])

    def test_empty_description_wins_and_fallback_is_migrated(self):
        self.store.legacy.write_text('old')
        self.store.path.write_text('description: ""\nother: 1\n')
        self.assertEqual(self.store.load()['description'],'')
        self.store.path.write_text('other: 1\n')
        self.store.update({'new': 2})
        self.assertEqual(self.store.load(),{'other':1,'description':'old','new':2})

    def test_invalid_yaml_is_never_overwritten(self):
        for content in ('x: [', '[]', '', 'description: 123', 'x: 1\nx: 2', 'day: 1920-09-01', 'x: &x [*x]'):
            with self.subTest(content=content):
                self.store.path.write_text(content)
                self.store.legacy.write_text('legacy')
                with self.assertRaises(ValueError):
                    self.store.update(description='replacement')
                self.assertEqual(self.store.path.read_text(),content)
                self.assertTrue(self.store.legacy.exists())

    def test_failed_replace_preserves_both_files(self):
        self.store.legacy.write_text('old')
        self.store.path.write_text('extra: 1\n')
        with patch('digie35.gallery_settings.os.replace',side_effect=OSError('full')):
            with self.assertRaises(OSError): self.store.update(description='new')
        self.assertEqual(self.store.path.read_text(),'extra: 1\n')
        self.assertEqual(self.store.legacy.read_text(),'old')
        self.assertFalse(list(self.path.glob('*.tmp')))

    def test_delete_nonempty_preserves_settings(self):
        self.store.update(description='keep')
        (self.path/'image.CR3').write_bytes(b'photo')
        with self.assertRaises(ValueError): self.store.delete_empty_directory()
        self.assertTrue(self.store.path.exists())
        (self.path/'image.CR3').unlink()
        self.store.delete_empty_directory()
        self.assertFalse(self.path.exists())

    def test_no_aliases_and_multiline(self):
        shared=['A','B']
        self.store.update({'a':shared,'b':shared}, 'one\ntwo\n')
        content=self.store.path.read_text()
        self.assertNotIn('&id',content)
        self.assertIn('description: |',content)
        self.assertEqual(yaml.safe_load(content)['description'],'one\ntwo\n')


# Execute the actual CRUD methods without importing camera hardware libraries.
source=Path(__file__).resolve().parents[1]/'digie35/digie35_server.py'
names={'_check_id','_get_path','_gallery_settings','_check_project_exists','_check_film_exists',
       'create_project','update_project','get_project','list_projects','delete_project',
       'create_film','update_film','get_film','delete_film'}
methods=[n for n in ast.walk(ast.parse(source.read_text())) if isinstance(n,ast.FunctionDef) and n.name in names]
namespace={'GallerySettings':GallerySettings,'os':os,'re':re,'logging':logging,'CameraControlError':ValueError}
exec(compile(ast.Module(body=methods,type_ignores=[]),str(source),'exec'),namespace)
class FakeCamera:
    _DESCRIPTION_FILENAME='.description.txt'
    _SETTINGS_FILENAME='.settings.yaml'
    _XMP_EXTENSION='.xmp'
    _LINK_EXTENSION='.lnk'
    _MIN_PICTURE_FILE_SIZE=1000
for name in names:
    setattr(FakeCamera,name,namespace[name])

class CrudTests(unittest.TestCase):
    def test_project_and_film_api(self):
        with tempfile.TemporaryDirectory() as directory:
            camera=FakeCamera();camera._cur_proj_dir=directory
            result=camera.create_project('P', 'Original', settings={'film_name_pattern':'H4-{n}'})
            self.assertEqual(result['descr'],'Original')
            self.assertEqual(len(camera.list_projects()['project_list']),1)
            result=camera.create_film('P','H4-1','Film', settings={'color':'monochrome'})
            self.assertEqual(result['settings']['color'],'monochrome')
            result=camera.update_film('P','H4-1',film_descr='Changed')
            self.assertEqual(result['settings']['color'],'monochrome')
            with self.assertRaises(ValueError):camera.delete_project('P')
            self.assertTrue((Path(directory)/'P'/'.settings.yaml').exists())
            camera.delete_film('P','H4-1')
            camera.delete_project('P')
            self.assertEqual(camera.list_projects(),{'project_list':[]})

    def test_legacy_project_and_markerless_film(self):
        with tempfile.TemporaryDirectory() as directory:
            camera=FakeCamera();camera._cur_proj_dir=directory
            project=Path(directory)/'P';project.mkdir()
            (project/'.description.txt').write_text('legacy')
            (project/'1').mkdir()
            self.assertEqual(camera.get_project('P')['descr'],'legacy')
            self.assertEqual(camera.get_film('P','1')['settings'],{})
            camera.update_project('P',settings={'custom':'value'})
            self.assertFalse((project/'.description.txt').exists())
            self.assertEqual(camera.get_project('P')['descr'],'legacy')

if __name__=='__main__':unittest.main()
