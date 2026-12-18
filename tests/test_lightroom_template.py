import unittest
from pathlib import Path
from jinja2 import Environment, StrictUndefined
from lxml import etree

TEMPLATE = Path(__file__).resolve().parents[1] / 'digie35/sidecar_templates/lightroom.xmp'

class LightroomTemplateTests(unittest.TestCase):
    def render(self, frame=None, scan=None, color='color'):
        context = dict(negative=False, orientation=1)
        context.update(scan or {})
        output = Environment(autoescape=True, undefined=StrictUndefined).from_string(TEMPLATE.read_text()).render(
            project={}, film={'color': color}, frame=frame or {}, scan=context)
        return etree.fromstring(output.encode())

    def value(self, tree, tag):
        return tree.xpath('string(.//*[local-name()="' + tag + '"])')

    def test_archive_fields_and_escaping(self):
        text = 'Praha & Holice <archiv> "test"'
        frame = dict(title=text, description=text, user_comment=text, headline=text,
                     copyright=text, copyright_marked=False, creators=[text, 'Other'],
                     country='Cesko', country_code='CZ', state=text, city=text, sublocation=text,
                     date_created='1920-09', contact_email='a&b@example.test',
                     contact_website='https://example.test/?a=1&b=2', persons=[text, 'Other'],
                     event=text, source=text, instructions=text, keywords=[text])
        tree = self.render(frame, dict(device_id=0, hardware_version='1.05', software_version='0.9.3'))
        for tag in ('title','description','UserComment','Headline','rights','Location','Event','Source'):
            self.assertEqual(self.value(tree,tag),text)
        self.assertEqual(self.value(tree,'Marked'),'False')
        self.assertEqual(self.value(tree,'DateCreated'),'1920-09')
        self.assertEqual(self.value(tree,'CiEmailWork'),frame['contact_email'])
        self.assertEqual(self.value(tree,'CiUrlWork'),frame['contact_website'])
        self.assertEqual(len(tree.xpath('.//*[local-name()="PersonInImage"]/*/*')),2)
        self.assertEqual(self.value(tree,'Instructions'), 'Digitized with Digie35, HW 1.05, S/N 0, SW 0.9.3; '+text)
        self.assertEqual(self.value(tree,'DeviceID'),'0')

    def test_optional_fields_and_gps_references(self):
        tree=self.render()
        for tag in ('Marked','UserComment','CreatorContactInfo','PersonInImage','Event','DateCreated','GPSAltitude','GPSImgDirection'):
            self.assertFalse(tree.xpath('.//*[local-name()="'+tag+'"]'))
        self.assertEqual(self.value(tree,'Instructions'),'Digitized with Digie35')
        tree=self.render(dict(gps_altitude=0,gps_direction=0,gps_latitude='50,5.0N'))
        for tag in ('GPSAltitude','GPSImgDirection','GPSLatitude'):
            self.assertFalse(tree.xpath('.//*[local-name()="'+tag+'"]'))
        tree=self.render(dict(gps_altitude='0/1',gps_altitude_ref=0,gps_direction='0/1',gps_direction_ref='T',
                              gps_latitude='50,5.0N',gps_longitude='14,25.0E'))
        self.assertEqual(self.value(tree,'GPSAltitude'),'0/1')
        self.assertEqual(self.value(tree,'GPSAltitudeRef'),'0')
        self.assertEqual(self.value(tree,'GPSImgDirectionRef'),'T')
        self.assertEqual(self.value(tree,'GPSLatitude'),'50,5.0N')

    def test_processing_and_partial_dates(self):
        for negative in (True,False):
            for color in ('color','monochrome'):
                for orientation in range(1,9):
                    tree=self.render(scan=dict(negative=negative,orientation=orientation),color=color)
                    desc=tree.find('.//{http://www.w3.org/1999/02/22-rdf-syntax-ns#}Description')
                    self.assertEqual(desc.get('{http://ns.adobe.com/tiff/1.0/}Orientation'),str(orientation))
                    self.assertEqual(desc.get('{http://ns.adobe.com/camera-raw-settings/1.0/}Saturation'),'-100' if color=='monochrome' else '0')
        for date in ('1920','1920-09','1920-09-01'):
            self.assertEqual(self.value(self.render(dict(date_created=date)),'DateCreated'),date)
        self.assertEqual(self.value(self.render(dict(copyright_marked=True)),'Marked'),'True')

if __name__ == '__main__':
    unittest.main()
