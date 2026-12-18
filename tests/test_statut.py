"""Panel statut et shards : état agrégé, page /statut, AutoShardedBot."""
import os
import unittest

from aiohttp.test_utils import TestClient, TestServer

import dashboard as d
import statut

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Shard:
    def __init__(self, latency, closed=False):
        self.latency = latency
        self._closed = closed

    def is_closed(self):
        return self._closed


class _BotSharde:
    guilds = [object(), object(), object()]
    shards = {1: _Shard(0.042), 0: _Shard(0.031)}

    def is_ready(self):
        return True


class TestEtatBot(unittest.TestCase):
    def test_shards_tries_et_latences(self):
        etat = statut.etat_bot(_BotSharde(), env={"GIT_COMMIT": "abcdef123"})
        self.assertEqual(etat["etat"], "en ligne")
        self.assertEqual(etat["serveurs"], 3)
        self.assertEqual([s["id"] for s in etat["shards"]], [0, 1])
        self.assertEqual(etat["shards"][0]["latence_ms"], 31)
        self.assertEqual(etat["commit"], "abcdef1")

    def test_shard_deconnecte_partiel(self):
        bot = _BotSharde()
        bot.shards = {0: _Shard(0.03), 1: _Shard(float("inf"), closed=True)}
        etat = statut.etat_bot(bot, env={})
        self.assertEqual(etat["etat"], "partiellement en ligne")
        self.assertIsNone(etat["shards"][1]["latence_ms"])
        self.assertIsNone(etat["commit"])

    def test_bot_absent_demarrage(self):
        etat = statut.etat_bot(None, env={})
        self.assertEqual(etat["etat"], "démarrage")
        self.assertEqual(etat["serveurs"], 0)

    def test_durees(self):
        self.assertEqual(statut.formater_duree(45), "45 s")
        self.assertEqual(statut.formater_duree(720), "12 min")
        self.assertEqual(statut.formater_duree(3 * 3600 + 300), "3 h 05")
        self.assertEqual(statut.formater_duree(2 * 86400 + 4 * 3600), "2 j 4 h")

    def test_infos_debug_sans_donnee_perso(self):
        class _Guilde:
            member_count = 100
            channels = [object(), object()]

        bot = _BotSharde()
        bot.guilds = [_Guilde(), _Guilde()]
        bot.users = [object()]
        infos = statut.infos_debug(
            bot, dashboard_etat="actif", mode="rp",
            env={"PUBLIC_BASE_URL": "https://boukibot.example.com/x",
                 "DASHBOARD_BASE_URL": "https://admin-boukibot.example.com",
                 "GIT_COMMIT": "abcdef123"})
        self.assertEqual(infos["membres"], 200)
        self.assertEqual(infos["salons"], 4)
        self.assertEqual(infos["site"], "boukibot.example.com")
        self.assertEqual(infos["admin"], "admin-boukibot.example.com")
        self.assertEqual(infos["dashboard"], "actif")
        self.assertTrue(infos["python"])
        self.assertIsNotNone(infos["memoire_mo"])

    def test_autosharded_dans_main(self):
        with open(os.path.join(RACINE, "main.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn("AutoShardedBot(command_prefix=None", source)


class TestPageStatut(unittest.IsolatedAsyncioTestCase):
    ENV = {
        "DISCORD_CLIENT_ID": "0000000000000000000",
        "DISCORD_CLIENT_SECRET": "secret-de-test",
        "DASHBOARD_BASE_URL": "https://admin-boukibot.example.com",
        "PUBLIC_BASE_URL": "https://boukibot.example.com",
        "SESSION_SECRET": "x" * 40,
    }

    async def _client(self):
        app = d.creer_app(bot=_BotSharde(), db_handler=None, env=self.ENV)
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def test_statut_public(self):
        client = await self._client()
        reponse = await client.get(
            "/statut", headers={"Host": "boukibot.example.com"})
        self.assertEqual(reponse.status, 200)
        texte = await reponse.text()
        self.assertIn("est en ligne", texte)
        self.assertIn("Shard 0", texte)
        self.assertIn("31 ms", texte)
        self.assertIn("Dernière vérification", texte)
        self.assertIn('href="/statut"', texte)

    async def test_statut_admin_redirige_public(self):
        client = await self._client()
        reponse = await client.get(
            "/statut", headers={"Host": "admin-boukibot.example.com"},
            allow_redirects=False)
        self.assertEqual(reponse.status, 302)
        self.assertEqual(reponse.headers["Location"],
                         "https://boukibot.example.com/statut")


if __name__ == "__main__":
    unittest.main()
