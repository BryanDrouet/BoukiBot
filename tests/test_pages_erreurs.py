"""Pages d'erreur personnalisées : carte centrée épurée, middleware,
route /erreur/{status}.html et fichier Coolify autonome."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

ENV = {
    "DISCORD_CLIENT_ID": "123456789012345678",
    "DISCORD_CLIENT_SECRET": "secret-oauth-de-test",
    "DASHBOARD_BASE_URL": "https://admin-boukibot.example.com",
    "PUBLIC_BASE_URL": "https://boukibot.example.com",
    "SESSION_SECRET": "secret-de-session-de-test-32-caracteres",
}
RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestPageErreur(unittest.TestCase):
    def test_carte_code_boutons_sans_chrome(self):
        page = d._page_erreur_html(503)
        self.assertIn('class="carte-erreur"', page)
        self.assertIn('<p class="code-erreur">503</p>', page)
        self.assertIn("Temporairement indisponible", page)
        self.assertIn('id="bouton-retour"', page)
        self.assertIn("window.history.back()", page)
        self.assertIn("Retour à l&#x27;accueil", page)
        # Ni navbar, ni footer, ni bouton info, ni burger.
        for absent in ("<nav", "<footer", "bouton-info", "menu-burger",
                       "liens-legaux", "<link", "src="):
            self.assertNotIn(absent, page)
        # Mobile-first, cibles 44px, pas de max-width.
        self.assertIn("--cible:44px", page)
        self.assertIn("min-height:var(--cible)", page)
        self.assertIn("@media (min-width:561px)", page)
        self.assertNotIn("@media (max-width", page)
        # Tokens du site.
        for token in ("#0a100b", "#111a12", "#35c759", "#ff6b5e",
                      "#2a3d2c", "--rayon-l:16px"):
            self.assertIn(token, page)

    def test_textes_selon_statut(self):
        self.assertIn("Page introuvable.", d._page_erreur_html(404))
        self.assertIn("Erreur interne.", d._page_erreur_html(500))
        for statut in (502, 503, 504):
            self.assertIn("Temporairement indisponible",
                          d._page_erreur_html(statut))
        self.assertIn("Une erreur est survenue.",
                      d._page_erreur_html(418))

    def test_arabe_rtl(self):
        page = d._page_erreur_html(404, langue="ar")
        self.assertIn('lang="ar" dir="rtl"', page)

    def test_fichier_coolify_autonome(self):
        chemin = os.path.join(RACINE, "erreurs", "coolify-503.html")
        with open(chemin, encoding="utf-8") as f:
            page = f.read()
        self.assertLess(len(page.encode("utf-8")), 1024 * 1024)
        self.assertIn('<p class="code-erreur">503</p>', page)
        self.assertIn("https://boukibot.example.com/", page)
        # Aucune ressource externe : ni CSS/JS/image chargés.
        for absent in ("<link", "src=", "@import", "url(http"):
            self.assertNotIn(absent, page)


class TestMiddlewareEtRoute(unittest.IsolatedAsyncioTestCase):
    async def _client(self):
        tmp = tempfile.mkdtemp()
        app = d.creer_app(
            None, None, env=dict(ENV),
            sessions_path=os.path.join(tmp, "sessions.json"))

        async def boom(request):
            raise RuntimeError("boom de test")

        app.router.add_get("/boom", boom)
        app.router.add_get("/api/boom", boom)
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def test_404_html_style(self):
        client = await self._client()
        reponse = await client.get(
            "/introuvable", headers={"Host": "boukibot.example.com"})
        self.assertEqual(reponse.status, 404)
        texte = await reponse.text()
        self.assertIn('class="carte-erreur"', texte)
        self.assertIn("Page introuvable.", texte)
        self.assertIn("unsafe-inline",
                      reponse.headers["Content-Security-Policy"])

    async def test_500_html_style(self):
        client = await self._client()
        reponse = await client.get(
            "/boom", headers={"Host": "boukibot.example.com"})
        self.assertEqual(reponse.status, 500)
        texte = await reponse.text()
        self.assertIn('<p class="code-erreur">500</p>', texte)
        self.assertIn("Erreur interne.", texte)

    async def test_api_toujours_json(self):
        client = await self._client()
        for chemin, statut in (("/api/introuvable", 404),
                               ("/api/boom", 500)):
            reponse = await client.get(
                chemin, headers={"Host": "admin-boukibot.example.com"})
            self.assertEqual(reponse.status, statut, chemin)
            self.assertIn("application/json",
                          reponse.headers["Content-Type"])
            self.assertIn("error", await reponse.json())

    async def test_route_erreur_deux_hotes(self):
        client = await self._client()
        for hote in ("boukibot.example.com", "admin-boukibot.example.com"):
            reponse = await client.get(
                "/erreur/503.html", headers={"Host": hote})
            self.assertEqual(reponse.status, 503, hote)
            texte = await reponse.text()
            self.assertIn('<p class="code-erreur">503</p>', texte)
            self.assertIn("Temporairement indisponible", texte)
        reponse = await client.get(
            "/erreur/504", headers={"Host": "boukibot.example.com"})
        self.assertEqual(reponse.status, 504)

    async def test_statut_invalide_rejete(self):
        client = await self._client()
        for chemin in ("/erreur/999.html", "/erreur/abc",
                       "/erreur/200.html"):
            reponse = await client.get(
                chemin, headers={"Host": "boukibot.example.com"})
            self.assertEqual(reponse.status, 404, chemin)
            texte = await reponse.text()
            self.assertIn('<p class="code-erreur">404</p>', texte)


if __name__ == "__main__":
    unittest.main()
