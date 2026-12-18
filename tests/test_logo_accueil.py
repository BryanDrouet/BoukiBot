"""Logo : toujours l'accueil publique, jamais le login.

Sur l'admin sans session, « / » redirige vers /login (Discord) :
le logo ne doit donc pas pointer vers la racine de l'hôte courant.
Connecté, le clic est intercepté vers la sélection des serveurs.
"""
import os
import re
import sys
import tempfile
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
ACCUEIL = "https://boukibot.example.com/"


def href_logo(texte):
    m = re.search(r'<a class="marque"[^>]*href="([^"]*)"', texte)
    assert m, "logo introuvable"
    return m.group(1)


class TestLogoAccueil(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        self.dossier = tempfile.TemporaryDirectory()
        app = d.creer_app(
            bot=None, db_handler=None, env=ENV,
            sessions_path=os.path.join(self.dossier.name, "sessions.json"))
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.dossier.cleanup()

    async def get(self, chemin, entetes):
        return await self.client.get(
            chemin, headers=entetes, allow_redirects=False)

    async def test_logo_public_statut_legal(self):
        for chemin in ("/", "/statut", "/confidentialite",
                       "/mentions-legales", "/conditions"):
            reponse = await self.get(chemin, PUBLIC)
            self.assertEqual(reponse.status, 200, chemin)
            self.assertEqual(href_logo(await reponse.text()), ACCUEIL,
                             chemin)

    async def test_logo_legal_depuis_admin(self):
        # Légal accessible sur les deux hôtes : depuis l'admin, le
        # logo ne doit pas retomber sur « / » admin (login).
        reponse = await self.get("/confidentialite", ADMIN)
        self.assertEqual(reponse.status, 200)
        self.assertEqual(href_logo(await reponse.text()), ACCUEIL)

    async def test_logo_admin_non_connecte_pas_de_boucle_login(self):
        # Retour d'annulation : panel affiché sans session, logo
        # vers l'accueil publique, aucune boucle vers Discord.
        reponse = await self.get("/?erreur=annulation", ADMIN)
        self.assertEqual(reponse.status, 200)
        href = href_logo(await reponse.text())
        self.assertTrue(href.startswith(ACCUEIL), href)
        self.assertNotIn("/login", href)

    async def test_erreur_admin_retour_accueil_public(self):
        reponse = await self.get("/page-introuvable", ADMIN)
        self.assertEqual(reponse.status, 404)
        texte = await reponse.text()
        self.assertIn(f'class="bouton-accueil" href="{ACCUEIL}"', texte)

    def test_logo_dashboard_connecte_intercepte_selection(self):
        # href = accueil publique ; connecté, le JS intercepte le
        # clic vers la sélection des serveurs (ouvrirSelection).
        page = d._page_html("BoukiBot", None, "fr")
        self.assertTrue(href_logo(page).startswith(ACCUEIL))
        self.assertIn('$("marque-accueil").addEventListener("click"',
                      d._JS)
        self.assertIn("ouvrirSelection();", d._JS)


if __name__ == "__main__":
    unittest.main()
