"""Refonte dashboard inspirée structurellement des panels Discord :
rail serveurs, catégories/recherche, URL lisibles, aperçus,
navigation modules persistante sans burger."""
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
    "PUBLIC_BASE_URL": "https://boukibot.example.com",
    "SESSION_SECRET": "secret-de-session-de-test-32-caracteres",
}
GUILD = "123456789012345678"
SANS_BOT = "222222222222222222"
USER = "987654321098765432"


class _Bot:
    guilds = []

    def get_guild(self, guild_id):
        if str(guild_id) == GUILD:
            return types.SimpleNamespace(
                id=int(GUILD), name="Serveur", member_count=3,
                members=[], get_member=lambda uid: None)
        return None


def _session():
    return {
        "user": {"id": USER},
        "guilds": [
            {"id": GUILD, "name": "Serveur", "icon": None,
             "permissions": str(0x8), "owner": False},
            {"id": SANS_BOT, "name": "Autre serveur", "icon": None,
             "permissions": str(0x20), "owner": False},
            {"id": "333333333333333333", "name": "Membre simple",
             "icon": None, "permissions": "0", "owner": False},
        ],
        "csrf": "jeton-csrf",
        "expires": time.time() + 3600,
    }


class TestStructure(unittest.TestCase):
    def test_rail_categories_gabarit_apercus(self):
        page = d._page_html("BoukiBot", "")
        for attendu in (
                'id="rail-serveurs"', 'id="rail-liste"',
                'id="rail-ajouter"', 'class="categorie"',
                'id="maitre-boutique"', 'id="maitre-salaires"',
                'id="apercu-annonce-titre"',
                'id="modele-item"', 'id="modele-annonce"',
                'id="bloc-sans-bot"'):
            self.assertIn(attendu, page)
        # Rail : un seul bouton home/profil (accueil), profil via l'en-tête.
        self.assertIn('id="rail-accueil"', page)
        self.assertNotIn('id="rail-compte"', page)
        # Simplifications : ni raccourcis clavier, ni stats dans la barre,
        # pas de bouton retour, pas de burger : les catégories
        # n'apparaissent qu'avec un serveur sélectionné.
        self.assertNotIn('id="raccourcis"', page)
        self.assertNotIn('id="stats-serveur"', page)
        self.assertNotIn('id="btn-retour"', page)
        # Sélecteur du mode du serveur (normal = MP possibles,
        # RP = serveur uniquement) dans la section identité, avec aide.
        self.assertIn('id="cfg-mode"', page)
        self.assertIn('id="cfg-mode-etiquette"', page)
        self.assertIn('id="cfg-mode-aide"', page)
        self.assertIn("Normal — MP possibles",
                      page)
        self.assertIn("RP — serveur uniquement", page)
        self.assertIn("Normal : MP. RP : serveur uniquement.",
                      page)
        self.assertIn("RP : serveur uniquement.", page)
        self.assertIn('data-valeur="normal"', page)
        self.assertIn('data-valeur="rp"', page)
        self.assertIn('BoukiListes.definir("cfg-mode"', d._JS)
        self.assertIn('mode: $("cfg-mode").value,', d._JS)
        self.assertNotIn('id="btn-menu-modules"', page)
        # Pas de recherche dans la barre d'onglets défilante.
        self.assertNotIn('id="recherche-module"', page)
        self.assertNotIn('id="aucun-module"', page)
        # Textes courts : descriptions des modules, langue automatique.
        for court in ("Réglages de ton serveur.", "Soldes des membres.",
                      "Items à acheter.", "Revenus par rôle.",
                      "Réglages des activités.",
                      "Message dans ton salon"):
            self.assertIn(court, page)
        self.assertNotIn("locale Discord de chacun", page)
        # Badge retiré : mention pas claire pour Bryan.
        self.assertNotIn("Non désactivable", page)
        self.assertNotIn("badge-actif", page)
        self.assertNotIn('id="voile-menu"', page)
        self.assertNotIn("☰", page)
        self.assertLess(page.index('id="barre-modules"'),
                        page.index('id="vue-serveurs"'))
        self.assertLess(page.index('id="barre-modules"'),
                        page.index('id="vue-dashboard"'))
        # Réglages par serveur uniquement : pas d'onglet général
        # (présence globale retirée du dashboard).
        self.assertNotIn('id="onglet-btn-presence"', page)
        self.assertEqual(page.count('class="entete-module"'), 6)
        self.assertEqual(page.count('class="categorie"'), 4)

    def test_css_1200_rail_nav_persistante(self):
        css = d._CSS
        self.assertIn("--largeur-dashboard:1200px", css)
        self.assertIn("max-width:var(--largeur-dashboard)", css)
        self.assertIn(".rail-bouton.sans-bot", css)
        self.assertIn(".rail-bouton.actif::before", css)
        # Icône façon Discord : arrondi resserré + pastille, centrage grid.
        self.assertIn(".rail-bouton:hover, .rail-bouton:focus-visible "
                      "{ border-radius:35%;", css)
        self.assertIn(".rail-bouton.actif { border-radius:35%;", css)
        self.assertIn("display:grid; place-items:center;", css)
        self.assertIn("scaleY(1)", css)
        self.assertIn("scaleX(1)", css)
        self.assertNotIn(".onglets.ouvert", css)
        self.assertNotIn("translateX(-105%)", css)
        # Mobile : barre d'onglets horizontale défilante collante ;
        # desktop : sidebar persistante à côté du contenu.
        self.assertIn(".onglets-contenu { display:flex; flex-direction:row;",
                      css)
        self.assertIn("top:calc(3.3125rem + 62px);", css)
        self.assertIn(".zone-panel { display:grid;", css)
        self.assertIn("grid-template-columns:var(--barre-modules) "
                      "minmax(0,1fr);", css)
        self.assertIn(".onglets-contenu { flex-direction:column;", css)
        self.assertIn(".avec-apercu", css)
        self.assertIn(".grille-champs", css)

    def test_js_url_recherche_sans_raccourcis(self):
        js = d._JS
        for attendu in ("function rendreRail()", "function routeDepuisUrl()",
                        "/serveurs/", "history.pushState",
                        "function majApercuAnnonce()",
                        "basculerModuleMaitre", "popstate"):
            self.assertIn(attendu, js)
        for absent in ("MODULES[Number(e.key) - 1]", '$("raccourcis")',
                       "stats-serveur", "btn-menu-modules",
                       "fermerMenuModules", "voile-menu",
                       "filtrerModules", "recherche-module"):
            self.assertNotIn(absent, js)

    def test_invitation_serveur_preselectionne(self):
        url = d.lien_invitation(ENV, SANS_BOT)
        self.assertIn(f"guild_id={SANS_BOT}", url)
        self.assertIn("disable_guild_select=true", url)


class TestApiEtRoutes(unittest.IsolatedAsyncioTestCase):
    async def _client(self):
        from aiohttp.test_utils import TestClient, TestServer
        tmp = tempfile.mkdtemp()
        app = d.creer_app(_Bot(), None, env=ENV,
                          sessions_path=os.path.join(tmp, "s.json"))
        app["sessions"][d._empreinte_session("sid")] = _session()
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        cookie = "boukibot_session=" + d.signer_session(
            "sid", ENV["SESSION_SECRET"])
        return client, {"Host": "admin-boukibot.example.com",
                        "Cookie": cookie}

    async def test_guilds_sans_bot_grises_avec_invitation(self):
        client, entetes = await self._client()
        reponse = await client.get("/api/guilds", headers=entetes)
        self.assertEqual(reponse.status, 200)
        donnees = await reponse.json()
        par_id = {g["id"]: g for g in donnees["guilds"]}
        self.assertTrue(par_id[GUILD]["bot_present"])
        self.assertTrue(par_id[GUILD]["can_manage"])
        self.assertFalse(par_id[SANS_BOT]["bot_present"])
        self.assertFalse(par_id[SANS_BOT]["can_manage"])
        self.assertIn(f"guild_id={SANS_BOT}",
                      par_id[SANS_BOT]["invite_url"])
        # Membre simple sans bot : pas d'invitation possible, absent.
        self.assertNotIn("333333333333333333", par_id)
        self.assertIn("invite_url", donnees)

    async def test_url_lisible_serveur_module(self):
        client, entetes = await self._client()
        for chemin in (f"/serveurs/{GUILD}/boutique",
                       f"/admin/serveurs/{GUILD}/annonce"):
            reponse = await client.get(chemin, headers=entetes,
                                       allow_redirects=False)
            self.assertIn(reponse.status, (200, 302), chemin)
            if reponse.status == 200:
                self.assertIn('id="rail-serveurs"', await reponse.text())


if __name__ == "__main__":
    unittest.main()
