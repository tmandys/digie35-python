import re
import tempfile
import unittest
from pathlib import Path
from digie35.storage import LocalStorage
from digie35.project_settings import ProjectSettings
from digie35.gallery_settings import GallerySettings
from digie35.gallery_properties import GalleryProperties


class Camera:
    def __init__(self, root): self.root = root
    def _check_id(self, value, field):
        if not re.fullmatch(r'[a-zA-Z0-9_-]+', value): raise ValueError('Invalid ID')
    def _check_project_exists(self, project_id):
        if not (self.root/project_id).is_dir(): raise ValueError('Missing project')
    def _check_film_exists(self, project_id, film_id):
        if not (self.root/project_id/film_id).is_dir(): raise ValueError('Missing film')
    def _gallery_settings(self, project_id, film_id=''):
        return GallerySettings(self.root/project_id/film_id)


class PropertiesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root/'project'/'film').mkdir(parents=True)
        self.profiles = ProjectSettings(LocalStorage(self.root/'storage'))
        self.camera = Camera(self.root)
        self.service = GalleryProperties(self.profiles, self.camera)
        self.profiles.save('archive', [])

    def test_scope_and_legacy_description(self):
        (self.root/'project'/'.description.txt').write_text('Legacy description')
        result = self.service.get('project', 'project')
        self.assertIn('film_name_pattern', result['fields'])
        self.assertNotIn('color', result['fields'])
        self.assertEqual(result['values']['description'], 'Legacy description')
        self.service.save('project','project','archive',{'description':'New description'})
        self.assertFalse((self.root/'project'/'.description.txt').exists())
        self.assertEqual(self.service.get('project','project')['values']['description'],'New description')

    def test_inheritance_and_preservation(self):
        project = self.camera._gallery_settings('project')
        film = self.camera._gallery_settings('project','film')
        project.update({'city':'Prague'})
        film.update({'city':'Brno','private_data':{'keep':True}})
        data = self.service.get('film','project','film')
        self.assertEqual(data['inherited']['city'],'Prague')
        self.service.save('film','project','archive',{},['city'],'film')
        self.assertNotIn('city',film.load())
        self.assertEqual(film.load()['private_data'],{'keep':True})
        self.service.save('film','project','archive',{'city':''},film_id='film')
        self.assertNotIn('city',film.load())

    def test_empty_values_removed_but_false_and_zero_preserved(self):
        film = self.camera._gallery_settings('project','film')
        film.update({'description':'Old', 'city':'Old', 'creators':['Old'], 'external':''})
        self.service.save('film','project','archive',{'description':'  ', 'city':'', 'creators':[' ', ''], 'copyright_marked':False},film_id='film')
        self.assertEqual(film.load(), {'external':'', 'copyright_marked':False})
        self.assertFalse(self.service.empty(0))
        self.assertFalse(self.service.empty(False))
        self.service.save('film','project','archive',{},['copyright_marked'],'film')
        self.assertNotIn('copyright_marked',film.load())

    def test_inline_persistence_flags(self):
        text = """id: inline
name: Inline
schema_version: 1
fields:
  film_type:
    label: Film type
    type: text
    scopes: [film]
    inline: true
    persist: true
  working:
    label: Working
    type: text
    scopes: [film]
    inline: true
    persist: false
  enabled:
    label: Enabled
    type: checkbox
    scopes: [film]
    inline: true
"""
        profile = self.profiles.profiles.save(text)['id']
        self.profiles.save(profile, [])
        self.service.save('film','project',profile,{'film_type':'NEG','enabled':False},film_id='film')
        store = self.camera._gallery_settings('project','film')
        self.assertEqual(store.load(),{'film_type':'NEG','enabled':False})
        with self.assertRaises(ValueError):
            self.service.save('film','project',profile,{'working':'temporary'},film_id='film')
        with self.assertRaises(ValueError):
            self.service.save('film','project',profile,{},['working'],'film')
        with self.assertRaises(ValueError):
            self.service.save('film','project',profile,{'film_type':'POS'},film_id='film',storage_path='/wrong-volume')
        for flag in ('inline', 'persist'):
            with self.assertRaises(ValueError):
                self.profiles.profiles.save(text.replace(flag+': true',flag+': "true"'))
        self.assertNotIn('working',store.load())

    def test_layout_order_hidden_and_new_film(self):
        text = """id: layout
name: Layout
schema_version: 1
layout:
  film:
    accordion: [kind, description]
fields:
  description:
    hidden: true
  kind:
    label: Kind
    type: text
    scopes: [film]
    default: NEG
  scratch:
    label: Scratch
    type: text
    scopes: [film]
    persist: false
    default: temporary
  city:
    label: City
    type: text
    scopes: [project, film]
    inherit: true
    default: Prague
"""
        profile = self.profiles.profiles.save(text)['id']
        self.profiles.save(profile, [])
        data = self.service.get('film','project','film')
        self.assertEqual(data['accordion'], [])  # Layout now belongs to the workflow.
        self.assertTrue(data['fields']['description']['hidden'])
        self.assertEqual(self.service.new_film_values('project'), {'kind':'NEG'})
        self.camera._gallery_settings('project','film').update({'kind':'POS','description':'Series','scratch':'ignore','external':'ignore'})
        self.assertEqual(self.service.new_film_values('project','film'), {'kind':'POS','description':'Series'})
        for ids in ('[kind, kind]', '[missing]', '[film_name_pattern]'):
            with self.assertRaises(ValueError):
                self.profiles.profiles.save(text.replace('[kind, description]',ids))
        with self.assertRaises(ValueError):
            self.profiles.profiles.save(text.replace('hidden: true','hidden: "true"'))

    def test_keep_properties_after_source_deleted(self):
        self.camera._gallery_settings('project','film').update({'color':'monochrome'})
        self.assertEqual(self.service.new_film_values('project','film')['color'], 'monochrome')
        (self.root/'project'/'film'/'.settings.yaml').unlink()
        (self.root/'project'/'film').rmdir()
        self.assertEqual(self.service.new_film_values('project','film'), self.service.new_film_values('project'))
        with self.assertRaises(ValueError):
            self.service.new_film_values('project','../outside')
        with self.assertRaises(ValueError):
            self.service.new_film_values('missing','film')

    def test_validation_precedes_write(self):
        film = self.camera._gallery_settings('project','film')
        film.update({'description':'Original'})
        for values in ({'creators':'not a list'}, {'copyright_marked':1}, {'film_name_pattern':'bad scope'}, {'description':None}):
            with self.assertRaises(ValueError):
                self.service.save('film','project','archive',values,film_id='film')
        with self.assertRaises(ValueError):
            self.service.save('film','project','default',{'description':'Wrong profile'},film_id='film')
        self.assertEqual(film.load(),{'description':'Original'})
        self.service.save('film','project','archive',{'copyright_marked':False,'creators':['One','Two']},film_id='film')
        self.assertIs(film.load()['copyright_marked'],False)
        self.assertEqual(film.load()['creators'],['One','Two'])

if __name__ == '__main__': unittest.main()
