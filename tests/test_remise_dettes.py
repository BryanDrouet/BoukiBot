"""Remise à zéro unique des dettes héritées (validée par Bryan)."""
import json
import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("BOT_TOKEN", "test")

import rgpd


class TestRemiseDettes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = self.tmp.name
        self.db = os.path.join(self.base, "database")
        os.makedirs(os.path.join(self.db, "guilds"))
        self._ecrire(os.path.join(self.db, "database.json"), {
            "userdata": [
                {"user_id": "u_a", "cash": -200000, "bank": 500},
                {"user_id": "u_b", "cash": 100, "bank": -50},
                {"user_id": "u_c", "cash": 1234, "bank": 5678},
                {"user_id": "u_d", "cash": 0, "bank": 0},
            ]})
        self._ecrire(os.path.join(self.db, "guilds", "42.json"), {
            "userdata": [{"user_id": "u_e", "cash": -1, "bank": -2}]})
        self._ecrire(os.path.join(self.db, "users.json"),
                     {"u_a": -300, "u_c": 900})

    def tearDown(self):
        self.tmp.cleanup()

    def _ecrire(self, chemin, donnees):
        with open(chemin, "w", encoding="utf-8") as f:
            json.dump(donnees, f)

    def _lire(self, chemin):
        with open(chemin, encoding="utf-8") as f:
            return json.load(f)

    def test_remise_a_zero_et_positifs_inchanges(self):
        resultat = rgpd.remettre_dettes_a_zero(self.base)
        self.assertEqual(sum(resultat.values()), 4)
        base = self._lire(os.path.join(self.db, "database.json"))
        par_id = {e["user_id"]: e for e in base["userdata"]}
        self.assertEqual((par_id["u_a"]["cash"], par_id["u_a"]["bank"]),
                         (0, 500))
        self.assertEqual((par_id["u_b"]["cash"], par_id["u_b"]["bank"]),
                         (100, 0))
        self.assertEqual((par_id["u_c"]["cash"], par_id["u_c"]["bank"]),
                         (1234, 5678))
        self.assertEqual((par_id["u_d"]["cash"], par_id["u_d"]["bank"]),
                         (0, 0))
        guilde = self._lire(os.path.join(self.db, "guilds", "42.json"))
        self.assertEqual(guilde["userdata"][0]["cash"], 0)
        self.assertEqual(guilde["userdata"][0]["bank"], 0)
        users = self._lire(os.path.join(self.db, "users.json"))
        self.assertEqual(users, {"u_a": 0, "u_c": 900})

    def test_sauvegarde_prealable_et_marqueur(self):
        rgpd.remettre_dettes_a_zero(self.base)
        sauvegarde = os.path.join(
            self.db, "database.json.avant-remise-dettes.bak")
        self.assertTrue(os.path.exists(sauvegarde))
        self.assertEqual(
            stat.S_IMODE(os.stat(sauvegarde).st_mode), 0o600)
        ancien = self._lire(sauvegarde)
        self.assertEqual(ancien["userdata"][0]["cash"], -200000)
        self.assertTrue(os.path.exists(
            os.path.join(self.db, rgpd.MARQUEUR_DETTES)))

    def test_jamais_rejouee(self):
        rgpd.remettre_dettes_a_zero(self.base)
        # Un solde négatif réapparu plus tard n'est pas retouché.
        chemin = os.path.join(self.db, "database.json")
        base = self._lire(chemin)
        base["userdata"][2]["cash"] = -999
        self._ecrire(chemin, base)
        self.assertEqual(rgpd.remettre_dettes_a_zero(self.base), {})
        self.assertEqual(
            self._lire(chemin)["userdata"][2]["cash"], -999)

    def test_journal_sans_pseudo(self):
        rgpd.remettre_dettes_a_zero(self.base)
        with open(os.path.join(self.db, "journal_rgpd.jsonl"),
                  encoding="utf-8") as f:
            journal = f.read()
        self.assertIn("remise_dettes_a_zero", journal)
        self.assertNotIn("u_a", journal)
        self.assertNotIn("u_c", journal)


if __name__ == "__main__":
    unittest.main()
