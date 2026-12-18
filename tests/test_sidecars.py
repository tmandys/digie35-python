import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from lxml import etree
from digie35.storage import LocalStorage
from digie35.project_settings import ProjectSettings
from digie35.sidecars import Sidecars, metadata_context, orientation


class SidecarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.settings = ProjectSettings(LocalStorage(self.root / 'storage'))
        self.settings.save('archive', ['lightroom'], 'ctk')
        self.project = {'copyright': 'A & B <archive>', 'creators': ['Photographer'], 'description': 'Project'}
        self.film = {'description': 'Film'}
        def resolve(working, project, film):
            _, profile, workflow = self.settings.effective()
            values = {k:f.get('default', '') for k,f in profile['fields'].items()}
            values.update(working)
            return workflow, values
        self.camera = SimpleNamespace(_workflow_values=resolve,
            _gallery_settings=lambda project, film='': SimpleNamespace(load=lambda: self.film if film else self.project))

    def prepare(self, working=None, rotation=0, flipped=False):
        return Sidecars.prepare(self.settings, self.camera, 'P', 'F', working or {},
            dict(negative=True, rotation=rotation, flipped=flipped, orientation=orientation(rotation,flipped),
                 device_name='Digie35', device_id=39, hardware_version='1.05', software_version='0.9'))

    def test_inheritance_workflow_and_snapshot(self):
        job = self.prepare({'ctk_color':'CB'})
        self.project['copyright'] = 'Changed'
        self.settings.save('default', [], 'default')
        raw = self.root/'image.ARW';raw.write_bytes(b'RAW')
        self.assertEqual(job.write(raw), [str(self.root/'image.xmp')])
        tree = etree.parse(str(self.root/'image.xmp'))
        self.assertEqual(tree.xpath('string(.//*[local-name()="rights"]/*/*)'), 'A & B <archive>')
        self.assertEqual(tree.xpath('string(.//*[local-name()="creator"]/*/*)'), 'Photographer')
        self.assertFalse(tree.xpath('.//*[local-name()="description"]'))
        self.assertEqual(tree.xpath('string(.//*[local-name()="FilmDescription"])'), 'Film')
        desc=tree.xpath('.//*[local-name()="Description"]')[0]
        self.assertEqual(desc.get('{http://ns.adobe.com/camera-raw-settings/1.0/}Saturation'), '-100')
        self.assertEqual(raw.read_bytes(),b'RAW')

    def test_all_orientations(self):
        for flipped, expected in [(False,[1,6,3,8]),(True,[2,5,4,7])]:
            for rotation, value in zip([0,90,180,270],expected):
                job=self.prepare({'ctk_color':'BN'},rotation,flipped)
                tree=etree.fromstring(job.render('capture.CR3')[0][1])
                desc=tree.xpath('.//*[local-name()="Description"]')[0]
                self.assertEqual(desc.get('{http://ns.adobe.com/tiff/1.0/}Orientation'),str(value))
                self.assertEqual(desc.get('{http://ns.adobe.com/camera-raw-settings/1.0/}Saturation'),'0')
        with self.assertRaises(ValueError):orientation(45)

    def custom(self, body, extension='txt', replace=False):
        directory=self.settings.storage.directory/'sidecar_templates';directory.mkdir(exist_ok=True)
        path=directory/'test.j2'
        path.write_text('{#\nid: test\nname: Test\nschema_version: 1\nextension: '+extension+'\nreplace_extension: '+str(replace).lower()+'\n#}\n'+body)
        self.settings.save('archive',['lightroom','user:test'],'ctk')

    def test_multiple_outputs_append_and_no_overwrite(self):
        self.custom('{{ capture.filename }} {{ scan.rotation }} {{ scan.flipped }}')
        job=self.prepare(rotation=90,flipped=True)
        target=self.root/'a.CR3'
        paths=job.write(target)
        self.assertEqual(paths,[str(self.root/'a.xmp'),str(self.root/'a.CR3.txt')])
        self.assertEqual((self.root/'a.CR3.txt').read_text(),'a.CR3 90 True\n')
        original=(self.root/'a.xmp').read_bytes()
        with self.assertRaises(FileExistsError):job.write(target)
        self.assertEqual((self.root/'a.xmp').read_bytes(),original)

    def test_invalid_template_preflight_and_rollback(self):
        self.custom('{{ missing.required }}')
        with self.assertRaises(Exception):self.prepare()
        self.custom('<broken>',extension='xml')
        with self.assertRaises(etree.XMLSyntaxError):self.prepare()
        self.custom('okay')
        job=self.prepare();target=self.root/'b.CR3'
        (self.root/'b.CR3.txt').write_text('existing')
        with self.assertRaises(FileExistsError):job.write(target)
        self.assertFalse((self.root/'b.xmp').exists())
        self.assertEqual((self.root/'b.CR3.txt').read_text(),'existing')

    def test_empty_selection_and_raw_collision(self):
        self.settings.save('default',[],'default')
        self.assertEqual(self.prepare().write(self.root/'none.CR3'),[])
        self.custom('bad',extension='CR3',replace=True)
        job=self.prepare()
        with self.assertRaises(ValueError):job.paths(self.root/'same.CR3')

    def test_working_field_types(self):
        profile={'fields':{
            'tags':{'type':'list','scopes':['frame'],'persist':False},
            'flag':{'type':'checkbox','scopes':['frame'],'persist':False},
            'number':{'type':'number','scopes':['frame'],'persist':False}}}
        context=metadata_context(profile,{}, {}, {'tags':'one, two','flag':'0','number':'4'}, {})
        self.assertEqual(context['frame'],{'tags':['one','two'],'flag':False,'number':4})

if __name__ == '__main__':unittest.main()
