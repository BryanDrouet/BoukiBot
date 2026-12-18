"""Non-régression : correctifs dashboard après retest navigateur."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


class TestMojibake(unittest.TestCase):
    def test_repare_double_encodage(self):
        self.assertEqual(d.reparer_mojibake("noÃ«l"), "noël")
        self.assertEqual(d.reparer_mojibake("âœ¨"), "✨")
        self.assertEqual(d.reparer_mojibake("cafÃ©"), "café")

    def test_texte_propre_inchange(self):
        self.assertEqual(d.reparer_mojibake("déjà propre ✨"),
                         "déjà propre ✨")
        self.assertEqual(d.reparer_mojibake(""), "")
        self.assertIsNone(d.reparer_mojibake(None))

    def test_items_repares_en_lecture(self):
        items = d._items_valides({"items": [
            {"name": "x", "display_name": "noÃ«l",
             "description": "âœ¨"}]})
        self.assertEqual(items[0]["display_name"], "noël")
        self.assertEqual(items[0]["description"], "✨")


class TestInterfaceRetest(unittest.TestCase):
    def test_presence_lecture_seule_et_emojis(self):
        js = d._JS
        self.assertIn("appliquerEtatPresence", js)
        self.assertIn('btn-presence-enregistrer").disabled', js)
        self.assertIn('btn-presence-defaut").disabled', js)
        self.assertIn("presence-lecture-seule", js)
        self.assertIn("cdn.discordapp.com/emojis/", js)
        self.assertIn("ajouterTexteAvecEmojis", js)
        self.assertIn("deja_defaut", js)


class TestVariablesDefaut(unittest.TestCase):
    def test_migration_ancien_modele_zero(self):
        import database
        content = {"variables": [
            {"name": "crime", "delay": 60, "min_revenue": 0,
             "max_revenue": 0, "proba": 30,
             "min_lose_amount_percentage": 100,
             "max_lose_amount_percentage": 200,
             "win_phrases": ["perso"]},
            {"name": "work", "delay": 10, "min_revenue": 50,
             "max_revenue": 200},
        ]}
        self.assertTrue(database.migrer_variables_defaut(content))
        crime = content["variables"][0]
        self.assertGreater(crime["max_revenue"], 0)
        self.assertEqual(crime["win_phrases"], ["perso"])

    def test_reglage_manuel_jamais_ecrase(self):
        import database
        content = {"variables": [
            {"name": "crime", "delay": 60, "min_revenue": 0,
             "max_revenue": 999, "proba": 30,
             "min_lose_amount_percentage": 100,
             "max_lose_amount_percentage": 200}]}
        self.assertFalse(database.migrer_variables_defaut(content))
        self.assertEqual(content["variables"][0]["max_revenue"], 999)

    def test_nouvelle_base_jouable(self):
        import database
        for module in database._base_par_defaut()["variables"]:
            for cle in ("min_revenue", "max_revenue", "proba"):
                if cle in module:
                    self.assertGreater(module[cle], 0, module["name"])


if __name__ == "__main__":
    unittest.main()
