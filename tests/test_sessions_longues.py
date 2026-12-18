"""Sessions dashboard longue durée : 30 jours glissants.

Couvre le renouvellement à chaque visite (cookie persistant + échéance
serveur), la persistance dans le volume de données, la fusion à la
sauvegarde (ancien/nouveau conteneur pendant un redéploiement : plus
d'« expiration » en moins de 10 minutes) et la révocation définitive
à la déconnexion.
"""
import json
import os
import pathlib
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d

ENV = {
    "DISCORD_CLIENT_ID": "123456789012345678",
    "DISCORD_CLIENT_SECRET": "secret-oauth-de-test",
    "DASHBOARD_BASE_URL": "https://admin-boukibot.example.com",
    "SESSION_SECRET": "secret-de-session-de-test-32-caracteres",
}
GUILD = "123456789012345678"
USER = "987654321098765432"
TRENTE_JOURS = 30 * 24 * 3600


def _session(expires=None):
    return {
        "user": {"id": USER},
        "guilds": [{"id": GUILD, "name": "Serveur", "icon": None,
                    "permissions": str(0x8), "owner": False}],
        "csrf": "jeton-csrf",
        "expires": expires if expires is not None
        else time.time() + TRENTE_JOURS,
    }


class _Bot:
    guilds = []

    def get_guild(self, guild_id):
        return None


def _entetes(sid="sid", csrf=False):
    entetes = {
        "Host": "admin-boukibot.example.com",
        "Cookie": "boukibot_session=" + d.signer_session(
            sid, ENV["SESSION_SECRET"]),
    }
    if csrf:
        entetes["X-CSRF-Token"] = "jeton-csrf"
    return entetes


class TestDureeEtCookie(unittest.TestCase):
    def test_trente_jours(self):
        self.assertEqual(d._DUREE_SESSION, TRENTE_JOURS)

    def test_cookie_persistant_30_jours(self):
        from aiohttp import web
        reponse = web.Response()
        d._poser_cookie_session(reponse, "sid", ENV)
        cookie = reponse.cookies["boukibot_session"].output()
        self.assertIn(f"Max-Age={TRENTE_JOURS}", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertIn("Secure", cookie)
        self.assertIn("Path=/", cookie)


class TestRenouvellementGlissant(unittest.IsolatedAsyncioTestCase):
    async def _client(self, tmp, expires):
        from aiohttp.test_utils import TestClient, TestServer
        chemin = os.path.join(tmp, "sessions.json")
        app = d.creer_app(_Bot(), None, env=ENV, sessions_path=chemin)
        app["sessions"][d._empreinte_session("sid")] = _session(expires)
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return app, client, chemin

    async def test_visite_prolonge_30_jours(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Session presque expirée (10 min) : une visite la relance.
            app, client, chemin = await self._client(
                tmp, time.time() + 600)
            avant = time.time()
            reponse = await client.get("/api/me", headers=_entetes())
            self.assertEqual(reponse.status, 200)
            cookie = reponse.headers.get("Set-Cookie", "")
            self.assertIn("boukibot_session=", cookie)
            self.assertIn(f"Max-Age={TRENTE_JOURS}", cookie)
            sess = app["sessions"][d._empreinte_session("sid")]
            self.assertGreaterEqual(sess["expires"],
                                    avant + TRENTE_JOURS - 5)
            self.assertLessEqual(sess["expires"],
                                 time.time() + TRENTE_JOURS + 5)
            # Persistée : un redéploiement la relit avec la nouvelle
            # échéance, pas de reconnexion.
            app2 = d.creer_app(_Bot(), None, env=ENV,
                               sessions_path=chemin)
            relue = app2["sessions"][d._empreinte_session("sid")]
            self.assertGreater(relue["expires"],
                               avant + TRENTE_JOURS - 60)

    async def test_renouvellement_court_pas_decriture(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Échéance déjà à ~30 jours : cookie reposé, mais pas
            # d'écriture disque à chaque appel API.
            app, client, chemin = await self._client(
                tmp, time.time() + TRENTE_JOURS - 60)
            reponse = await client.get("/api/me", headers=_entetes())
            self.assertEqual(reponse.status, 200)
            self.assertIn(f"Max-Age={TRENTE_JOURS}",
                          reponse.headers.get("Set-Cookie", ""))
            self.assertFalse(os.path.exists(chemin))

    async def test_session_expiree_non_renouvelee(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, client, _ = await self._client(tmp, time.time() - 10)
            reponse = await client.get("/api/me", headers=_entetes())
            self.assertEqual(reponse.status, 401)
            self.assertNotIn("boukibot_session=",
                             reponse.headers.get("Set-Cookie", ""))

    async def test_deconnexion_revoque_definitivement(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, client, chemin = await self._client(
                tmp, time.time() + TRENTE_JOURS)
            d._sauver_sessions(app)
            reponse = await client.post("/logout",
                                        headers=_entetes(csrf=True))
            self.assertEqual(reponse.status, 200)
            # Cookie supprimé, pas renouvelé.
            self.assertIn("Max-Age=0",
                          reponse.headers.get("Set-Cookie", ""))
            # Ni en mémoire, ni sur disque, ni après redéploiement :
            # la fusion à la sauvegarde ne ressuscite pas la session.
            self.assertNotIn(d._empreinte_session("sid"),
                             app["sessions"])
            app2 = d.creer_app(_Bot(), None, env=ENV,
                               sessions_path=chemin)
            self.assertNotIn(d._empreinte_session("sid"),
                             app2["sessions"])
            reponse = await client.get("/api/me", headers=_entetes())
            self.assertEqual(reponse.status, 401)


class TestFusionRedéploiement(unittest.TestCase):
    def test_ancien_conteneur_necrase_pas_les_sessions(self):
        # Scénario des « expirations » en < 10 min : pendant un
        # redéploiement, l'ancien processus (chargé avant la connexion)
        # sauvegarde son état et écrasait la session fraîche du nouveau.
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "sessions.json")
            ancien = d.creer_app(_Bot(), None, env=ENV,
                                 sessions_path=chemin)
            nouveau = d.creer_app(_Bot(), None, env=ENV,
                                  sessions_path=chemin)
            nouveau["sessions"][d._empreinte_session("fraiche")] = \
                _session()
            d._sauver_sessions(nouveau)
            # L'ancien processus sauvegarde à son tour (purge, autre
            # session…) sans connaître « fraiche ».
            ancien["sessions"][d._empreinte_session("autre")] = _session()
            d._sauver_sessions(ancien)
            relue = d.creer_app(_Bot(), None, env=ENV,
                                sessions_path=chemin)
            self.assertIn(d._empreinte_session("fraiche"),
                          relue["sessions"])
            self.assertIn(d._empreinte_session("autre"),
                          relue["sessions"])


class TestCheminVolume(unittest.TestCase):
    def test_boukibot_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(ENV, BOUKIBOT_DATA_DIR=tmp)
            app = d.creer_app(_Bot(), None, env=env)
            self.assertEqual(
                app["sessions_path"],
                os.path.join(tmp, "dashboard_sessions.json"))

    def test_reprise_ancien_emplacement(self):
        # Changement de point de montage : les sessions de l'ancien
        # database/ sont reprises, personne n'est déconnecté.
        with tempfile.TemporaryDirectory() as tmp:
            legacy = os.path.join(tmp, "ancien", "sessions.json")
            os.makedirs(os.path.dirname(legacy))
            pathlib.Path(legacy).write_text(json.dumps(
                {d._empreinte_session("sid"): _session()}),
                encoding="utf-8")
            env = dict(ENV, BOUKIBOT_DATA_DIR=os.path.join(tmp, "neuf"))
            with mock.patch.object(d, "_CHEMIN_SESSIONS_DEFAUT", legacy):
                app = d.creer_app(_Bot(), None, env=env)
            self.assertIn(d._empreinte_session("sid"), app["sessions"])
            self.assertTrue(app["sessions_path"].startswith(
                os.path.join(tmp, "neuf")))

    def test_explicite_prioritaire(self):
        env = dict(ENV, BOUKIBOT_DATA_DIR="/tmp/volume",
                   DASHBOARD_SESSIONS_PATH="/tmp/explicite.json")
        self.assertEqual(d._chemin_sessions(env, "/tmp/arg.json"),
                         "/tmp/arg.json")
        self.assertEqual(d._chemin_sessions(env), "/tmp/explicite.json")


if __name__ == "__main__":
    unittest.main()
