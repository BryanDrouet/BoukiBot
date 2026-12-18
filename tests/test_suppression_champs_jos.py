"""Suppression d'un champ persistée + fonctions JOs supprimées.

Bug rapporté le 18 décembre 2026 : Bryan supprime le rôle gérant
JOs dans le dashboard, enregistre, succès affiché, mais la chip
revient. Cause : le JS omettait les champs vidés et la validation
rejetait le vide. Vider un rôle/salon/emoji et enregistrer doit
persister le vide, pour tous les champs, sans réinjection du
défaut historique. Les fonctions JOs sont supprimées.
"""
import json
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d
import guild_config as g


class TestSuppressionPersistee(unittest.TestCase):
    def test_valider_config_vide_accepte_partout(self):
        updates, erreur = d.valider_config({
            "role_gerant": "", "role_mafieux": "", "role_banque": "",
            "role_ping_annonces": "", "salon_annonces": "",
            "salon_logs": "", "salon_posts": "",
            "emoji_worked": "", "emoji_error": ""})
        self.assertIsNone(erreur)
        for champ in ("role_gerant", "role_mafieux", "role_banque",
                      "role_ping_annonces", "salon_annonces",
                      "salon_logs", "salon_posts",
                      "emoji_worked", "emoji_error"):
            self.assertEqual(updates[champ], "", champ)

    def test_structure_vide_pas_verifie(self):
        guild = types.SimpleNamespace(
            id=111, name="Test",
            roles=[types.SimpleNamespace(id=222, name="Staff",
                                         position=1)],
            channels=[types.SimpleNamespace(
                id=333, name="general",
                type=types.SimpleNamespace(name="text"))])
        updates = {"role_gerant": "", "role_ping_annonces": "",
                   "salon_logs": ""}
        self.assertIsNone(d._valider_choix_structure(guild, updates))

    def test_js_envoie_les_champs_vides(self):
        chemin = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "dashboard.py")
        with open(chemin, encoding="utf-8") as f:
            source = f.read()
        for champ in ("role_gerant", "role_mafieux", "role_banque",
                      "role_ping_annonces", "salon_annonces",
                      "salon_logs", "salon_posts"):
            self.assertIn(f'{champ}: $("cfg-', source, champ)
        self.assertNotIn("? { role_", source)
        self.assertNotIn("? { salon_", source)

    def test_vide_persiste_sans_defaut_historique(self):
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "guild_configs.json")
            with patch.object(g, "_PATH", chemin), \
                    patch.dict(os.environ, {"GUILD_ID": "111"}):
                self.assertTrue(g.get_config(111)["role_gerant"])
                cfg = g.set_config(111, role_gerant="", salon_logs="",
                                   role_ping_annonces="",
                                   emoji_worked="")
                self.assertEqual(cfg["role_gerant"], "")
                self.assertEqual(cfg["salon_logs"], "")
                relu = g.get_config(111)
                self.assertEqual(relu["role_gerant"], "")
                self.assertEqual(relu["salon_logs"], "")
                self.assertEqual(relu["role_ping_annonces"], "")
                self.assertEqual(relu["emoji_worked"], "")


class TestJosSupprimes(unittest.TestCase):
    def test_plus_de_role_jos(self):
        self.assertNotIn("role_jos", g.DEFAULTS)
        updates, erreur = d.valider_config({"role_jos": "x"})
        self.assertIsNone(updates)
        self.assertTrue(erreur)

    def test_ancien_reglage_ignore_et_retire(self):
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "guild_configs.json")
            with open(chemin, "w", encoding="utf-8") as f:
                json.dump({"222": {"role_jos": "Ancien",
                                   "nom_monnaie": "Pièce"}}, f)
            with patch.object(g, "_PATH", chemin):
                cfg = g.get_config(222)
                self.assertNotIn("role_jos", cfg)
                g.set_config(222, mode="rp")
                with open(chemin, encoding="utf-8") as f:
                    self.assertNotIn("role_jos", json.load(f)["222"])

    def test_locales_sans_jos_parite(self):
        racine = os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))
        cles = None
        for nom in sorted(os.listdir(os.path.join(racine, "locales"))):
            with open(os.path.join(racine, "locales", nom),
                      encoding="utf-8") as f:
                data = json.load(f)
            self.assertNotIn("web.config.role_jos", data, nom)
            self.assertNotIn("cmd.Nom du rôle JOs", data, nom)
            if cles is None:
                cles = set(data)
            self.assertEqual(set(data), cles, nom)


if __name__ == "__main__":
    unittest.main()
