import tempfile
import unittest
from digie35.camera_mappings import CameraMappings

class AutomaticMappingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.mappings = CameraMappings(self.temp.name)

    def save(self, name, pattern):
        return self.mappings.save({'schema_version': 1, 'name': name,
            'model_regex': pattern, 'actions': {}})['saved_mapping']['id']

    def test_builtins_and_unknown(self):
        for model, expected in [('Canon EOS R6m2', 'canon-eos'), ('Nikon Z6', 'nikon-dslr'),
                ('Sony Alpha-A7 (Control)', 'sony-ilce-7m1'), ('ILCE-7', 'sony-ilce-7m1'),
                ('ILCE-7M3', 'sony-ilce-7m3'), ('ILCE-7M4', 'sony-ilce-7m3'), ('Unknown', '')]:
            with self.subTest(model=model):
                self.assertEqual(self.mappings.select_for_model(model), expected)

    def test_user_precedes_builtin_and_longest_span_wins(self):
        short = self.save('Short', 'EOS')
        self.assertEqual(self.mappings.select_for_model('Canon EOS R6m2'), short)
        longer = self.save('Long', 'EOS R6m2')
        self.assertEqual(self.mappings.select_for_model('Canon EOS R6m2'), longer)

    def test_exclusion_and_manual_only(self):
        self.save('Manual only', '')
        user = self.save('Sony except IV', r'(?i)^(?!.*ILCE-7M4).*(?:Sony|ILCE-).*')
        self.assertEqual(self.mappings.select_for_model('ILCE-7M3'), user)
        self.assertEqual(self.mappings.select_for_model('ILCE-7M4'), 'sony-ilce-7m3')
        self.assertEqual(self.mappings.select_for_model('Other'), '')

    def test_invalid_regex_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Invalid model regex'):
            self.save('Bad', '[')

    def test_settings_survive_restart(self):
        selected = self.save('User', 'Sony')
        state = {'profile_id': '', 'mapping_id': selected, 'mode': 'af', 'auto_mapping': False}
        self.mappings.save_selection(state)
        self.assertEqual(CameraMappings(self.temp.name).load_selection(), state)
        self.mappings.delete(selected)
        self.assertEqual(self.mappings.load_selection()['mapping_id'], '')

if __name__ == '__main__': unittest.main()
