"""Mode normal/RP par serveur et commandes en message privé.

Couvre : défauts, choix mémorisé pseudonymisé, cible ponctuelle
multi-serveurs (A→B→A sans écraser le choix), refus RP, membre parti,
bot retiré/serveur supprimé, cible invalide, homonymes, commandes
interdites en MP, isolation économie/cooldowns entre serveurs.
"""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import anonymisation
import guild_config as g
import mp_serveur as mp

USER = 424242424242424242


class FauxMembre:
    def __init__(self, user_id=USER):
        self.id = user_id
        self.roles = []


class FauxGuild:
    def __init__(self, guild_id, nom, membres=(USER,)):
        self.id = guild_id
        self.name = nom
        self._membres = {m: FauxMembre(m) for m in membres}

    def get_member(self, user_id):
        return self._membres.get(user_id)


class FauxBot:
    def __init__(self, guilds):
        self.guilds = list(guilds)

    def get_guild(self, guild_id):
        for guild in self.guilds:
            if guild.id == guild_id:
                return guild
        return None


class BaseMp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._patches = [
            patch.object(g, "_PATH",
                         os.path.join(self.tmp.name, "guild_configs.json")),
            patch.object(g, "_LEGACY_PATH",
                         os.path.join(self.tmp.name, "absent.json")),
            patch.object(mp, "_chemin",
                         lambda: os.path.join(self.tmp.name,
                                              "mp_serveurs.json")),
            patch.dict(os.environ, {"GUILD_ID": "111"}),
        ]
        for p in self._patches:
            p.start()
        # 111 historique (rp par défaut), 222 et 333 normaux.
        self.boukistan = FauxGuild(111, "Boukistan")
        self.alpha = FauxGuild(222, "Alpha")
        self.beta = FauxGuild(333, "Beta")
        self.bot = FauxBot([self.boukistan, self.alpha, self.beta])

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self.tmp.cleanup()


class TestResolution(BaseMp):
    def test_aucun_serveur_normal(self):
        bot = FauxBot([self.boukistan])
        self.assertEqual(mp.resoudre_serveur_mp(bot, USER)[3], "aucun")

    def test_un_seul_normal_selection_auto_memorisee(self):
        bot = FauxBot([self.boukistan, self.alpha])
        guild, _m, _c, etat = mp.resoudre_serveur_mp(bot, USER)
        self.assertEqual((guild.id, etat), (222, "auto"))
        self.assertEqual(mp.serveur_choisi(USER), "222")
        self.assertEqual(mp.resoudre_serveur_mp(bot, USER)[3], "ok")

    def test_plusieurs_normaux_choix_requis(self):
        self.assertEqual(
            mp.resoudre_serveur_mp(self.bot, USER)[3], "choix_requis")

    def test_choix_memorise_pseudonymise(self):
        mp.choisir_serveur(USER, 333)
        with open(mp._chemin(), encoding="utf-8") as f:
            data = json.load(f)
        self.assertNotIn(str(USER), json.dumps(data))
        self.assertIn(anonymisation.pseudonyme(USER), data)
        self.assertEqual(os.stat(mp._chemin()).st_mode & 0o777, 0o600)
        guild, _m, _c, etat = mp.resoudre_serveur_mp(self.bot, USER)
        self.assertEqual((guild.id, etat), (333, "ok"))

    def test_serveur_choisi_passe_en_rp(self):
        mp.choisir_serveur(USER, 222)
        g.set_config(222, mode="rp")
        guild, _m, _c, etat = mp.resoudre_serveur_mp(self.bot, USER)
        self.assertEqual((guild.id, etat), (222, "rp"))
        self.assertIsNone(mp.serveur_choisi(USER))  # choix oublié

    def test_membre_parti(self):
        mp.choisir_serveur(USER, 222)
        self.alpha._membres.clear()
        guild, _m, _c, etat = mp.resoudre_serveur_mp(self.bot, USER)
        self.assertEqual(etat, "parti")
        self.assertEqual(guild.id, 222)
        self.assertIsNone(mp.serveur_choisi(USER))

    def test_bot_retire_ou_serveur_supprime(self):
        mp.choisir_serveur(USER, 222)
        bot = FauxBot([self.boukistan, self.beta])  # Alpha disparu
        guild, _m, _c, etat = mp.resoudre_serveur_mp(bot, USER)
        self.assertEqual(etat, "parti")
        self.assertIsNone(guild)

    def test_cible_ponctuelle_ne_change_pas_le_choix(self):
        mp.choisir_serveur(USER, 222)
        # Bascule rapide A -> B -> A via le paramètre serveur.
        for cible in ("333", "222", "333"):
            guild, _m, _c, etat = mp.resoudre_cible_mp(
                self.bot, USER, cible)
            self.assertEqual((str(guild.id), etat), (cible, "ok"))
            self.assertEqual(mp.serveur_choisi(USER), "222")

    def test_cible_rp_explicite_refusee(self):
        guild, _m, _c, etat = mp.resoudre_cible_mp(self.bot, USER, "111")
        self.assertEqual((guild.id, etat), (111, "rp"))

    def test_cible_invalide(self):
        for cible in ("999", "abc", "", None, "222;drop"):
            self.assertEqual(
                mp.resoudre_cible_mp(self.bot, USER, cible)[3],
                "invalide", cible)

    def test_cible_membre_parti(self):
        self.beta._membres.clear()
        self.assertEqual(
            mp.resoudre_cible_mp(self.bot, USER, "333")[3], "invalide")

    def test_homonymes_desambiguises(self):
        jumeau = FauxGuild(444, "Alpha")
        bot = FauxBot([self.alpha, jumeau])
        normaux = mp.serveurs_normaux(bot, USER)
        etiquettes = [mp.etiquette_serveur(guild, bot.guilds)
                       for guild, _m, _c in normaux]
        self.assertEqual(len(set(etiquettes)), 2)
        self.assertTrue(all("…" in e for e in etiquettes))
        # Nom unique : pas de suffixe.
        self.assertEqual(
            mp.etiquette_serveur(self.beta, self.bot.guilds), "Beta")


class TestEligibilite(unittest.TestCase):
    def test_commandes_mp_personnelles(self):
        for nom in ("help", "work", "adventure", "crime", "slut",
                    "blackjack", "roulette", "leaderboard", "balance",
                    "deposit", "withdraw", "stats", "catalog",
                    "buy-item", "use", "inventory", "collect",
                    "list-roles"):
            self.assertIn(nom, mp.COMMANDES_MP, nom)

    def test_commandes_serveur_uniquement(self):
        for nom in ("rob", "give", "give-item", "user-inventory",
                    "start", "add-money", "create-item", "test"):
            self.assertNotIn(nom, mp.COMMANDES_MP, nom)
            self.assertIn(nom, mp.COMMANDES_SERVEUR_UNIQUEMENT, nom)


class TestIsolationServeurs(BaseMp):
    """Économie et cooldowns strictement par serveur (base par guild)."""

    def test_bases_isolees(self):
        import threading
        import database
        handler = database.pythonboat_database_handler.__new__(
            database.pythonboat_database_handler)
        handler._legacy_path = os.path.join(self.tmp.name, "database.json")
        handler._guilds_dir = os.path.join(self.tmp.name, "guilds")
        handler._caches = {}
        handler._io_lock = threading.Lock()
        try:
            database.set_current_guild(222)
            contenu = handler._load_json()
            contenu["userdata"].append({
                "user_id": anonymisation.pseudonyme(USER),
                "cash": 500, "bank": 0, "last_work": 9999999999})
            handler.overwrite_json(contenu)
            database.set_current_guild(333)
            # Ni solde ni cooldown de 222 ne fuient vers 333.
            self.assertEqual(handler._load_json()["userdata"], [])
            database.set_current_guild(222)
            userdata = handler._load_json()["userdata"]
            self.assertEqual(userdata[0]["cash"], 500)
            self.assertEqual(userdata[0]["last_work"], 9999999999)
        finally:
            database.set_current_guild(None)

if __name__ == "__main__":
    unittest.main()
