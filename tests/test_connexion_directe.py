"""Connexion directe Discord : pas de page intermédiaire.

Le bouton « Connexion » du site public mène directement à
l'autorisation Discord (/login), l'admin sans session aussi ; déjà
connecté, /login mène au panel. Annulation sur Discord : retour
propre avec message en grand public, sans boucle.
"""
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


class TestConnexionDirecte(unittest.IsolatedAsyncioTestCase):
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

    async def get(self, chemin, entetes):
        return await self.client.get(
            chemin, headers=entetes, allow_redirects=False)

    async def test_bouton_public_direct_discord(self):
        reponse = await self.get("/", PUBLIC)
        texte = await reponse.text()
        # En-tête + héros : les deux boutons visent /login directement.
        self.assertEqual(
            texte.count("https://admin-boukibot.example.com/login"), 2)
        self.assertNotIn('href="https://admin-boukibot.example.com/"',
                         texte)

    async def test_admin_sans_session_direction_discord(self):
        for chemin in ("/", "/compte", "/serveurs/123456789012345678"):
            reponse = await self.get(chemin, ADMIN)
            self.assertEqual(reponse.status, 302, chemin)
            self.assertEqual(reponse.headers["Location"], "/login",
                             chemin)

    async def test_login_sans_session_autorisation_discord(self):
        reponse = await self.get("/login?lang=en", ADMIN)
        self.assertEqual(reponse.status, 302)
        self.assertIn("discord.com/oauth2/authorize",
                      reponse.headers["Location"])
        # La langue choisie survit au passage par Discord.
        self.assertIn("boukibot_langue=en",
                      reponse.headers.get("Set-Cookie", ""))

    async def test_login_deja_connecte_direction_panel(self):
        reponse = await self.get("/login", {**ADMIN, **self.cookie})
        self.assertEqual(reponse.status, 302)
        self.assertEqual(reponse.headers["Location"], "/")
        # Et le panel s'affiche bien avec la session.
        reponse = await self.get("/", {**ADMIN, **self.cookie})
        self.assertEqual(reponse.status, 200)

    async def test_annulation_discord_retour_propre(self):
        reponse = await self.get(
            "/auth/callback?error=access_denied&state=abc", ADMIN)
        self.assertEqual(reponse.status, 302)
        self.assertEqual(reponse.headers["Location"],
                         "/?erreur=annulation")
        # Le retour affiche le panel (message + réessayer), pas de
        # boucle vers Discord.
        reponse = await self.get("/?erreur=annulation", ADMIN)
        self.assertEqual(reponse.status, 200)
        self.assertIn("vue-login", await reponse.text())
        reponse = await self.get("/static/app.js", ADMIN)
        js = await reponse.text()
        self.assertIn("Connexion annulée, tu peux réessayer", js)

    async def test_echec_discord_message_grand_public(self):
        reponse = await self.get("/auth/callback?state=abc", ADMIN)
        self.assertEqual(reponse.status, 302)
        self.assertEqual(reponse.headers["Location"],
                         "/?erreur=connexion")
        reponse = await self.get("/static/app.js", ADMIN)
        js = await reponse.text()
        self.assertIn("La connexion Discord a échoué, réessaie.", js)
