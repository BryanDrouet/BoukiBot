"""Tests du dashboard web BoukiBot (mock, aucun réseau, aucun secret).

Couvre les fonctions pures : signature de session, autorisation
peut_gerer, activation selon l'environnement, CSRF et validation de la
configuration (dont le mode invalide).
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


class TestSignatureSession(unittest.TestCase):
    SECRET = "secret-de-test-suffisamment-long-pour-les-tests"

    def test_signature_valide(self):
        valeur = d.signer_session("session-abc", self.SECRET)
        self.assertEqual(d.verifier_session(valeur, self.SECRET),
                         "session-abc")

    def test_signature_alteree(self):
        valeur = d.signer_session("session-abc", self.SECRET)
        alteree = valeur[:-1] + ("0" if valeur[-1] != "0" else "1")
        self.assertIsNone(d.verifier_session(alteree, self.SECRET))

    def test_session_alteree(self):
        valeur = d.signer_session("session-abc", self.SECRET)
        signature = valeur.rpartition(".")[2]
        self.assertIsNone(
            d.verifier_session(f"session-xyz.{signature}", self.SECRET))

    def test_mauvais_secret(self):
        valeur = d.signer_session("session-abc", self.SECRET)
        self.assertIsNone(d.verifier_session(valeur, "autre-secret"))

    def test_valeurs_invalides(self):
        for valeur in (None, "", "sans-point", ".signature", "id."):
            self.assertIsNone(d.verifier_session(valeur, self.SECRET))
        self.assertIsNone(d.verifier_session("id.signature", ""))


class TestPeutGerer(unittest.TestCase):
    def test_administrateur(self):
        self.assertTrue(d.peut_gerer(0x8, [], "Gérant"))
        self.assertTrue(d.peut_gerer(str(0x8 | 0x400), [], "Gérant"))

    def test_gerer_le_serveur(self):
        self.assertTrue(d.peut_gerer(0x20, [], "Gérant"))

    def test_role_gerant(self):
        self.assertTrue(d.peut_gerer(0, ["Membre", "Gérant"], "Gérant"))

    def test_refus(self):
        self.assertFalse(d.peut_gerer(0, ["Membre"], "Gérant"))
        self.assertFalse(d.peut_gerer(0, [], "Gérant"))
        self.assertFalse(d.peut_gerer(0, ["Gérant"], None))
        self.assertFalse(d.peut_gerer(0, ["Gérant"], ""))
        self.assertFalse(d.peut_gerer(None, None, "Gérant"))
        self.assertFalse(d.peut_gerer("pas-un-nombre", ["Membre"], "Gérant"))

    def test_nom_exact(self):
        # Pas de correspondance approximative sur le nom du rôle.
        self.assertFalse(d.peut_gerer(0, ["gérant"], "Gérant"))
        self.assertFalse(d.peut_gerer(0, ["Gérant "], "Gérant"))


class TestDashboardActive(unittest.TestCase):
    COMPLET = {
        "DISCORD_CLIENT_ID": "123456789012345678",
        "DISCORD_CLIENT_SECRET": "secret-oauth-de-test",
        "DASHBOARD_BASE_URL": "https://admin-boukibot.example.com",
        "SESSION_SECRET": "secret-de-session-de-test-32-caracteres",
    }

    def test_sans_variables(self):
        self.assertFalse(d.dashboard_active({}))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(d.dashboard_active())

    def test_variables_manquantes_une_a_une(self):
        for manquante in self.COMPLET:
            env = {k: v for k, v in self.COMPLET.items() if k != manquante}
            self.assertFalse(d.dashboard_active(env), manquante)
            env[manquante] = "   "
            self.assertFalse(d.dashboard_active(env), manquante)

    def test_actif(self):
        self.assertTrue(d.dashboard_active(self.COMPLET))
        env = dict(self.COMPLET,
                   DASHBOARD_BASE_URL="http://localhost:8080/")
        self.assertTrue(d.dashboard_active(env))

    def test_url_invalide(self):
        env = dict(self.COMPLET, DASHBOARD_BASE_URL="admin-boukibot.example.com")
        self.assertFalse(d.dashboard_active(env))


class TestCsrf(unittest.TestCase):
    def test_jeton_valide(self):
        session = {"csrf": "jeton-abc"}
        self.assertTrue(d.verifier_csrf(session, "jeton-abc"))

    def test_jeton_invalide_ou_absent(self):
        session = {"csrf": "jeton-abc"}
        self.assertFalse(d.verifier_csrf(session, "jeton-xyz"))
        self.assertFalse(d.verifier_csrf(session, ""))
        self.assertFalse(d.verifier_csrf(session, None))
        self.assertFalse(d.verifier_csrf(None, "jeton-abc"))
        self.assertFalse(d.verifier_csrf({}, "jeton-abc"))


class TestValidationConfig(unittest.TestCase):
    def test_mode_normal_rp(self):
        # Mode par serveur : normal (commandes en MP possibles) ou
        # RP (commandes sur le serveur uniquement), rien d'autre.
        for mode in ("normal", "rp"):
            updates, erreur = d.valider_config({"mode": mode})
            self.assertIsNone(erreur, mode)
            self.assertEqual(updates, {"mode": mode}, mode)
        for mode in ("generique", "RP", "Normal", "", None, 42, True):
            updates, erreur = d.valider_config({"mode": mode})
            self.assertIsNone(updates, mode)
            # Erreur grand public : aucun nom technique.
            self.assertIn("mode du serveur", erreur, mode)
            self.assertIn("normal", erreur, mode)
            self.assertIn("RP", erreur, mode)

    def test_config_publique_mode(self):
        # Le vrai mode est exposé ; absent/inconnu = repli normal.
        for stocke, attendu in (("normal", "normal"), ("rp", "rp"),
                                ("generique", "normal"), (None, "normal"),
                                (42, "normal")):
            self.assertEqual(
                d._config_publique({"mode": stocke}, None)["mode"],
                attendu, stocke)
        self.assertEqual(d._config_publique({}, None)["mode"], "normal")

    def test_champ_inconnu_rejete(self):
        updates, erreur = d.valider_config({"token": "x"})
        self.assertIsNone(updates)
        # Le nom technique du champ n'est jamais affiché.
        self.assertNotIn("token", erreur)
        self.assertIn("pas reconnus", erreur)

    def test_modules(self):
        updates, erreur = d.valider_config(
            {"modules": {"crime": False, "jeux": True}})
        self.assertIsNone(erreur)
        self.assertEqual(updates["modules"], {"crime": False, "jeux": True})
        for invalide in ({"modules": {"inconnu": True}},
                         {"modules": {"crime": 1}},
                         {"modules": {}},
                         {"modules": "crime"}):
            updates, erreur = d.valider_config(invalide)
            self.assertIsNone(updates, invalide)
            self.assertIsNotNone(erreur, invalide)

    def test_longueurs_et_types(self):
        for invalide in ({"prefix": "!"},
                         {"role_gerant": "x" * 101},
                         {"monnaie": 42},
                         {}):
            updates, erreur = d.valider_config(invalide)
            self.assertIsNone(updates, invalide)
            self.assertIsNotNone(erreur, invalide)

    def test_config_complete_valide(self):
        updates, erreur = d.valider_config({
            "mode": "rp",
            "nom_serveur": "Mon serveur",
            "nom_monnaie": "Pièces",
            "monnaie": "🪙",
            "role_gerant": "Admins",
            "role_mafieux": "Bandits",
            "modules": {"posts": False},
        })
        self.assertIsNone(erreur)
        self.assertEqual(updates["mode"], "rp")
        self.assertNotIn("prefix", updates)
        self.assertEqual(updates["modules"], {"posts": False})


class TestRoutageHotes(unittest.TestCase):
    ENV = {
        "DISCORD_CLIENT_ID": "123456789012345678",
        "DISCORD_CLIENT_SECRET": "secret-oauth-de-test",
        "DASHBOARD_BASE_URL": "https://admin-boukibot.example.com",
        "PUBLIC_BASE_URL": "https://boukibot.example.com",
        "SESSION_SECRET": "secret-de-session-de-test-32-caracteres",
    }

    def test_types_hotes(self):
        self.assertEqual(
            d.type_hote("boukibot.example.com", self.ENV), "public")
        self.assertEqual(
            d.type_hote("BOUKIBOT.EXAMPLE.COM:443", self.ENV), "public")
        self.assertEqual(
            d.type_hote("admin-boukibot.example.com", self.ENV), "admin")
        self.assertEqual(d.type_hote("localhost:8080", self.ENV), "local")
        self.assertEqual(d.type_hote("127.0.0.1:8080", self.ENV), "local")
        self.assertEqual(d.type_hote("", self.ENV), "local")

    def test_hotes_par_defaut(self):
        env = dict(self.ENV)
        del env["PUBLIC_BASE_URL"]
        self.assertEqual(d.type_hote("boukibot.example.com", env), "public")

    def test_lien_invitation(self):
        lien = d.lien_invitation(self.ENV)
        self.assertIn("client_id=123456789012345678", lien)
        self.assertIn("permissions=309506165824", lien)
        self.assertIn("scope=bot+applications.commands", lien)
        lien_defaut = d.lien_invitation({"DISCORD_CLIENT_ID": "abc"})
        self.assertIn("client_id=0000000000000000000", lien_defaut)


class TestSitePublicAdmin(unittest.IsolatedAsyncioTestCase):
    ENV = TestRoutageHotes.ENV

    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        app = d.creer_app(bot=None, db_handler=None, env=self.ENV)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def get(self, chemin, hote):
        return await self.client.get(
            chemin, headers={"Host": hote}, allow_redirects=False)

    async def test_page_publique(self):
        reponse = await self.get("/", "boukibot.example.com")
        self.assertEqual(reponse.status, 200)
        texte = await reponse.text()
        self.assertIn("Ajouter à mon serveur", texte)
        self.assertIn("client_id=123456789012345678", texte)
        self.assertIn("permissions=309506165824", texte)
        # Connexion directe : le bouton mène à /login (Discord),
        # sans page de connexion intermédiaire.
        self.assertIn("https://admin-boukibot.example.com/login", texte)
        self.assertIn("/banque", texte)
        self.assertNotIn("/api/", texte)

    async def test_dashboard_bloque_sur_hote_public(self):
        for chemin in ("/api/me", "/api/guilds", "/auth/callback",
                       "/static/app.js", "/static/app.css"):
            reponse = await self.get(chemin, "boukibot.example.com")
            self.assertEqual(reponse.status, 404, chemin)
        reponse = await self.client.post(
            "/api/guilds/123/config", json={},
            headers={"Host": "boukibot.example.com"},
            allow_redirects=False)
        self.assertEqual(reponse.status, 404)
        reponse = await self.client.post(
            "/logout", headers={"Host": "boukibot.example.com"},
            allow_redirects=False)
        self.assertEqual(reponse.status, 404)

    async def test_redirections_depuis_public(self):
        reponse = await self.get("/login", "boukibot.example.com")
        self.assertEqual(reponse.status, 302)
        self.assertEqual(
            reponse.headers["Location"],
            "https://admin-boukibot.example.com/login")
        reponse = await self.get("/admin", "boukibot.example.com")
        self.assertEqual(reponse.status, 302)
        self.assertEqual(
            reponse.headers["Location"],
            "https://admin-boukibot.example.com/login")

    async def test_dashboard_sur_hote_admin(self):
        # Sans session : redirection directe vers Discord via /login.
        reponse = await self.get("/", "admin-boukibot.example.com")
        self.assertEqual(reponse.status, 302)
        self.assertEqual(reponse.headers["Location"], "/login")
        # Retour d'erreur/annulation : le panel s'affiche avec le
        # message, sans boucle de redirection.
        reponse = await self.get("/?erreur=annulation",
                                 "admin-boukibot.example.com")
        self.assertEqual(reponse.status, 200)
        self.assertIn("Dashboard", await reponse.text())
        reponse = await self.get("/admin", "admin-boukibot.example.com")
        self.assertEqual(reponse.status, 302)
        self.assertEqual(reponse.headers["Location"], "/")
        reponse = await self.get(
            "/static/public.css", "admin-boukibot.example.com")
        self.assertEqual(reponse.status, 404)
        # API joignable sur admin (401 sans session, pas 404).
        reponse = await self.get("/api/me", "admin-boukibot.example.com")
        self.assertEqual(reponse.status, 401)

    async def test_login_oauth_redirect_admin(self):
        reponse = await self.get("/login", "admin-boukibot.example.com")
        self.assertEqual(reponse.status, 302)
        self.assertIn("discord.com/oauth2/authorize",
                      reponse.headers["Location"])
        self.assertIn(
            "redirect_uri=https://admin-boukibot.example.com/auth/callback",
            reponse.headers["Location"])

    async def test_local_public_et_admin(self):
        reponse = await self.get("/", "localhost:8080")
        self.assertEqual(reponse.status, 200)
        texte = await reponse.text()
        self.assertIn("Ajouter à mon serveur", texte)
        self.assertIn('href="/login"', texte)
        reponse = await self.get("/admin", "localhost:8080")
        self.assertEqual(reponse.status, 302)
        self.assertEqual(reponse.headers["Location"], "/login")
        reponse = await self.get("/admin?erreur=connexion",
                                 "localhost:8080")
        self.assertEqual(reponse.status, 200)
        self.assertIn("Dashboard", await reponse.text())
        reponse = await self.get("/api/me", "localhost:8080")
        self.assertEqual(reponse.status, 401)
        reponse = await self.get("/healthz", "boukibot.example.com")
        self.assertEqual(reponse.status, 200)


class TestCookieSecure(unittest.TestCase):
    def test_secure_selon_https(self):
        self.assertTrue(d._cookie_secure(
            {"DASHBOARD_BASE_URL": "https://admin-boukibot.example.com"}))
        self.assertFalse(d._cookie_secure(
            {"DASHBOARD_BASE_URL": "http://localhost:8080"}))

    def test_pose_cookie(self):
        from aiohttp import web
        env = dict(TestRoutageHotes.ENV)
        reponse = web.Response()
        d._poser_cookie_session(reponse, "session-abc", env)
        cookie = reponse.cookies["boukibot_session"].output()
        self.assertIn("boukibot_session=", cookie)
        self.assertIn("Secure", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        env_http = dict(env, DASHBOARD_BASE_URL="http://localhost:8080")
        reponse = web.Response()
        d._poser_cookie_session(reponse, "session-abc", env_http)
        cookie = reponse.cookies["boukibot_session"].output()
        self.assertNotIn("Secure", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)


class _FauxBot:
    """Bot factice : présent sur un seul serveur."""

    def __init__(self, guild_id):
        self.guild_id = str(guild_id)

    def get_guild(self, guild_id):
        if str(guild_id) == self.guild_id:
            import types
            return types.SimpleNamespace(id=int(guild_id), name="Serveur")
        return None


class TestLegalEtMesDonnees(unittest.IsolatedAsyncioTestCase):
    ENV = TestRoutageHotes.ENV
    GUILD = "123456789012345678"
    USER = "987654321098765432"
    CSRF = "jeton-csrf-de-test"

    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        self.app = d.creer_app(bot=_FauxBot(self.GUILD), db_handler=None,
                               env=self.ENV)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        import time
        self.app["sessions"]["session-test"] = {
            "user": {"id": self.USER, "username": "membre",
                     "global_name": "Membre", "avatar": None},
            "guilds": [
                {"id": self.GUILD, "name": "Serveur", "icon": None,
                 "permissions": "0", "owner": False},
                {"id": "111111111111111111", "name": "Sans bot",
                 "icon": None, "permissions": "0", "owner": False},
            ],
            "csrf": self.CSRF,
            "expires": time.time() + 3600,
        }
        self.cookie = "boukibot_session=" + d.signer_session(
            "session-test", self.ENV["SESSION_SECRET"])

    async def asyncTearDown(self):
        await self.client.close()

    def entetes(self, hote="admin-boukibot.example.com", session=False,
                csrf=False):
        entetes = {"Host": hote}
        if session:
            entetes["Cookie"] = self.cookie
        if csrf:
            entetes["X-CSRF-Token"] = self.CSRF
        return entetes

    def faux_rgpd(self):
        import types
        appels = {"export": [], "delete": []}
        module = types.ModuleType("rgpd")

        def exporter(guild_id, user_id, base_dir=None):
            appels["export"].append((guild_id, user_id))
            return {"guild_id": guild_id, "user_id": user_id,
                    "solde": {"cash": 42, "bank": 7}}

        def supprimer(guild_id, user_id, base_dir=None):
            appels["delete"].append((guild_id, user_id))
            return {"supprime": True}

        module.exporter_donnees = exporter
        module.supprimer_donnees = supprimer
        return module, appels

    async def test_pages_legales_deux_hotes(self):
        attendus = {
            "/confidentialite": ["Bryan Drouet", "CNIL",
                                 "Bryan_Drouet",
                                 "boukibot_session", "30 jours glissants",
                                 "30 jours", "/donnees", "Mes données",
                                 "hors de l'Union européenne"],
            "/mentions-legales": ["Bryan Drouet", "LCEN",
                                  "OVHcloud", "2 rue Kellermann"],
            "/conditions": ["monnaie", "sans aucune valeur monétaire",
                            "aucun remboursement", "droit français",
                            "sans garantie de"],
        }
        for hote in ("boukibot.example.com", "admin-boukibot.example.com",
                     "localhost:8080"):
            for chemin, marqueurs in attendus.items():
                reponse = await self.client.get(
                    chemin, headers=self.entetes(hote),
                    allow_redirects=False)
                self.assertEqual(reponse.status, 200, (hote, chemin))
                texte = await reponse.text()
                for marqueur in marqueurs:
                    self.assertIn(marqueur, texte, (hote, chemin, marqueur))
                # Aucun e-mail publié (consigne contact Discord uniquement).
                self.assertNotIn("@", texte, (hote, chemin))
                for lien in ("/confidentialite", "/mentions-legales",
                             "/conditions"):
                    self.assertIn(f'href="{lien}"', texte, (hote, chemin))
            reponse = await self.client.get(
                "/static/legal.css", headers=self.entetes(hote),
                allow_redirects=False)
            self.assertEqual(reponse.status, 200, hote)

    async def test_liens_legaux_pieds_de_page(self):
        for hote in ("boukibot.example.com", "admin-boukibot.example.com"):
            reponse = await self.client.get(
                "/", headers=self.entetes(
                    hote, session=hote.startswith("admin-")),
                allow_redirects=False)
            self.assertEqual(reponse.status, 200, hote)
            texte = await reponse.text()
            for lien in ("/confidentialite", "/mentions-legales",
                         "/conditions"):
                self.assertIn(f'href="{lien}"', texte, (hote, lien))

    async def test_entetes_securite_https(self):
        for hote in ("boukibot.example.com", "admin-boukibot.example.com"):
            reponse = await self.client.get(
                "/confidentialite", headers=self.entetes(hote),
                allow_redirects=False)
            self.assertEqual(
                reponse.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(reponse.headers.get("X-Frame-Options"), "DENY")
            self.assertIn("camera=()",
                          reponse.headers.get("Permissions-Policy", ""))
            self.assertIn("microphone=()",
                          reponse.headers.get("Permissions-Policy", ""))
            self.assertIn("geolocation=()",
                          reponse.headers.get("Permissions-Policy", ""))
            hsts = reponse.headers.get("Strict-Transport-Security", "")
            self.assertIn("max-age=31536000", hsts, hote)
            self.assertIn("Content-Security-Policy", reponse.headers)

    async def test_pas_de_hsts_en_http_local(self):
        from aiohttp.test_utils import TestClient, TestServer
        env_http = dict(self.ENV,
                        DASHBOARD_BASE_URL="http://localhost:8080",
                        PUBLIC_BASE_URL="http://localhost:8080")
        app = d.creer_app(bot=None, db_handler=None, env=env_http)
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            reponse = await client.get(
                "/confidentialite", headers={"Host": "localhost:8080"},
                allow_redirects=False)
            self.assertEqual(reponse.status, 200)
            self.assertNotIn("Strict-Transport-Security", reponse.headers)
            self.assertEqual(
                reponse.headers.get("X-Content-Type-Options"), "nosniff")
        finally:
            await client.close()

    async def test_mes_donnees_refus_sans_session(self):
        chemin_export = f"/api/guilds/{self.GUILD}/me/export"
        chemin_delete = f"/api/guilds/{self.GUILD}/me/delete"
        reponse = await self.client.get(
            chemin_export, headers=self.entetes(), allow_redirects=False)
        self.assertEqual(reponse.status, 401)
        reponse = await self.client.post(
            chemin_delete, json={"confirmation": "SUPPRIMER"},
            headers=self.entetes(csrf=True), allow_redirects=False)
        self.assertEqual(reponse.status, 401)
        reponse = await self.client.get(
            "/api/me/guilds", headers=self.entetes(),
            allow_redirects=False)
        self.assertEqual(reponse.status, 401)
        # Sur l'hôte public, l'API reste bloquée même avec session.
        reponse = await self.client.get(
            chemin_export,
            headers=self.entetes("boukibot.example.com", session=True),
            allow_redirects=False)
        self.assertEqual(reponse.status, 404)

    async def test_me_guilds_bot_present_uniquement(self):
        reponse = await self.client.get(
            "/api/me/guilds", headers=self.entetes(session=True),
            allow_redirects=False)
        self.assertEqual(reponse.status, 200)
        donnees = await reponse.json()
        self.assertEqual([g["id"] for g in donnees["guilds"]], [self.GUILD])

    async def test_export_propres_donnees(self):
        module, appels = self.faux_rgpd()
        with mock.patch.dict(sys.modules, {"rgpd": module}):
            reponse = await self.client.get(
                f"/api/guilds/{self.GUILD}/me/export",
                headers=self.entetes(session=True), allow_redirects=False)
        self.assertEqual(reponse.status, 200)
        self.assertIn("attachment",
                      reponse.headers.get("Content-Disposition", ""))
        self.assertIn(f"boukibot-donnees-{self.GUILD}.json",
                      reponse.headers.get("Content-Disposition", ""))
        donnees = await reponse.json()
        self.assertEqual(donnees["user_id"], self.USER)
        self.assertEqual(donnees["solde"]["cash"], 42)
        # Membre simple (permissions 0, pas gérant) : autorisé, et c'est
        # bien l'ID de la session qui est exporté.
        self.assertEqual(appels["export"], [(self.GUILD, self.USER)])

    async def test_export_bot_absent_et_rgpd_absent(self):
        module, appels = self.faux_rgpd()
        with mock.patch.dict(sys.modules, {"rgpd": module}):
            reponse = await self.client.get(
                "/api/guilds/111111111111111111/me/export",
                headers=self.entetes(session=True), allow_redirects=False)
            self.assertEqual(reponse.status, 404)
        self.assertEqual(appels["export"], [])
        with mock.patch.dict(sys.modules, {"rgpd": None}):
            reponse = await self.client.get(
                f"/api/guilds/{self.GUILD}/me/export",
                headers=self.entetes(session=True), allow_redirects=False)
            self.assertEqual(reponse.status, 503)
            reponse = await self.client.post(
                f"/api/guilds/{self.GUILD}/me/delete",
                json={"confirmation": "SUPPRIMER"},
                headers=self.entetes(session=True, csrf=True),
                allow_redirects=False)
            self.assertEqual(reponse.status, 503)

    async def test_suppression_propres_donnees(self):
        module, appels = self.faux_rgpd()
        chemin = f"/api/guilds/{self.GUILD}/me/delete"
        with mock.patch.dict(sys.modules, {"rgpd": module}):
            # Sans CSRF : refusé.
            reponse = await self.client.post(
                chemin, json={"confirmation": "SUPPRIMER"},
                headers=self.entetes(session=True), allow_redirects=False)
            self.assertEqual(reponse.status, 403)
            # Sans confirmation explicite : refusé, rien n'est supprimé.
            for corps in ({}, {"confirmation": "oui"},
                          {"confirmation": "supprimer"}):
                reponse = await self.client.post(
                    chemin, json=corps,
                    headers=self.entetes(session=True, csrf=True),
                    allow_redirects=False)
                self.assertEqual(reponse.status, 400, corps)
            self.assertEqual(appels["delete"], [])
            # OK : un user_id étranger dans le corps est ignoré, seule la
            # session compte.
            reponse = await self.client.post(
                chemin,
                json={"confirmation": "SUPPRIMER",
                      "user_id": "111111111111111111"},
                headers=self.entetes(session=True, csrf=True),
                allow_redirects=False)
            self.assertEqual(reponse.status, 200)
            self.assertTrue((await reponse.json())["ok"])
        self.assertEqual(appels["delete"], [(self.GUILD, self.USER)])

    async def test_ui_mes_donnees(self):
        reponse = await self.client.get(
            "/", headers=self.entetes(session=True),
            allow_redirects=False)
        texte = await reponse.text()
        self.assertIn("Mes données", texte)
        for identifiant in ("mes-donnees-serveur", "btn-export-donnees",
                            "btn-supprimer-donnees"):
            self.assertIn(identifiant, texte)
        reponse = await self.client.get(
            "/static/app.js", headers=self.entetes(),
            allow_redirects=False)
        js = await reponse.text()
        self.assertIn("/api/me/guilds", js)
        self.assertIn('"/me"', js)
        self.assertIn('"/export"', js)
        self.assertIn('"/delete"', js)
        self.assertIn("SUPPRIMER", js)


class TestGrammairePython311(unittest.TestCase):
    def test_tous_les_modules(self):
        # L'image Docker est en Python 3.11 : une syntaxe 3.12 (ex.
        # guillemets imbriqués dans une f-string) crashait le bot.
        import ast
        import glob
        racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        fichiers = glob.glob(os.path.join(racine, "*.py")) + \
            glob.glob(os.path.join(racine, "tests", "*.py")) + \
            glob.glob(os.path.join(racine, "game_libs", "**", "*.py"),
                      recursive=True) + \
            glob.glob(os.path.join(racine, "database", "*.py"))
        self.assertTrue(fichiers)
        for fichier in fichiers:
            with open(fichier, "rb") as flux:
                ast.parse(flux.read(), filename=fichier,
                          feature_version=(3, 11))


if __name__ == "__main__":
    unittest.main()
