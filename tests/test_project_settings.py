import tempfile
import unittest
import yaml
from pathlib import Path
from digie35.storage import LocalStorage
from digie35.project_settings import ProjectSettings

class ProjectSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.storage=LocalStorage(self.temp.name)
        self.service=ProjectSettings(self.storage)

    def test_builtin_catalog_and_persistence(self):
        data=self.service.get()
        self.assertEqual(data['errors'],[])
        self.assertTrue({'default','archive'} <= {r['id'] for r in data['metadata_profiles']})
        self.assertIn('lightroom',{r['id'] for r in data['sidecar_templates']})
        saved=self.service.save('archive',['lightroom'])
        self.assertEqual(ProjectSettings(self.storage).get()['selection'],saved['selection'])
        self.assertEqual(self.service.save('default',[])['selection']['sidecar_templates'],[])

    def test_bad_selection_does_not_replace_state(self):
        self.service.save('default',[])
        for profile,templates in [('missing',[]),('default',['missing']),('default',['lightroom','lightroom']),('default','lightroom')]:
            with self.assertRaises(ValueError):self.service.save(profile,templates)
        self.assertEqual(self.service.get()['selection'],{'metadata_profile':'default','sidecar_templates':[],'workflow':'default'})

    def test_custom_profiles_merge_protected_fields(self):
        directory=self.storage.directory/'metadata_profiles';directory.mkdir()
        path=directory/'custom.yaml'
        path.write_text('id: custom\nname: Custom\nschema_version: 1\nfields:\n  film_name_pattern:\n    default: "H4-{n}"\n')
        data=self.service.catalog()
        self.assertIn('user:custom',{r['id'] for r in data['metadata_profiles']})
        parsed=self.service._read(path)
        self.assertEqual(parsed['fields']['film_name_pattern']['type'],'text')
        path.write_text(path.read_text()+'    type: list\n')
        self.assertTrue(self.service.catalog()['errors'])
        with self.assertRaises(ValueError):self.service.save('user:custom',[])

    def test_sidecar_collision(self):
        directory=self.storage.directory/'sidecar_templates';directory.mkdir()
        (directory/'second.j2').write_text('{#\nid: second\nname: Second\nschema_version: 1\nextension: xmp\nreplace_extension: true\n#}\n<x/>')
        with self.assertRaises(ValueError):self.service.save('default',['lightroom','user:second'])

class MetadataEditorTests(unittest.TestCase):
    setUp = ProjectSettingsTests.setUp

    def test_create_copy_edit_delete(self):
        profiles=self.service.profiles
        original=profiles.get('archive')
        saved=profiles.save(original['text'])
        self.assertTrue(saved['id'].startswith('user:'))
        self.assertTrue((self.storage.directory/'metadata_profiles'/(saved['id'][5:]+'.yaml')).is_file())
        self.assertIn(saved['id'],{r['id'] for r in self.service.catalog()['metadata_profiles']})
        edited=original['text'].replace('name: Archive','name: Custom archive')
        self.assertEqual(profiles.save(edited,saved['id']),saved)
        self.assertEqual(profiles.get(saved['id'])['name'],'Custom archive')
        self.service.save(saved['id'],[])
        profiles.delete(saved['id'])
        self.assertEqual(self.service.get()['selection']['metadata_profile'],'default')
        self.assertFalse((self.storage.directory/'metadata_profiles'/(saved['id'][5:]+'.yaml')).exists())

    def test_builtin_and_paths_are_protected(self):
        profiles=self.service.profiles
        text=profiles.get('default')['text']
        with self.assertRaises(ValueError):profiles.save(text,'default')
        with self.assertRaises(ValueError):profiles.delete('default')
        for identifier in ('../default','user:../../default',None):
            with self.assertRaises(ValueError):profiles.get(identifier)
        with self.assertRaises((ValueError,yaml.YAMLError)):
            profiles.save('name: [')

if __name__=='__main__':unittest.main()
