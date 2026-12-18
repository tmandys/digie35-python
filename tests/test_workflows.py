import ast
import copy
import datetime
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from simpleeval import simple_eval
from digie35.workflows import Workflows
from digie35.project_settings import ProjectSettings
from digie35.storage import LocalStorage
from digie35.gallery_settings import GallerySettings

ROOT=Path(__file__).resolve().parents[1]
# Exercise actual capture filename methods without importing camera/hardware drivers.
tree=ast.parse((ROOT/'digie35/digie35_server.py').read_text())
names={'_workflow_values','validate_file_template','workflow_event','_validate_filename_parts','_make_default_values'}
methods=[node for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name in names]
module=ast.Module(body=methods,type_ignores=[])
namespace=dict(Workflows=Workflows,datetime=datetime,os=os,re=re,sys=sys,simple_eval=simple_eval)
exec(compile(ast.fix_missing_locations(module),'capture filename methods','exec'),namespace)

class WorkflowsTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);(self.root/'P'/'F').mkdir(parents=True)
        self.settings=ProjectSettings(LocalStorage(self.root/'storage'))
        namespace['project_settings']=self.settings
        methods={name:namespace[name] for name in names}
        methods['_gallery_settings']=lambda obj,p,f='':GallerySettings(self.root/p/f)
        methods['get_film']=lambda obj,p,f:{'captured':[{'name':'F_1_NKP_SF_CB.ARW'}]}
        self.camera=type('Camera',(),methods)()

    def test_ctk_counter_and_effect_separation(self):
        self.settings.save('default',[],'ctk')
        values={'je_nulka':'0','lomenina':'1','stav':'NKP','medium':'SF','ctk_color':'CB','je_externi':'0'}
        original=copy.deepcopy(values)
        result=self.camera.validate_file_template('ignored',values,'P','F')
        self.assertFalse(result.get('errors'),result)
        self.assertEqual(result['filename'],'F_2_NKP_SF_CB')
        self.assertEqual(result['actions'],[])
        self.assertEqual(values,original)
        event=self.camera.workflow_event('P','F',values,'change','ctk_color')
        self.assertTrue(event['effects'])
        self.assertTrue(result['visible']['lomenina'])
        values['je_nulka']='1'
        result=self.camera.validate_file_template('',values,'P','F')
        self.assertTrue(result['filename'].startswith('F_0_NKP_SF_CB_'))
        self.assertFalse(result['visible']['lomenina'])

    def test_archive_and_ctk_definitions_do_not_collide(self):
        self.settings.save('archive',[],'ctk')
        selection,profile,workflow=self.settings.effective()
        self.assertIn('color',profile['fields'])
        self.assertIn('ctk_color',profile['fields'])
        result=self.camera.validate_file_template('',{'je_nulka':'0','lomenina':'1','stav':'NKP','medium':'SF','ctk_color':'CB','je_externi':'0'},'P','F')
        self.assertFalse(result.get('errors'),result)
        self.assertEqual(result['filename'],'F_2_NKP_SF_CB')

    def test_jinja_shared_capture_name_and_safety(self):
        now=datetime.datetime(2026,1,2,3,4,5)
        result=self.camera.validate_file_template('ignored',{},'P','F','DSC001',now)
        self.assertEqual(result['filename'],'DSC001_20260102030405')
        data={'filename':{'pattern':'../{{ camera_filename }}'},'rules':[]}
        with self.assertRaises(ValueError):
            Workflows.filename(data,{},None,'P','F','DSC',now)
        with self.assertRaises(Exception):
            Workflows.filename({'filename':{'pattern':'{{ missing }}'},'rules':[]},{},None,'P','F','DSC',now)

    def test_effective_does_not_scan_catalog_and_cache_refreshes(self):
        self.settings.effective()
        original=self.settings.catalog
        self.settings.catalog=lambda: self.fail('Effective configuration must not scan catalog')
        self.settings.effective()
        self.settings.catalog=original
        saved=self.settings.workflows.save('name: Cached\nschema_version: 1\nlayout: {}\nrules: []\nfilename: {pattern: "first"}')['id']
        first=self.settings.workflows.definition(saved)
        first['filename']['pattern']='mutated'
        self.assertEqual(self.settings.workflows.definition(saved)['filename']['pattern'],'first')
        self.settings.workflows.save('name: Cached\nschema_version: 1\nlayout: {}\nrules: []\nfilename: {pattern: "second"}',saved)
        self.assertEqual(self.settings.workflows.definition(saved)['filename']['pattern'],'second')

    def test_inline_metadata_extension_and_reference(self):
        workflow='name: Inline\nschema_version: 1\nmetadata_profile:\n  ref: archive\n  fields:\n    note:\n      label: Note\n      type: text\n      scopes: [film]\n      persist: false\nlayout: {film: {accordion: [note]}}\nfilename: {pattern: "{{ film_id }}"}\n'
        identifier=self.settings.workflows.save(workflow)['id']
        self.settings.save('default',[],identifier)
        selection,profile,data=self.settings.effective()
        self.assertIn('creators',profile['fields'])
        self.assertEqual(profile['fields']['note']['persist'],False)
        self.assertEqual(data['metadata_profile']['ref'],'archive')
        changed=workflow.replace('note:', 'description:').replace('type: text','type: checkbox')
        self.settings.workflows.save(changed,identifier)
        with self.assertRaises(ValueError): self.settings.effective()

    def test_original_types_and_example_constraints(self):
        from digie35.gallery_properties import GalleryProperties
        from digie35.file_templates import FileTemplates
        self.settings.save('archive',[],'example')
        selection,profile,workflow=self.settings.effective()
        original=FileTemplates.validate((ROOT/'digie35/file_template/example.ftpl.yaml').read_text())
        mapping={'string':'text','enum':'choice','bool':'checkbox','number':'number','counter':'counter','datetime':'datetime'}
        for key,part in original['parts'].items():
            if part.get('editable',True):
                field=profile['fields'][key]
                self.assertEqual(field['type'],mapping[part['type']],key)
                for prop in ('min','max','max_length'):
                    if prop in part:self.assertEqual(field[prop],part[prop])
        self.assertEqual(profile['fields']['brand']['regex'],original['parts']['brand']['regex'])
        for value in (0,100,False,'7'):
            with self.assertRaises(ValueError): GalleryProperties.validate_value(profile['fields']['user_id'],value)
        GalleryProperties.validate_value(profile['fields']['user_id'],7)
        GalleryProperties.validate_value(profile['fields']['timestamp'],'NOW')
        with self.assertRaises(ValueError): GalleryProperties.validate_value(profile['fields']['brand'],'lower')
        with self.assertRaises(ValueError): GalleryProperties.validate_value(profile['fields']['brand'],'ABCDEFGHI')
        now=datetime.datetime(2026,1,2,3,4,5)
        values={'film_type':'POS','pos_counter':'12','timestamp':'NOW','brand':'AGFA','user_id':'7'}
        result=self.camera.validate_file_template('',values,'P','F','DSC',now)
        self.assertFalse(result.get('errors'),result)
        self.assertEqual(result['filename'],'P_F_POS_0012_DSC_20260102-030405_AGFA_7')
        self.assertEqual(result['actions'],[])

    def test_invalid_field_does_not_block_forms_but_blocks_capture(self):
        from digie35.gallery_properties import GalleryProperties
        data=self.settings.workflows.get('example')['text']
        identifier=self.settings.workflows.save(data)['id']
        self.settings.save('archive',[],identifier)
        path=self.settings.workflows._path(identifier)
        path.write_text(data.replace('type: counter','type: broken',1))
        selection,profile,workflow=self.settings.effective_for_forms()
        self.assertNotIn('pos_counter',profile['fields'])
        self.assertIn('description',profile['fields'])
        self.assertIn('user_id',profile['fields'])
        self.assertEqual(len(profile['_field_errors']),1)
        self.assertIn('pos_counter',profile['_field_errors'][0])
        self.assertNotIn('pos_counter',profile['layout']['film']['accordion'])
        with self.assertRaises(ValueError):self.settings.effective()
        self.assertTrue(self.camera.validate_file_template('',{},'P','F').get('errors'))

    def test_rules_explicit_events_and_controls(self):
        data={'rules':[{'set':{'doubled':'n * 2'},'visible':{'n':'n > 0'},'watch':['n'],'effects':[{'control':'invert','expr':'n > 0'}]}]}
        values,visible,effects=Workflows.rules(data,{'n':2})
        self.assertEqual(values['doubled'],4);self.assertEqual(effects,[])
        self.assertEqual(Workflows.rules(data,{'n':2},'change','other')[2],[])
        self.assertEqual(Workflows.rules(data,{'n':2},'change','n')[2],[{'control':'invert','value':True}])
        text='name: Bad\nschema_version: 1\nlayout: {}\nfilename: {pattern: "test"}\nrules: [{effects: [{control: shell, value: bad}]}]'
        with self.assertRaises(ValueError): Workflows.validate(text)

if __name__=='__main__':unittest.main()
