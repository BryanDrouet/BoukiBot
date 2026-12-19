"""RGPD : export, suppression, purge des serveurs partis, logs.

Données factices uniquement, tout se passe dans un dossier temporaire
(base_dir / dossier cache injectés).
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import anonymisation
import rgpd

HOME = "111111111111111111"
AUTRE = "222222222222222222"
USER = 333333333333333333
AUTRE_USER = 444444444444444444
MAINTENANT = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def entree(user_id, cash=100):
    return {"user_id": user_id, "cash": cash, "bank": 50, "items": "none",
            "used_items": "none", "last_slut": "none", "last_work": "none",
            "last_crime": "none", "last_rob": "none",
            "last-adventure": "none"}


class BaseRgpd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = self.tmp.name
        self.db = os.path.join(self.base, "database")
        os.makedirs(os.path.join(self.db, "guilds"))
        self._env = patch.dict(os.environ, {"GUILD_ID": HOME})
        self._env.start()
        self.ecrire(os.path.join(self.db, "database.json"), {
            "userdata": [entree(USER, cash=777), entree(AUTRE_USER)],
            "income_roles": [{"role_id": 1, "last_single_called": {
                str(USER): "2026-12-01", str(AUTRE_USER): "2026-12-02"}}],
        })
        self.ecrire(os.path.join(self.db, "guilds", f"{AUTRE}.json"), {
            "userdata": [entree(USER, cash=5)],
            "income_roles": [],
        })
        self.ecrire(os.path.join(self.db, "users.json"),
                    {str(USER): {"cash": 42}, str(AUTRE_USER): {"cash": 1}})
        self.ecrire(os.path.join(self.db, "guild_configs.json"),
                    {HOME: {"mode": "rp"}, AUTRE: {"mode": "generique"}})

    def tearDown(self):
        self._env.stop()
        self.tmp.cleanup()

    def ecrire(self, chemin, donnees):
        with open(chemin, "w", encoding="utf-8") as f:
            json.dump(donnees, f)

    def lire(self, chemin):
        with open(chemin, encoding="utf-8") as f:
            return json.load(f)


class TestExport(BaseRgpd):
    def test_export_serveur_historique(self):
        export = rgpd.exporter_donnees(HOME, USER, base_dir=self.base)
        json.dumps(export)  # sérialisable
        self.assertEqual(export["guild_id"], HOME)
        self.assertEqual(export["user_id"], str(USER))
        self.assertTrue(export["generated_at"])
        self.assertEqual(export["economie"]["cash"], 777)
        self.assertEqual(export["solde_vendeur"], {"cash": 42})
        self.assertIn("posts", export["note"])

    def test_export_autre_serveur_isole(self):
        export = rgpd.exporter_donnees(AUTRE, USER, base_dir=self.base)
        self.assertEqual(export["economie"]["cash"], 5)

    def test_export_utilisateur_absent(self):
        export = rgpd.exporter_donnees(HOME, 999999999999999999,
                                       base_dir=self.base)
        self.assertIsNone(export["economie"])
        self.assertIsNone(export["solde_vendeur"])

    def test_export_solde_zero_conserve(self):
        self.ecrire(os.path.join(self.db, "users.json"), {str(USER): 0})
        export = rgpd.exporter_donnees(HOME, USER, base_dir=self.base)
        self.assertEqual(export["solde_vendeur"], 0)

    def test_id_invalide_refuse(self):
        with self.assertRaises(ValueError):
            rgpd.exporter_donnees("../etc", USER, base_dir=self.base)
        with self.assertRaises(ValueError):
            rgpd.supprimer_donnees(HOME, "abc", base_dir=self.base)


class TestSuppression(BaseRgpd):
    def test_suppression_complete_et_journal(self):
        resume = rgpd.supprimer_donnees(HOME, USER, base_dir=self.base)
        self.assertEqual(resume, {"economie_supprimee": True,
                                  "solde_vendeur_supprime": True})
        base = self.lire(os.path.join(self.db, "database.json"))
        self.assertEqual([e["user_id"] for e in base["userdata"]],
                         [AUTRE_USER])
        appels = base["income_roles"][0]["last_single_called"]
        self.assertNotIn(str(USER), appels)
        self.assertIn(str(AUTRE_USER), appels)
        users = self.lire(os.path.join(self.db, "users.json"))
        self.assertNotIn(str(USER), users)
        self.assertIn(str(AUTRE_USER), users)
        # L'autre serveur n'est pas touché par la suppression sur HOME.
        autre = self.lire(os.path.join(self.db, "guilds", f"{AUTRE}.json"))
        self.assertEqual(len(autre["userdata"]), 1)
        # Journal : pseudonyme seulement, aucune donnée supprimée.
        with open(os.path.join(self.db, "journal_rgpd.jsonl"),
                  encoding="utf-8") as f:
            lignes = [json.loads(l) for l in f if l.strip()]
        self.assertEqual(len(lignes), 1)
        self.assertEqual(lignes[0]["action"], "suppression")
        self.assertEqual(
            lignes[0]["user_pseudonyme"],
            anonymisation.pseudonyme(USER))
        self.assertNotIn(str(USER), json.dumps(lignes[0]))
        self.assertNotIn("777", json.dumps(lignes[0]))

    def test_suppression_sans_donnees(self):
        resume = rgpd.supprimer_donnees(HOME, 999999999999999999,
                                        base_dir=self.base)
        self.assertEqual(resume, {"economie_supprimee": False,
                                  "solde_vendeur_supprime": False})


class TestServeursPartis(BaseRgpd):
    def marques(self):
        chemin = os.path.join(self.db, "serveurs_partis.json")
        return self.lire(chemin) if os.path.exists(chemin) else {}

    def test_pas_de_purge_avant_delai(self):
        rgpd.marquer_depart_serveur(AUTRE, base_dir=self.base,
                                    maintenant=MAINTENANT)
        purges = rgpd.purger_serveurs_partis(
            [], delai_jours=30, base_dir=self.base,
            maintenant=MAINTENANT + timedelta(days=29))
        self.assertEqual(purges, [])
        self.assertTrue(os.path.exists(
            os.path.join(self.db, "guilds", f"{AUTRE}.json")))
        self.assertIn(AUTRE, self.marques())

    def test_purge_apres_delai(self):
        rgpd.marquer_depart_serveur(AUTRE, base_dir=self.base,
                                    maintenant=MAINTENANT)
        purges = rgpd.purger_serveurs_partis(
            [HOME], delai_jours=30, base_dir=self.base,
            maintenant=MAINTENANT + timedelta(days=30))
        self.assertEqual(purges, [AUTRE])
        self.assertFalse(os.path.exists(
            os.path.join(self.db, "guilds", f"{AUTRE}.json")))
        configs = self.lire(os.path.join(self.db, "guild_configs.json"))
        self.assertNotIn(AUTRE, configs)
        self.assertIn(HOME, configs)
        self.assertNotIn(AUTRE, self.marques())

    def test_retour_du_bot_retire_la_marque(self):
        rgpd.marquer_depart_serveur(AUTRE, base_dir=self.base,
                                    maintenant=MAINTENANT)
        purges = rgpd.purger_serveurs_partis(
            [HOME, AUTRE], delai_jours=30, base_dir=self.base,
            maintenant=MAINTENANT + timedelta(days=90))
        self.assertEqual(purges, [])
        self.assertNotIn(AUTRE, self.marques())
        self.assertTrue(os.path.exists(
            os.path.join(self.db, "guilds", f"{AUTRE}.json")))

    def test_serveur_historique_jamais_purge(self):
        self.assertIsNone(rgpd.marquer_depart_serveur(
            HOME, base_dir=self.base, maintenant=MAINTENANT))
        self.assertNotIn(HOME, self.marques())
        # Même avec une marque forcée à la main, HOME survit.
        self.ecrire(os.path.join(self.db, "serveurs_partis.json"),
                    {HOME: (MAINTENANT - timedelta(days=365)).isoformat()})
        purges = rgpd.purger_serveurs_partis(
            [], delai_jours=30, base_dir=self.base, maintenant=MAINTENANT)
        self.assertEqual(purges, [])
        self.assertTrue(os.path.exists(
            os.path.join(self.db, "database.json")))
        configs = self.lire(os.path.join(self.db, "guild_configs.json"))
        self.assertIn(HOME, configs)

    def test_marquage_garde_la_premiere_date(self):
        premiere = rgpd.marquer_depart_serveur(
            AUTRE, base_dir=self.base, maintenant=MAINTENANT)
        seconde = rgpd.marquer_depart_serveur(
            AUTRE, base_dir=self.base,
            maintenant=MAINTENANT + timedelta(days=10))
        self.assertEqual(premiere, seconde)


class TestLogsCache(unittest.TestCase):
    def test_purge_logs_anciens_seulement(self):
        with tempfile.TemporaryDirectory() as tmp:
            vieux = os.path.join(tmp, "logs_2026-01-01_00-00-00.txt")
            recent = os.path.join(tmp, "logs_2026-12-18_00-00-00.txt")
            autre = os.path.join(tmp, "autre.txt")
            for chemin in (vieux, recent, autre):
                with open(chemin, "w", encoding="utf-8") as f:
                    f.write("x")
            ancien = (MAINTENANT - timedelta(days=31)).timestamp()
            os.utime(vieux, (ancien, ancien))
            os.utime(autre, (ancien, ancien))
            frais = MAINTENANT.timestamp()
            os.utime(recent, (frais, frais))
            supprimes = rgpd.purger_logs_cache(
                dossier=tmp, retention_jours=30, maintenant=MAINTENANT)
            self.assertEqual(supprimes, 1)
            self.assertFalse(os.path.exists(vieux))
            self.assertTrue(os.path.exists(recent))
            self.assertTrue(os.path.exists(autre))

    def test_dossier_absent(self):
        self.assertEqual(
            rgpd.purger_logs_cache(dossier="/inexistant/cache-test"),
            0)


if __name__ == "__main__":
    unittest.main()
