"""Non-régression : bugs dashboard trouvés en test navigateur.

Sessions persistantes, ouverture serveur robuste, export réactivé,
toasts temporaires, confirmation de suppression visible, cohérences.
"""
import json
import pathlib
import os
import sys
import tempfile
import time
import types
import unittest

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


def _session(expires=None):
    return {
        "user": {"id": USER},
        "guilds": [{"id": GUILD, "name": "Serveur", "icon": None,
                    "permissions": str(0x8), "owner": False}],
        "csrf": "jeton-csrf",
        "expires": expires if expires is not None else time.time() + 3600,
    }


class _Bot:
    guilds = []

    def get_guild(self, guild_id):
        if str(guild_id) == GUILD:
            return types.SimpleNamespace(
                id=int(GUILD), name="Serveur", member_count=3,
                members=[], get_member=lambda uid: None)
        return None


class _Db:
    def __init__(self, content=None, erreur=None):
        self.content = content
        self.erreur = erreur
        self._verrou = None

    def verrou_base(self):
        import asyncio
        if self._verrou is None:
            self._verrou = asyncio.Lock()
        return self._verrou

    def _load_json(self):
        if self.erreur:
            raise self.erreur
        return self.content

    def overwrite_json(self, content):
        self.content = content


class TestSessionsPersistantes(unittest.TestCase):
    def test_survit_au_redeploy_et_revoquee(self):
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "sessions.json")
            app = d.creer_app(_Bot(), None, env=ENV, sessions_path=chemin)
            app["sessions"][d._empreinte_session("sid-test")] = _session()
            d._sauver_sessions(app)
            # Identifiant jamais en clair sur disque, fichier en 600.
            brut = pathlib.Path(chemin).read_text(encoding="utf-8")
            self.assertNotIn("sid-test", brut)
            self.assertEqual(os.stat(chemin).st_mode & 0o777, 0o600)
            # « Redéploiement » : nouvelle app, session relue.
            app2 = d.creer_app(_Bot(), None, env=ENV, sessions_path=chemin)
            self.assertIn(d._empreinte_session("sid-test"),
                          app2["sessions"])
            # Expirée : purgée au chargement.
            app2["sessions"][d._empreinte_session("vieille")] = _session(
                expires=time.time() - 10)
            d._sauver_sessions(app2)
            app3 = d.creer_app(_Bot(), None, env=ENV, sessions_path=chemin)
            self.assertNotIn(d._empreinte_session("vieille"),
                             app3["sessions"])


class TestOuvertureServeur(unittest.IsolatedAsyncioTestCase):
    async def _client(self, db):
        from aiohttp.test_utils import TestClient, TestServer
        tmp = tempfile.mkdtemp()
        app = d.creer_app(_Bot(), db, env=ENV,
                          sessions_path=os.path.join(tmp, "s.json"))
        app["sessions"][d._empreinte_session("sid")] = _session()
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        cookie = "boukibot_session=" + d.signer_session(
            "sid", ENV["SESSION_SECRET"])
        return client, {"Host": "admin-boukibot.example.com",
                        "Cookie": cookie}

    async def test_detail_serveur_ok(self):
        db = _Db({"userdata": [{"user_id": "u_x", "cash": "10.9",
                                "bank": 5}],
                  "variables": [], "items": [], "income_roles": [],
                  "symbols": []})
        client, entetes = await self._client(db)
        reponse = await client.get(f"/api/guilds/{GUILD}",
                                   headers=entetes)
        self.assertEqual(reponse.status, 200)
        donnees = await reponse.json()
        self.assertEqual(donnees["stats"]["total"], 15)

    async def test_base_illisible_503_propre(self):
        client, entetes = await self._client(
            _Db(erreur=FileNotFoundError("absent")))
        reponse = await client.get(f"/api/guilds/{GUILD}",
                                   headers=entetes)
        self.assertEqual(reponse.status, 503)
        erreur = (await reponse.json())["error"]
        self.assertNotIn("Erreur interne", erreur)
        self.assertFalse(erreur.startswith("Erreur"))

    async def test_sans_session_401(self):
        client, entetes = await self._client(_Db({}))
        reponse = await client.get(
            f"/api/guilds/{GUILD}",
            headers={"Host": "admin-boukibot.example.com"})
        self.assertEqual(reponse.status, 401)

    async def test_ordre_serveurs_coherent(self):
        client, entetes = await self._client(_Db({}))
        for chemin in ("/api/guilds", "/api/me/guilds"):
            reponse = await client.get(chemin, headers=entetes)
            self.assertEqual(reponse.status, 200, chemin)
            noms = [g["name"] for g in (await reponse.json())["guilds"]]
            self.assertEqual(noms, sorted(noms, key=str.lower))


class TestConfigStockeeInvalide(unittest.TestCase):
    def test_get_config_entree_non_objet(self):
        import guild_config
        from unittest import mock
        with mock.patch.object(guild_config, "_load_all",
                               return_value={GUILD: "pas-un-objet"}):
            cfg = guild_config.get_config(GUILD)
        self.assertIn(cfg["mode"], ("rp", "normal"))


class TestInterface(unittest.TestCase):
    def test_corrections_js_html(self):
        page = d._page_html("BoukiBot", "")
        js = d._JS
        # Confirmation suppression visible dans la page, plus de prompt().
        self.assertIn('id="confirmation-suppression"', page)
        self.assertIn('id="confirmation-saisie"', page)
        self.assertNotIn("prompt(", js)
        # Toasts temporaires et fermables.
        self.assertIn("minuteurToast", js)
        self.assertIn("8000", js)
        self.assertIn("5000", js)
        # Pas de « Erreur : Erreur ».
        self.assertIn(r"/^(Erreur|Succès|Error|Success)\s*:\s*/i", js)
        # Export : bouton capturé avant await, réactivé en finally.
        self.assertIn("const bouton = evenement.currentTarget;", js)
        self.assertIn("finally { occuper(bouton, false); }", js)
        # Libellé export unique.
        self.assertIn("Exporter mes données (JSON)", page)
        self.assertIn("Exporter mes données (JSON) : téléchargement",
                      js)
        # 401 : retour propre à la connexion.
        self.assertIn("function sessionExpiree()", js)
        self.assertIn("if (reponse.status === 401) sessionExpiree();",
                      js)


if __name__ == "__main__":
    unittest.main()


class TestConfigTypesInattendus(unittest.TestCase):
    def test_pluriel_et_nom_non_texte_ne_plantent_pas(self):
        # Cause du 500 « Erreur interne » à l'ouverture d'un serveur :
        # config stockée avec des types inattendus, pluriel_monnaie
        # plantait dans _avec_base, hors du try.
        import guild_config
        from unittest import mock
        stocke = {GUILD: {"nom_monnaie": ["x"],
                          "nom_monnaie_pluriel": 123,
                          "monnaie": 42, "mode": "rp"}}
        with mock.patch.object(guild_config, "_load_all",
                               return_value=stocke):
            cfg = guild_config.get_config(GUILD)
        self.assertIsInstance(cfg["nom_monnaie"], str)
        self.assertIsInstance(cfg["nom_monnaie_pluriel"], str)
        self.assertTrue(guild_config.pluriel_monnaie(cfg))
        self.assertTrue(guild_config.pluriel_monnaie(
            {"nom_monnaie": None, "nom_monnaie_pluriel": 7}))


class TestEspacementsCss(unittest.TestCase):
    def test_gaps_et_regles_valides(self):
        css = d._CSS + d._CSS_PUBLIC + d._CSS_LEGAL
        # Variables interdites en media query : valeur en dur.
        self.assertNotIn("@media (max-width:var(", css)
        self.assertIn("@media (min-width:861px)", css)
        # Pas de règle orpheline, titres/paragraphes sans marges.
        self.assertIn("h1, h2, h3, h4, p, ul, ol, figure { margin:0; }",
                      css)
        self.assertIn(".centre.carte {", css)
        # Sections admin en piles avec gaps, enfants jamais collés.
        self.assertIn("#vue-serveurs, #vue-dashboard, .panneau {", css)
        self.assertIn("gap:var(--espace-5)", css)
        self.assertNotIn("gap:0", css)
