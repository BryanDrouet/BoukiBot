"""Internationalisation web du dashboard : FR/EN, sélecteur, RTL.

Couvre la résolution de langue (public/statut/légal automatique :
?lang= > Accept-Language > français, sans sélecteur ni cookie ; admin :
?lang= > cookie > Accept-Language > français, sélecteur dans
Mon compte), les textes web.* (catalogue prioritaire, repli intégré
FR/EN puis français), la langue du serveur dans Configuration et
l'absence de régression design/CSP.
"""
import os
import sys
import time
import types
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
PUBLIC = "boukibot.example.com"
ADMIN = "admin-boukibot.example.com"


def _requete(query=None, cookies=None, accept_language=None):
    headers = {}
    if accept_language is not None:
        headers["Accept-Language"] = accept_language
    return types.SimpleNamespace(query=query or {},
                                 cookies=cookies or {},
                                 headers=headers)


class TestResolutionLangue(unittest.TestCase):
    def test_codes_valides(self):
        self.assertEqual(d._code_langue_valide("en"), "en")
        self.assertEqual(d._code_langue_valide("en-US"), "en")
        self.assertEqual(d._code_langue_valide("pt_BR"), "pt")
        self.assertEqual(d._code_langue_valide("ar"), "ar")
        self.assertIsNone(d._code_langue_valide("xx"))
        self.assertIsNone(d._code_langue_valide(""))
        self.assertIsNone(d._code_langue_valide(None))
        self.assertIsNone(d._code_langue_valide(42))

    def test_priorites(self):
        # ?lang= gagne sur cookie et Accept-Language.
        self.assertEqual(d._langue_requete(_requete(
            {"lang": "en"}, {"boukibot_langue": "fr"}, "fr")), "en")
        # Cookie gagne sur Accept-Language.
        self.assertEqual(d._langue_requete(_requete(
            {}, {"boukibot_langue": "en"}, "fr")), "en")
        # Accept-Language avec qualités.
        self.assertEqual(d._langue_requete(_requete(
            {}, {}, "fr;q=0.5, en-US;q=0.9")), "en")
        self.assertEqual(d._langue_requete(_requete(
            {}, {}, "de-DE, de;q=0.8, en;q=0.5")), "de")
        # Invalides ignorés, repli français.
        self.assertEqual(d._langue_requete(_requete(
            {"lang": "xx"}, {"boukibot_langue": "zz"}, "xx-YY")), "fr")
        self.assertEqual(d._langue_requete(_requete()), "fr")
        self.assertEqual(d._langue_requete(_requete(
            {}, {}, "en;q=0, fr;q=0.5")), "fr")

    def test_priorites_automatique_public(self):
        # ?lang= régional prioritaire sur Accept-Language et cookie.
        self.assertEqual(d._langue_requete(_requete(
            {"lang": "fr-FR"}, {"boukibot_langue": "en"},
            "en-US,en;q=0.9"), automatique=True), "fr")
        self.assertEqual(d._langue_requete(_requete(
            {"lang": "en-US"}, {}, "fr-FR"), automatique=True), "en")
        # Sans paramètre : navigateur, cookie admin ignoré.
        self.assertEqual(d._langue_requete(_requete(
            {}, {"boukibot_langue": "fr"}, "en-GB,en;q=0.9"),
            automatique=True), "en")
        self.assertEqual(d._langue_requete(_requete(
            {}, {"boukibot_langue": "en"}, "fr-FR,fr;q=0.9"),
            automatique=True), "fr")
        # Paramètre invalide : repli navigateur puis français.
        self.assertEqual(d._langue_requete(_requete(
            {"lang": "xx-YY"}, {}, "de-DE"), automatique=True), "de")
        self.assertEqual(d._langue_requete(_requete(
            {}, {"boukibot_langue": "en"}), automatique=True), "fr")

    def test_sens_ecriture(self):
        self.assertEqual(d._attributs_html("fr"), 'lang="fr"')
        self.assertEqual(d._attributs_html("en"), 'lang="en"')
        self.assertEqual(d._attributs_html("ar"), 'lang="ar" dir="rtl"')


class TestTextesWeb(unittest.TestCase):
    def test_fr_en_et_repli(self):
        self.assertEqual(d._texte_web("web.commun.langue", "fr"), "Langue")
        self.assertEqual(d._texte_web("web.commun.langue", "en"),
                         "Language")
        # Catalogue complet : l'arabe est servi, pas le repli français.
        self.assertEqual(d._texte_web("web.commun.langue", "ar"), "اللغة")
        self.assertNotIn("web.", d._texte_web("web.public.hero_titre",
                                              "de"))
        # Placeholders.
        self.assertIn(
            "BoukiBot",
            d._texte_web("web.public.meta_description", "en",
                         nom="BoukiBot"))

    def test_catalogue_prioritaire(self):
        faux = types.SimpleNamespace(
            LANGUES=d._langues_web(),
            catalogue=lambda langue: (
                {"web.commun.langue": "Texte catalogue"}
                if langue == "en" else {}),
            traduire=lambda cle, langue="fr", **v: (
                "Texte catalogue" if cle == "web.commun.langue"
                else cle))
        ancien = d._i18n
        d._i18n = faux
        try:
            self.assertEqual(d._texte_web("web.commun.langue", "en"),
                             "Texte catalogue")
            # Clé absente du catalogue : repli intégré, pas la clé brute.
            self.assertEqual(d._texte_web("web.commun.statut", "en"),
                             "Status")
        finally:
            d._i18n = ancien

    def test_catalogue_fr_seul_ne_masque_pas_en(self):
        # Catalogue FR arrivé avant l'EN : la page EN garde l'anglais
        # intégré au lieu du repli français de traduire().
        faux = types.SimpleNamespace(
            LANGUES=d._langues_web(),
            catalogue=lambda langue: (
                {"web.commun.langue": "Langue (catalogue)"}
                if langue == "fr" else {}),
            traduire=lambda cle, langue="fr", **v: "Langue (catalogue)")
        ancien = d._i18n
        d._i18n = faux
        try:
            self.assertEqual(d._texte_web("web.commun.langue", "en"),
                             "Language")
            self.assertEqual(d._texte_web("web.commun.langue", "fr"),
                             "Langue (catalogue)")
            self.assertEqual(d._texte_web("web.commun.langue", "de"),
                             "Langue (catalogue)")
        finally:
            d._i18n = ancien

    def test_sans_module_i18n(self):
        ancien = d._i18n
        d._i18n = None
        try:
            self.assertEqual(d._texte_web("web.commun.statut", "en"),
                             "Status")
            self.assertIn("en", d._langues_web())
            self.assertIn("ar", d._langues_web())
        finally:
            d._i18n = ancien


class TestConfigLangueServeur(unittest.TestCase):
    def test_valider_config(self):
        for valeur in ("", "fr", "en", "ar", "zh"):
            updates, erreur = d.valider_config({"langue": valeur})
            self.assertIsNone(erreur, valeur)
            self.assertEqual(updates["langue"], valeur)
        for invalide in ("xx", "en-US", 42, None, True):
            updates, erreur = d.valider_config({"langue": invalide})
            self.assertIsNone(updates, invalide)
            self.assertIsNotNone(erreur, invalide)

    def test_config_publique(self):
        guild = types.SimpleNamespace(name="Serveur", id=123)
        self.assertEqual(
            d._config_publique({"langue": "en"}, guild)["langue"], "en")
        self.assertEqual(
            d._config_publique({"langue": ""}, guild)["langue"], "")
        self.assertEqual(
            d._config_publique({"langue": "xx"}, guild)["langue"], "")
        self.assertEqual(d._config_publique({}, guild)["langue"], "")

    def test_champ_dashboard_et_js(self):
        page = d._page_html("BoukiBot", "", "en", "/")
        self.assertIn('id="cfg-langue-etiquette">Server language', page)
        self.assertIn('data-valeur="" aria-selected="true">', page)
        self.assertIn("Automatic", page)
        self.assertIn('data-valeur="ar" aria-selected="false" lang="ar">', page)
        self.assertIn(
            'BoukiListes.definir("cfg-langue", config.langue || "");',
            d._JS)
        self.assertIn('langue: $("cfg-langue").value,', d._JS)
        # Sélecteur de mode traduit lui aussi (catalogue EN).
        self.assertIn('id="cfg-mode-etiquette">Mode', page)
        self.assertIn("Normal — DMs allowed",
                      page)
        self.assertIn("RP — server only", page)
        self.assertIn("Normal: DMs. RP: server only.", page)
        self.assertIn('BoukiListes.definir("cfg-mode"', d._JS)
        self.assertIn('mode: $("cfg-mode").value,', d._JS)


class TestPagesI18n(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        app = d.creer_app(bot=None, db_handler=None, env=ENV)
        # Session valide : sans elle, l'admin redirige vers Discord.
        app["sessions"]["session-test"] = {
            "user": {"id": "987654321098765432"}, "guilds": [],
            "csrf": "jeton", "expires": time.time() + 3600,
            "auth_time": time.time(),
        }
        self.cookie = "boukibot_session=" + d.signer_session(
            "session-test", ENV["SESSION_SECRET"])
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def get(self, chemin, hote=PUBLIC, **headers):
        entetes = {"Host": hote}
        if hote == ADMIN:
            entetes["Cookie"] = self.cookie
        entetes.update(headers)
        reponse = await self.client.get(chemin, headers=entetes,
                                        allow_redirects=False)
        self.assertEqual(reponse.status, 200, (chemin, hote))
        return reponse, await reponse.text()

    async def test_public_en_param_sans_cookie_ni_selecteur(self):
        reponse, texte = await self.get("/?lang=en-US")
        self.assertIn('<html lang="en">', texte)
        self.assertIn("An economy for your", texte)
        self.assertNotIn("selecteur-langue", texte)
        self.assertNotIn("<select", texte)
        self.assertNotIn("boukibot_langue",
                         reponse.headers.get("Set-Cookie", ""))
        self.assertIn("Content-Security-Policy", reponse.headers)
        self.assertIn("script-src 'self'",
                      reponse.headers["Content-Security-Policy"])
        self.assertNotIn("<script>", texte)  # aucun JS inline (CSP)
        self.assertIn("/statut?lang=en", texte)
        self.assertIn(
            "https://admin-boukibot.example.com/login?lang=en", texte)

    async def test_public_cookie_ignore_et_accept_language(self):
        # Cookie de préférence admin : ignoré côté public.
        _r, texte = await self.get("/", Cookie="boukibot_langue=en")
        self.assertIn('<html lang="fr">', texte)
        # ?lang=fr-FR prioritaire sur un navigateur anglais.
        _r, texte = await self.get(
            "/?lang=fr-FR", **{"Accept-Language": "en-US,en;q=0.9"})
        self.assertIn('<html lang="fr">', texte)
        self.assertIn("/statut?lang=fr", texte)
        _r, texte = await self.get(
            "/", **{"Accept-Language": "en-GB,en;q=0.9,fr;q=0.5"})
        self.assertIn('<html lang="en">', texte)
        _r, texte = await self.get("/")
        self.assertIn('<html lang="fr">', texte)
        self.assertIn("Une économie pour ton", texte)
        self.assertLess(len(texte.encode()), 14000)

    async def test_arabe_rtl(self):
        _r, texte = await self.get("/?lang=ar")
        self.assertIn('<html lang="ar" dir="rtl">', texte)
        self.assertNotIn("selecteur-langue", texte)

    async def test_admin_en(self):
        _r, texte = await self.get("/?lang=en", ADMIN)
        self.assertIn('<html lang="en">', texte)
        self.assertIn("Sign in with Discord", texte)
        self.assertIn("Server language", texte)
        self.assertIn('id="selecteur-langue"', texte)
        self.assertIn('id="message" class="toast-conteneur"', texte)

    async def test_statut_en(self):
        _r, texte = await self.get("/statut?lang=en")
        self.assertIn('<html lang="en">', texte)
        self.assertIn("<title>Status —", texte)
        self.assertIn("Last checked:", texte)
        self.assertNotIn("selecteur-langue", texte)

    async def test_legales_en(self):
        attendus = {
            "/confidentialite?lang=en": ["Privacy policy",
                                          "Last updated:",
                                          "boukibot_langue", "CNIL"],
            "/mentions-legales?lang=en": ["Legal notice", "OVHcloud"],
            "/conditions?lang=en": ["Terms of use", "French law"],
        }
        for chemin, marqueurs in attendus.items():
            _r, texte = await self.get(chemin)
            self.assertIn('<html lang="en">', texte, chemin)
            self.assertNotIn("selecteur-langue", texte, chemin)
            for marqueur in marqueurs:
                self.assertIn(marqueur, texte, (chemin, marqueur))
            self.assertNotIn("@", texte, chemin)

    async def test_js_langue_deux_hotes(self):
        for hote in (PUBLIC, ADMIN):
            _r, js = await self.get("/static/langue.js", hote)
            self.assertIn("localStorage", js)
            self.assertIn("boukibot_langue", js)
            self.assertIn("selecteur-langue", js)

    async def test_css_selecteur_rtl(self):
        for chemin, hote in (("/static/public.css", PUBLIC),
                             ("/static/app.css", ADMIN),
                             ("/static/legal.css", PUBLIC)):
            _r, css = await self.get(chemin, hote)
            self.assertIn(".langue", css, chemin)
            self.assertIn('[dir="rtl"]', css, chemin)
            # Design inchangé : vert/rouge et cible 44px toujours là.
            self.assertIn("--vert:#35c759", css, chemin)
            self.assertIn("--rouge:#ff6b5e", css, chemin)
            self.assertIn("--cible:44px", css, chemin)


if __name__ == "__main__":
    unittest.main()
