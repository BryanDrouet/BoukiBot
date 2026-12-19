"""Config par serveur : mode normal/RP, modules activables."""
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
        # Historique en RP, nouveaux serveurs en normal.
        with patch.dict(os.environ, {"GUILD_ID": "111"}):
            self.assertEqual(g.get_config(111)["mode"], "rp")
            self.assertEqual(g.get_config(222)["mode"], "normal")
            self.assertEqual(g.get_config(None)["mode"], "normal")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(g.get_config(222)["mode"], "normal")

    def test_ancien_mode_stocke_preserve_sans_reecriture(self):
        # Ancienne valeur « rp » préservée, fichier non réécrit.
        import json
        with open(g._PATH, "w", encoding="utf-8") as f:
            json.dump({"111": {"mode": "rp", "nom_monnaie": "Bouken"}}, f)
        cfg = g.get_config(111)
        self.assertEqual(cfg["mode"], "rp")
        self.assertEqual(cfg["nom_monnaie"], "Bouken")
        with open(g._PATH, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["111"]["mode"], "rp")

    def test_defauts_nouveau_serveur(self):
        with patch.dict(os.environ, {"GUILD_ID": "111"}):
            cfg = g.get_config(222)
            self.assertNotIn("prefix", cfg)
            self.assertEqual(cfg["nom_monnaie"], "Pièce")
            self.assertEqual(cfg["monnaie"], "🪙")
            self.assertEqual(g.pluriel_monnaie(cfg), "Pièces")
            self.assertNotIn("role_jos", cfg)
            for champ in ("role_gerant", "role_mafieux", "role_banque",
                          "salon_annonces", "salon_logs",
                          "salon_posts", "role_ping_annonces",
                          "emoji_worked", "emoji_error"):
                self.assertEqual(cfg[champ], "", champ)
            # Historique : valeurs d'origine préservées.
            home = g.get_config(111)
            self.assertEqual(home["nom_monnaie"], "Bouken")
            self.assertTrue(home["role_gerant"])
            self.assertIn("salon_logs", home)  # public : ID neutralisé à zéro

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
        # Ancien « generique » accepté et converti en normal.
        cfg = g.set_config(222, mode="generique")
        self.assertEqual(cfg["mode"], "normal")
        # Historique repassable en normal par ses gérants.
        with patch.dict(os.environ, {"GUILD_ID": "111"}):
            self.assertEqual(
                g.set_config(111, mode="normal")["mode"], "normal")

    def test_module_inconnu_ignore(self):
        cfg = g.set_config(222, modules={"inconnu": False, "crime": False})
        self.assertNotIn("inconnu", cfg["modules"])
        self.assertFalse(cfg["modules"]["crime"])


if __name__ == "__main__":
    unittest.main()
