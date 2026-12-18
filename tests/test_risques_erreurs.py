"""Lot risques audit d'erreurs : concurrence, vendeur, bornes, JSON
corrompu, embeds, tracebacks, permissions dashboard, cache membres."""
import asyncio
import io
import json
import logging
import os
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("BOT_TOKEN", "test")

import anonymisation
import database
import discord
import json_secours
import presentation
from variables_modules import normaliser_variables, valider_variable

USER = 111111111111111111
VENDEUR = 222222222222222222
GUILD = 333333333333333333


def _handler(tmp):
    handler = database.pythonboat_database_handler.__new__(
        database.pythonboat_database_handler)
    handler._legacy_path = os.path.join(tmp, "database.json")
    handler._guilds_dir = os.path.join(tmp, "guilds")
    handler._caches = {}
    handler._io_lock = threading.Lock()
    handler._currency_symbol_override = None
    handler.client = None
    handler.variable_dict = {"slut": 0, "crime": 1, "work": 2,
                             "rob": 3, "adventure": 4}
    handler.discord_error_rgb_code = discord.Color.red()
    handler.discord_blue_rgb_code = discord.Color.blue()
    handler.discord_success_rgb_code = discord.Color.green()
    return handler


def _compte(user_id, cash=0, bank=0):
    return {"user_id": anonymisation.pseudonyme(user_id), "cash": cash,
            "bank": bank, "items": "none", "used_items": "none"}


class FauxSalon:
    def __init__(self):
        self.envois = []

    async def send(self, contenu=None, **kwargs):
        await asyncio.sleep(0.01)  # fenêtre de course réelle
        self.envois.append(contenu)
        return SimpleNamespace(id=1)


class TestConcurrence(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.handler = _handler(self.tmp.name)
        database.set_current_guild(GUILD)
        contenu = self.handler._load_json()
        contenu["userdata"] = [_compte(USER, cash=1000)]
        contenu["items"] = [{
            "name": "vip", "display_name": "VIP", "price": 1000,
            "required_roles": ["none"], "given_roles": ["none"],
            "removed_roles": ["none"], "excluded_roles": ["none"],
            "maximum_balance": "none", "amount_in_stock": 1,
            "max_amount": "unlimited",
            "expiration_date": "2999-01-01 00:00:00.000000",
            "reply_message": "", "vendeur": f"<@{VENDEUR}>"}]
        self.handler.overwrite_json(contenu)

    def tearDown(self):
        database.set_current_guild(None)
        self.tmp.cleanup()

    async def _acheter(self):
        # Même patron que main.executer_commande : verrou par serveur.
        async with self.handler.verrou_base():
            return await self.handler.buy_item(
                USER, FauxSalon(), "Acheteur", None, "vip", 1, [],
                SimpleNamespace(roles=[]),
                SimpleNamespace(remove_roles=AsyncMock(),
                                add_roles=AsyncMock()))

    async def test_deux_achats_stock_un_un_seul_passe(self):
        resultats = await asyncio.gather(self._acheter(),
                                         self._acheter())
        statuts = sorted(r[0] for r in resultats)
        self.assertEqual(statuts, ["error", "success"])
        contenu = self.handler._load_json()
        acheteur = contenu["userdata"][0]
        self.assertEqual(acheteur["cash"], 0)
        self.assertEqual(contenu["items"][0]["amount_in_stock"], 0)

    async def test_vendeur_credite_dans_la_meme_base(self):
        statut, info = await self._acheter()
        self.assertEqual(statut, "success")
        self.assertEqual(info["price"], 1000)
        contenu = self.handler._load_json()
        vendeur = [u for u in contenu["userdata"]
                   if u["user_id"] == anonymisation.pseudonyme(VENDEUR)]
        self.assertEqual(len(vendeur), 1)
        self.assertEqual(vendeur[0]["cash"], 1000)

    async def test_blackjack_mise_reservee_pendant_la_partie(self):
        soldes_pendant = []

        class FauxJeu:
            def __init__(self, *a):
                pass

            async def play(self, *a):
                contenu = self.handler_ref._load_json()
                soldes_pendant.append(contenu["userdata"][0]["cash"])
                return "win"

        jeu = FauxJeu()
        jeu.handler_ref = self.handler
        with patch.object(database, "blackjack_discord_implementation",
                          lambda *a: jeu):
            statut, _ = await self.handler.blackjack(
                USER, "100", None, FauxSalon(), "Joueur", None, None)
        self.assertEqual(statut, "success")
        self.assertEqual(soldes_pendant, [900])  # mise déjà débitée
        contenu = self.handler._load_json()
        self.assertEqual(contenu["userdata"][0]["cash"], 1100)


class TestCacheMembres(unittest.IsolatedAsyncioTestCase):
    async def test_clean_avorte_si_cache_incomplet(self):
        with tempfile.TemporaryDirectory() as tmp:
            handler = _handler(tmp)
            database.set_current_guild(GUILD)
            try:
                contenu = handler._load_json()
                contenu["userdata"] = [_compte(USER, cash=500)]
                handler.overwrite_json(contenu)

                async def chunk_ko():
                    raise RuntimeError("intent absent")

                serveur = SimpleNamespace(
                    members=[], member_count=50, chunk=chunk_ko)
                statut, _ = await handler.clean_leaderboard(serveur)
                self.assertEqual(statut, "error")
                self.assertEqual(
                    len(handler._load_json()["userdata"]), 1)
            finally:
                database.set_current_guild(None)


class TestVariablesModules(unittest.TestCase):
    def test_bornes_et_types(self):
        self.assertEqual(valider_variable("proba", 50), (50, None))
        self.assertIsNotNone(valider_variable("proba", 101)[1])
        self.assertIsNotNone(valider_variable("delay", -1)[1])
        self.assertIsNotNone(valider_variable("delay", "abc")[1])
        self.assertIsNotNone(valider_variable("delay", True)[1])
        self.assertIsNotNone(valider_variable("win_phrases", 3)[1])
        self.assertEqual(valider_variable("delay", "60"), (60, None))

    def test_coherence_min_max(self):
        module = {"min_revenue": 100, "max_revenue": 200}
        self.assertIsNotNone(
            valider_variable("min_revenue", 300, module)[1])
        self.assertIsNone(valider_variable("max_revenue", 300, module)[1])

    def test_normalisation_anciennes_chaines(self):
        contenu = {"variables": [{"name": "work", "delay": "10",
                                  "min_revenue": "50"}]}
        self.assertTrue(normaliser_variables(contenu))
        self.assertEqual(contenu["variables"][0]["delay"], 10)


class TestJsonCorrompu(unittest.TestCase):
    def test_quarantaine_sans_ecrasement(self):
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "config.json")
            with open(chemin, "w") as f:
                f.write("{pas du json")
            self.assertEqual(json_secours.charger_json(chemin, {}), {})
            self.assertFalse(os.path.exists(chemin))
            sauvegardes = [n for n in os.listdir(tmp)
                           if ".corrompu-" in n]
            self.assertEqual(len(sauvegardes), 1)
            with open(os.path.join(tmp, sauvegardes[0])) as f:
                self.assertEqual(f.read(), "{pas du json")
            json_secours.ecrire_json(chemin, {"ok": True})
            self.assertEqual(json_secours.charger_json(chemin),
                             {"ok": True})

    def test_mauvais_type_quarantaine(self):
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "config.json")
            with open(chemin, "w") as f:
                f.write('["pas", "un", "objet"]')
            self.assertEqual(json_secours.charger_json(chemin, {}), {})
            self.assertTrue(any(".corrompu-" in n
                                for n in os.listdir(tmp)))


class TestEmbedsEtLogs(unittest.TestCase):
    def test_troncature_limites_discord(self):
        embed = discord.Embed(title="x" * 300,
                              description="y" * 5000)
        for _ in range(30):
            embed.add_field(name="n" * 300, value="v" * 2000)
        presentation.tronquer_embed(embed)
        self.assertLessEqual(len(embed.title), 256)
        self.assertLessEqual(len(embed.description), 4096)
        self.assertLessEqual(len(embed.fields), 25)
        total = len(embed.title) + len(embed.description) + sum(
            len(c.name) + len(c.value) for c in embed.fields)
        self.assertLessEqual(total, 6000)

    def test_traceback_redige(self):
        flux = io.StringIO()
        logger = logging.getLogger("test-risques")
        logger.handlers.clear()
        logger.propagate = False
        logger.setLevel(logging.INFO)
        logger.addHandler(logging.StreamHandler(flux))
        anonymisation.installer_filtre_logs(logger)
        try:
            raise ValueError(f"user {USER} token "
                             "abcdefghijklmnopqrstuvwx.abcdef."
                             "abcdefghijklmnopqrstuvwxyz123456")
        except ValueError:
            logger.exception("boom")
        sortie = flux.getvalue()
        self.assertNotIn(str(USER), sortie)
        self.assertNotIn("abcdefghijklmnopqrstuvwx", sortie)
        self.assertIn("ValueError", sortie)


class TestPermissionsDashboard(unittest.IsolatedAsyncioTestCase):
    async def test_admin_revoque_refuse_malgre_instantane(self):
        import dashboard as d
        membre = SimpleNamespace(
            roles=[], guild_permissions=SimpleNamespace(value=0))
        guild = SimpleNamespace(
            id=GUILD, owner_id=999,
            get_member=lambda uid: membre)
        bot = SimpleNamespace(get_guild=lambda gid: guild)
        request = SimpleNamespace(app={"bot": bot})
        session = {"user": {"id": str(USER)}}
        guild_oauth = {"id": str(GUILD), "permissions": str(0x8),
                       "owner": True}
        with patch.object(d, "_get_config", return_value={}):
            autorise, _, _ = await d._peut_gerer_serveur(
                request, session, guild_oauth)
        self.assertFalse(autorise)

    async def test_membre_parti_refuse(self):
        import dashboard as d

        class NotFound(Exception):
            pass

        async def fetch_ko(uid):
            raise NotFound()

        guild = SimpleNamespace(
            id=GUILD, owner_id=999, get_member=lambda uid: None,
            fetch_member=fetch_ko)
        bot = SimpleNamespace(get_guild=lambda gid: guild)
        request = SimpleNamespace(app={"bot": bot})
        session = {"user": {"id": str(USER)}}
        guild_oauth = {"id": str(GUILD), "permissions": str(0x8),
                       "owner": False}
        with patch.object(d, "_get_config", return_value={}):
            autorise, _, _ = await d._peut_gerer_serveur(
                request, session, guild_oauth)
        self.assertFalse(autorise)


if __name__ == "__main__":
    unittest.main()
