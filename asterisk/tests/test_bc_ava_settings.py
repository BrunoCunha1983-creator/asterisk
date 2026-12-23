import json
import tempfile
import unittest
from pathlib import Path
from bc_ava_settings import load, save, public, effective

class AvaSettingsTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.file=self.root/"settings.json"
        self.opts=self.root/"options.json"
        self.opts.write_text(json.dumps({"ava_api_key":"legacy-secret","ava_provider":"openai_realtime","ari_port":8088}))
        self.pbx={"extensions":[{"extension":"100"},{"extension":"9000"}]}
    def tearDown(self):
        self.temp.cleanup()
    def test_persistent_and_private(self):
        result=save({"ava_enabled":True,"ava_instructions":"Português","ava_voice":"alloy"},self.pbx,self.file,self.opts)
        self.assertNotIn("legacy-secret",json.dumps(result))
        self.assertEqual(effective(self.file,self.opts)["ava_api_key"],"legacy-secret")
        self.assertEqual(load(self.file,self.opts)["ava_instructions"],"Português")
        self.assertEqual(self.file.stat().st_mode & 0o777,0o600)
    def test_provider_keys(self):
        save({"ava_provider":"google_live","api_key":"google-secret","ava_enabled":True},self.pbx,self.file,self.opts)
        save({"ava_provider":"openai_realtime"},self.pbx,self.file,self.opts)
        self.assertEqual(effective(self.file,self.opts)["ava_api_key"],"legacy-secret")
    def test_collision_and_key_validation(self):
        with self.assertRaises(ValueError):
            save({"ava_enabled":True,"ava_extension":"9000"},self.pbx,self.file,self.opts)
        with self.assertRaises(ValueError):
            save({"ava_enabled":True,"ava_provider":"google_live"},self.pbx,self.file,self.opts)
        self.assertFalse(self.file.exists())
    def test_previous_copy_and_stop(self):
        save({"ava_enabled":True,"ava_greeting":"Olá"},self.pbx,self.file,self.opts)
        save({"ava_enabled":False},self.pbx,self.file,self.opts)
        self.assertFalse(load(self.file,self.opts)["ava_enabled"])
        self.file.write_text("{")
        self.assertTrue(load(self.file,self.opts)["ava_enabled"])
