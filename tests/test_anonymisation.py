"""Pseudonymisation : HMAC, rédaction des logs, migration, RGPD.

Données factices uniquement, dossier temporaire, secret de test.
"""
import json
import logging
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import anonymisation
import rgpd

HOME = "111111111111111111"
USER = 333333333333333333
AUTRE_USER = 444444444444444444
ENV = {"DATA_PSEUDONYM_SECRET": "secret-de-test"}


def entree(user_id, cash=100):
    return {"user_id": user_id, "cash": cash, "bank": 50, "items": "none",
            "used_items": "none", "last_slut": "none", "last_work": "none",
            "last_crime": "none", "last_rob": "none",
            "last-adventure": "none"}


class TestPseudonyme(unittest.TestCase):
    def test_stable_et_format(self):
        with patch.dict(os.environ, ENV):
            a = anonymisation.pseudonyme(USER)
            self.assertEqual(a, anonymisation.pseudonyme(str(USER)))
            self.assertTrue(anonymisation.est_pseudonyme(a))
            self.assertNotIn(str(USER), a)
            self.assertEqual(anonymisation.pseudonyme(a), a)  # idempotent
            self.assertNotEqual(a, anonymisation.pseudonyme(AUTRE_USER))

    def test_secret_different_pseudonyme_different(self):
        a = anonymisation.pseudonyme(USER, env=ENV)
        b = anonymisation.pseudonyme(
            USER, env={"DATA_PSEUDONYM_SECRET": "autre-secret"})
        self.assertNotEqual(a, b)

    def test_redaction_logs(self):
        with patch.dict(os.environ, ENV):
            texte = (f"Commande de <@{USER}> ({USER}) dans <#123456789012345678> "
                     f"role <@&123456789012345679>")
            redige = anonymisation.rediger_texte(texte)
            self.assertNotIn(str(USER), redige)
            self.assertIn(anonymisation.pseudonyme_court(USER), redige)
            self.assertIn("<#123456789012345678>", redige)   # salon conservé
            self.assertIn("<@&123456789012345679>", redige)  # rôle conservé

    def test_filtre_logging(self):
        with patch.dict(os.environ, ENV):
            record = logging.LogRecord(
                "test", logging.INFO, __file__, 1,
                "Utilisateur %s a joue", (USER,), None)
            self.assertTrue(
                anonymisation.FiltreAnonymisation().filter(record))
            self.assertNotIn(str(USER), record.getMessage())


class TestMigration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = self.tmp.name
        self.db = os.path.join(self.base, "database")
        os.makedirs(os.path.join(self.db, "guilds"))
        self._env = patch.dict(os.environ, {**ENV, "GUILD_ID": HOME})
        self._env.start()
        self.ecrire(os.path.join(self.db, "database.json"), {
            "userdata": [entree(USER, cash=777), entree(AUTRE_USER)],
            "income_roles": [{"role_id": 1, "last_single_called": {
                str(USER): "2026-12-01"}}],
        })
        self.ecrire(os.path.join(self.db, "users.json"),
                    {str(USER): {"cash": 42}})

    def tearDown(self):
        self._env.stop()
        self.tmp.cleanup()

    def ecrire(self, chemin, donnees):
        with open(chemin, "w", encoding="utf-8") as f:
            json.dump(donnees, f)

    def lire(self, chemin):
        with open(chemin, encoding="utf-8") as f:
            return json.load(f)

    def test_migration_idempotente_sans_perte(self):
        resultat = rgpd.pseudonymiser_donnees_stockees(self.base)
        self.assertTrue(resultat)
        base = self.lire(os.path.join(self.db, "database.json"))
        ids = [e["user_id"] for e in base["userdata"]]
        self.assertIn(anonymisation.pseudonyme(USER), ids)
        self.assertNotIn(USER, ids)
        self.assertEqual(base["userdata"][0]["cash"], 777)  # sans perte
        appels = base["income_roles"][0]["last_single_called"]
        self.assertIn(anonymisation.pseudonyme(USER), appels)
        users = self.lire(os.path.join(self.db, "users.json"))
        self.assertEqual(
            users[anonymisation.pseudonyme(USER)]["cash"], 42)
        # Sauvegarde pré-migration présente, une seule.
        self.assertTrue(os.path.exists(os.path.join(
            self.db, "database.json.avant-pseudonymisation.bak")))
        # Idempotence : second passage sans changement.
        self.assertEqual(rgpd.pseudonymiser_donnees_stockees(self.base), {})

    def test_export_suppression_apres_migration(self):
        rgpd.pseudonymiser_donnees_stockees(self.base)
        export = rgpd.exporter_donnees(HOME, USER, base_dir=self.base)
        self.assertEqual(export["economie"]["cash"], 777)
        self.assertEqual(export["solde_vendeur"]["cash"], 42)
        bilan = rgpd.supprimer_donnees(HOME, USER, base_dir=self.base)
        self.assertTrue(bilan["economie_supprimee"])
        self.assertTrue(bilan["solde_vendeur_supprime"])
        base = self.lire(os.path.join(self.db, "database.json"))
        self.assertEqual(len(base["userdata"]), 1)
        # Journal : pseudonyme, jamais l'ID en clair.
        with open(os.path.join(self.db, "journal_rgpd.jsonl"),
                  encoding="utf-8") as f:
            journal = f.read()
        self.assertNotIn(str(USER), journal)
        self.assertIn(anonymisation.pseudonyme(USER), journal)

    def test_purge_sauvegardes_migration(self):
        rgpd.pseudonymiser_donnees_stockees(self.base)
        sauvegarde = os.path.join(
            self.db, "database.json.avant-pseudonymisation.bak")
        vieux = os.path.getmtime(sauvegarde) - 31 * 86400
        os.utime(sauvegarde, (vieux, vieux))
        self.assertGreaterEqual(
            rgpd.purger_sauvegardes_migration(self.base), 1)
        self.assertFalse(os.path.exists(sauvegarde))


if __name__ == "__main__":
    unittest.main()
