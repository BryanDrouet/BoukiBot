"""Config par serveur : mode RP/générique et modules activables."""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import guild_config as g


class TestGuildConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._path = patch.object(
            g, "_PATH", os.path.join(self.tmp.name, "guild_configs.json"))
        self._legacy = patch.object(
            g, "_LEGACY_PATH", os.path.join(self.tmp.name, "absent.json"))
        self._path.start()
        self._legacy.start()

    def tearDown(self):
        self._path.stop()
        self._legacy.stop()
        self.tmp.cleanup()

    def test_mode_par_defaut(self):
        with patch.dict(os.environ, {"GUILD_ID": "111"}):
            self.assertEqual(g.get_config(111)["mode"], "rp")
            self.assertEqual(g.get_config(222)["mode"], "generique")
            self.assertEqual(g.get_config(None)["mode"], "rp")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(g.get_config(222)["mode"], "rp")

    def test_modules_defaut_actifs(self):
        cfg = g.get_config(222)
        self.assertEqual(cfg["modules"], g.MODULES_DEFAUT)
        for module in g.MODULES_DEFAUT:
            self.assertTrue(g.module_actif(cfg, module))

    def test_set_mode_et_modules_fusion(self):
        with patch.dict(os.environ, {"GUILD_ID": "111"}):
            cfg = g.set_config(222, mode="rp", modules={"crime": False})
            self.assertEqual(cfg["mode"], "rp")
            self.assertFalse(cfg["modules"]["crime"])
            self.assertTrue(cfg["modules"]["jeux"])
            # Fusion clé par clé : crime reste désactivé.
            cfg = g.set_config(222, modules={"jeux": False})
            self.assertFalse(cfg["modules"]["crime"])
            self.assertFalse(cfg["modules"]["jeux"])
            # Relecture depuis le disque.
            relu = g.get_config(222)
            self.assertEqual(relu["mode"], "rp")
            self.assertFalse(g.module_actif(relu, "crime"))

    def test_mode_invalide_refuse(self):
        with self.assertRaises(ValueError):
            g.set_config(222, mode="micronation")

    def test_module_inconnu_ignore(self):
        cfg = g.set_config(222, modules={"inconnu": False, "crime": False})
        self.assertNotIn("inconnu", cfg["modules"])
        self.assertFalse(cfg["modules"]["crime"])


if __name__ == "__main__":
    unittest.main()
