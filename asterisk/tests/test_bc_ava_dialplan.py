import tempfile
import unittest
from pathlib import Path
from bc_ava import install_dialplan

class AvaDialplanTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.conf=Path(self.tmp.name)
        self.original="[from-internal]\nexten => 100,1,Dial(PJSIP/100)\n[from-dongle]\nexten => s,1,Goto(from-internal,100,1)\n"
        (self.conf/"extensions.conf").write_text(self.original)
        self.pbx={"extensions":[{"extension":"100"}],"ivrs":[]}
        self.opt={"ava_enabled":True,"ava_extension":"*70","ava_provider":"openai_realtime","ava_fallback_extension":"100"}
    def tearDown(self):
        self.tmp.cleanup()
    def test_existing_route_and_idempotence(self):
        self.assertEqual(install_dialplan(self.opt,self.pbx,self.conf),"*70")
        install_dialplan(self.opt,self.pbx,self.conf)
        main=(self.conf/"extensions.conf").read_text()
        generated=(self.conf/"extensions_bc_ava.conf").read_text()
        self.assertEqual(main.count("include => bc-ava"),1)
        self.assertEqual(main.count("#include extensions_bc_ava.conf"),1)
        self.assertIn("exten => s,1,Goto(from-internal,100,1)",main)
        self.assertIn("Stasis(asterisk-ai-voice-agent)",generated)
        self.assertIn("Goto(from-internal,100,1)",generated)
    def test_collision(self):
        with self.assertRaises(ValueError):
            install_dialplan({**self.opt,"ava_extension":"100"},self.pbx,self.conf)
        self.assertEqual((self.conf/"extensions.conf").read_text(),self.original)
    def test_disabled(self):
        install_dialplan(self.opt,self.pbx,self.conf)
        install_dialplan({"ava_enabled":False},self.pbx,self.conf)
        self.assertNotIn("include => bc-ava\n",(self.conf/"extensions.conf").read_text())
        self.assertNotIn("exten => *70",(self.conf/"extensions_bc_ava.conf").read_text())
