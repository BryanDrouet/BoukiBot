"""Boutons « Panel de gestion » / déconnexion sur le site public."""
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d

ENV = {
    "DISCORD_CLIENT_ID": "123456789012345678",
    "DISCORD_CLIENT_SECRET": "secret-oauth-de-test",
    "DASHBOARD_BASE_URL": "https://admin-boukibot.example.com",
    "PUBLIC_BASE_URL": "https://boukibot.example.com",
    "SESSION_SECRET": "secret-de-session-de-test-32-caracteres",
}
ADMIN = {"Host": "admin-boukibot.example.com"}
PUBLIC = {"Host": "boukibot.example.com"}
ORIGINE = {"Origin": "https://boukibot.example.com"}


class TestConnexionPanel(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        self.dossier = tempfile.TemporaryDirectory()
        chemin = os.path.join(self.dossier.name, "sessions.json")
        session = {
            "user": {"id": "987654321098765432"}, "guilds": [],
            "csrf": "jeton", "expires": time.time() + 3600,
            "auth_time": time.time(),
        }
        with open(chemin, "w", encoding="utf-8") as f:
            json.dump({d._empreinte_session("sid-test"): session}, f)
        app = d.creer_app(bot=None, db_handler=None, env=ENV,
                          sessions_path=chemin)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.cookie = {"Cookie": "boukibot_session=" + d.signer_session(
            "sid-test", ENV["SESSION_SECRET"])}

    async def asyncTearDown(self):
        await self.client.close()
        self.dossier.cleanup()

    async def test_boutons_public_marks(self):
        reponse = await self.client.get("/", headers=PUBLIC)
        texte = await reponse.text()
        # En-tête + héros + section panel.
        self.assertEqual(texte.count("data-panel"), 3)
        self.assertIn(
            '<meta name="panel" content="Panel de gestion">', texte)
        self.assertIn(">Connexion<", texte)
        self.assertIn("data-deconnexion hidden", texte)
        self.assertIn('aria-label="Se déconnecter"', texte)
        # CSP publique : l'origine admin est autorisée en connect-src.
        self.assertIn(
            "connect-src 'self' https://admin-boukibot.example.com",
            reponse.headers["Content-Security-Policy"])

    async def test_session_sans_cookie(self):
        reponse = await self.client.get(
            "/api/session", headers={**ADMIN, **ORIGINE})
        self.assertEqual(reponse.status, 200)
        self.assertEqual(await reponse.json(), {"connecte": False})
        self.assertEqual(
            reponse.headers["Access-Control-Allow-Origin"],
            "https://boukibot.example.com")
        self.assertEqual(
            reponse.headers["Access-Control-Allow-Credentials"], "true")

    async def test_session_connecte_aucune_donnee(self):
        reponse = await self.client.get(
            "/api/session", headers={**ADMIN, **ORIGINE, **self.cookie})
        self.assertEqual(await reponse.json(), {"connecte": True})

    async def test_session_origine_tierce_pas_de_cors(self):
        reponse = await self.client.get(
            "/api/session",
            headers={**ADMIN, "Origin": "https://exemple.invalid"})
        self.assertNotIn("Access-Control-Allow-Origin", reponse.headers)

    async def test_session_bloquee_sur_hote_public(self):
        reponse = await self.client.get("/api/session", headers=PUBLIC)
        self.assertEqual(reponse.status, 404)

    async def test_deconnexion_depuis_public(self):
        reponse = await self.client.post(
            "/api/session/deconnexion",
            headers={**ADMIN, **ORIGINE, **self.cookie,
                     "X-BoukiBot-Public": "1"})
        self.assertEqual(reponse.status, 200)
        self.assertEqual(
            reponse.headers["Access-Control-Allow-Origin"],
            "https://boukibot.example.com")
        # Session révoquée : l'état repasse à déconnecté.
        reponse = await self.client.get(
            "/api/session", headers={**ADMIN, **ORIGINE, **self.cookie})
        self.assertEqual(await reponse.json(), {"connecte": False})

    async def test_deconnexion_refusee_sans_garde(self):
        for entetes in (
                {**ADMIN, **self.cookie, "X-BoukiBot-Public": "1"},
                {**ADMIN, **ORIGINE, **self.cookie},
                {**ADMIN, "Origin": "https://exemple.invalid",
                 **self.cookie, "X-BoukiBot-Public": "1"}):
            reponse = await self.client.post(
                "/api/session/deconnexion", headers=entetes)
            self.assertEqual(reponse.status, 403, entetes)
        # La session est toujours valide après les refus.
        reponse = await self.client.get(
            "/api/session", headers={**ADMIN, **ORIGINE, **self.cookie})
        self.assertEqual(await reponse.json(), {"connecte": True})

    async def test_preflight_deconnexion(self):
        reponse = await self.client.options(
            "/api/session/deconnexion", headers={**ADMIN, **ORIGINE})
        self.assertEqual(reponse.status, 204)
        self.assertEqual(
            reponse.headers["Access-Control-Allow-Headers"],
            "X-BoukiBot-Public")

    def test_js_public_bascule_et_repli(self):
        js = d._JS_PUBLIC
        self.assertIn("/api/session", js)
        self.assertIn("/api/session/deconnexion", js)
        self.assertIn('credentials: "include"', js)
        self.assertIn("deconnecte", js)
        self.assertIn("data-deconnexion", js)

    def test_i18n_panel_gestion_13_langues(self):
        dossier = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "locales")
        for nom in sorted(os.listdir(dossier)):
            if nom.endswith(".json"):
                with open(os.path.join(dossier, nom),
                          encoding="utf-8") as f:
                    catalogue = json.load(f)
                self.assertTrue(
                    catalogue.get("web.commun.panel_gestion"), nom)


if __name__ == "__main__":
    unittest.main()
