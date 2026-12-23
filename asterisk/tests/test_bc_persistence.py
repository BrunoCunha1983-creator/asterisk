import json
import tempfile
import unittest
from pathlib import Path
from bc_persistence import atomic_text, recover, save_json, load_json, snapshot, restore_missing

class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.c=Path(self.temp.name)/"config"
        self.b=Path(self.temp.name)/"backup"
        self.p=self.c/"state/pbx.json"
        self.s=self.c/"state/secrets.json"
        self.state={"extensions":[{"extension":"123","secret":"test"}],"routes":{"incoming_target":"123"}}
        self.sec={"ami_user":"u","ami_password":"p","ari_user":"u","ari_password":"q"}
        recover(self.c,self.b)
        save_json(self.p,self.state,self.c,self.b)
        save_json(self.s,self.sec,self.c,self.b)
        recover(self.c,self.b,False)
    def tearDown(self):
        self.temp.cleanup()
    def test_truncation_and_missing(self):
        self.p.write_text("{")
        self.s.unlink()
        self.assertEqual(set(recover(self.c,self.b)),{"pbx.json","secrets.json"})
        self.assertEqual(load_json(self.p,{},self.c,self.b),self.state)
        self.assertEqual(json.loads(self.s.read_text()),self.sec)
    def test_latest_and_previous(self):
        new={"extensions":[],"routes":{"incoming_target":"456"}}
        save_json(self.p,new,self.c,self.b)
        self.p.unlink()
        recover(self.c,self.b)
        self.assertEqual(json.loads(self.p.read_text()),new)
        self.assertEqual(json.loads((self.b/"previous/state/pbx.json").read_text()),self.state)
    def test_no_default_after_corruption(self):
        self.p.write_text("")
        (self.b/"current/state/pbx.json").write_text("bad")
        with self.assertRaises(RuntimeError):
            recover(self.c,self.b)
        self.assertEqual(self.p.read_text(),"")
    def test_restore_missing_only(self):
        p=self.c/"asterisk/pjsip.conf"
        atomic_text(p,"[original]\n")
        snapshot(self.c,self.b)
        p.write_text("[edit]\n")
        restore_missing(self.c,self.b)
        self.assertEqual(p.read_text(),"[edit]\n")
        p.unlink()
        restore_missing(self.c,self.b)
        self.assertEqual(p.read_text(),"[original]\n")

class ReinstallTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.c=Path(self.temp.name)/"config"
        self.b=Path(self.temp.name)/"backup"
        self.p=self.c/"state/pbx.json"
        self.s=self.c/"state/secrets.json"
        self.sec={"ami_user":"u","ami_password":"p","ari_user":"u","ari_password":"q"}
        save_json(self.s,self.sec,self.c,self.b)
    def tearDown(self):
        self.temp.cleanup()
    def test_interrupted_first_install(self):
        self.assertEqual(recover(self.c,self.b),[])
        self.assertFalse(self.p.exists())
        self.assertEqual(json.loads(self.s.read_text()),self.sec)
    def test_legacy_missing_routes(self):
        atomic_text(self.p,json.dumps({"extensions":[{"extension":"101","secret":"keep"}],"ivrs":[{"id":"old"}]}))
        self.assertIn("pbx.json",recover(self.c,self.b))
        data=json.loads(self.p.read_text())
        self.assertEqual(data["extensions"][0]["secret"],"keep")
        self.assertEqual(data["ivrs"],[{"id":"old"}])
        self.assertEqual(data["routes"],{})
    def test_legacy_path(self):
        atomic_text(self.c/"pbx.json",json.dumps({"extensions":[],"routes":{}}))
        self.assertIn("pbx.json",recover(self.c,self.b))
    def test_old_configuration_not_reset_without_consent(self):
        f=self.c/"asterisk/pjsip_gui.conf"
        atomic_text(f,"[101]\ntype=endpoint\n")
        with self.assertRaises(RuntimeError):
            recover(self.c,self.b)
        self.assertFalse(self.p.exists())
        self.assertEqual(f.read_text(),"[101]\ntype=endpoint\n")
    def test_explicit_recovery_archives_old_configuration(self):
        f=self.c/"asterisk/pjsip_gui.conf"
        atomic_text(f,"[101]\ntype=endpoint\n")
        atomic_text(self.p,"{broken")
        recover(self.c,self.b,initialize_missing=True)
        self.assertFalse(self.p.exists())
        archived=list((self.b/"manual-recovery").glob("*/asterisk/pjsip_gui.conf"))
        self.assertEqual(len(archived),1)
        self.assertEqual(archived[0].read_text(),f.read_text())
        self.assertEqual(json.loads(self.s.read_text()),self.sec)
        with self.assertRaises(RuntimeError):
            recover(self.c,self.b,initialize_missing=True)


class SpoolMigrationTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.c=self.root/"config"
        self.legacy=self.root/"old-spool"
        self.conf=self.c/"asterisk/asterisk.conf"
        self.target=self.c/"runtime/spool"
        atomic_text(self.conf,"[directories]\nastspooldir => /var/spool/asterisk\n[options]\nverbose = 3\n")
        atomic_text(self.legacy/"voicemail/100/INBOX/msg0000.txt","old voicemail")
    def tearDown(self):
        self.temp.cleanup()
    def test_no_directory_rename_and_idempotent(self):
        from bc_persistence import migrate_spool, spool_path
        from unittest.mock import patch
        with patch("pathlib.Path.rename",side_effect=OSError(18,"Invalid cross-device link")):
            self.assertEqual(migrate_spool(self.c,self.legacy),self.target)
            self.assertEqual(spool_path(self.c),self.target)
            self.assertTrue(self.legacy.is_dir())
            msg=self.target/"voicemail/100/INBOX/msg0000.txt"
            self.assertEqual(msg.read_text(),"old voicemail")
            msg.unlink()
            migrate_spool(self.c,self.legacy)
            self.assertFalse(msg.exists())
    def test_existing_copy_not_overwritten(self):
        from bc_persistence import migrate_spool
        msg=self.target/"voicemail/100/INBOX/msg0000.txt"
        atomic_text(msg,"new voicemail")
        migrate_spool(self.c,self.legacy)
        self.assertEqual(msg.read_text(),"new voicemail")
    def test_custom_path_preserved(self):
        from bc_persistence import migrate_spool
        custom=self.root/"custom"
        atomic_text(self.conf,"[directories]\nastspooldir => "+str(custom)+"\n")
        self.assertEqual(migrate_spool(self.c,self.legacy),custom)
        self.assertFalse(self.target.exists())
