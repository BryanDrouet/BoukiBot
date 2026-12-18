"""Sélecteurs rôles/salons du dashboard : structure, hiérarchie, validation."""
import os
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d

GUILD = "123456789012345678"


def role(rid, nom, position, couleur=0, managed=False):
    return types.SimpleNamespace(
        id=rid, name=nom, position=position, managed=managed,
        mentionable=False,
        colour=types.SimpleNamespace(value=couleur))


def salon(cid, nom, type_nom="text", categorie=None, position=0):
    return types.SimpleNamespace(
        id=cid, name=nom, position=position,
        type=types.SimpleNamespace(name=type_nom), category=categorie)


def fausse_guild(position_bot=5, gerer_roles=True):
    categorie = salon(200000000000000001, "Général", "category")
    roles = [
        role(int(GUILD), "@everyone", 0),
        role(300000000000000001, "Membre", 1, 0x35C759),
        role(300000000000000002, "Gérant", 3, 0xFF6B5E),
        role(300000000000000003, "BoukiBot", position_bot),
        role(300000000000000004, "Admin", 9, 0xFF0000),
        role(300000000000000005, "Intégration", 2, managed=True),
    ]
    guild = types.SimpleNamespace(
        id=int(GUILD), name="Serveur", roles=roles,
        channels=[
            salon(200000000000000002, "annonces", "news", categorie, 1),
            salon(200000000000000003, "logs", "text", categorie, 2),
            salon(200000000000000004, "vocal", "voice", None, 3),
            salon(200000000000000005, "posts", "forum", None, 4),
        ],
        me=types.SimpleNamespace(
            top_role=roles[3],
            guild_permissions=types.SimpleNamespace(
                manage_roles=gerer_roles, administrator=False)),
    )
    guild.get_role = lambda rid: next(
        (r for r in roles if r.id == rid), None)
    guild.get_channel = lambda cid: next(
        (c for c in guild.channels if c.id == cid), None)
    guild.get_member = lambda uid: None
    return guild


class TestStructure(unittest.TestCase):
    def test_roles_positions_couleurs_applicable(self):
        structure = d.structure_serveur(None, fausse_guild())
        par_nom = {r["name"]: r for r in structure["roles"]}
        self.assertEqual(par_nom["Membre"]["color"], "#35c759")
        self.assertIsNone(par_nom["BoukiBot"]["color"])
        self.assertTrue(par_nom["Membre"]["applicable"])
        self.assertTrue(par_nom["Gérant"]["applicable"])
        # Au-dessus du bot (position 5) : non applicable, avertissement.
        self.assertFalse(par_nom["Admin"]["applicable"])
        self.assertTrue(par_nom["Admin"]["trop_haut"])
        # Rôle géré et @everyone jamais applicables.
        self.assertFalse(par_nom["Intégration"]["applicable"])
        self.assertFalse(par_nom["@everyone"]["applicable"])
        self.assertTrue(par_nom["@everyone"]["everyone"])
        # Tri hiérarchique décroissant, comme Discord.
        positions = [r["position"] for r in structure["roles"]]
        self.assertEqual(positions, sorted(positions, reverse=True))
        self.assertFalse(structure["bot"]["tout_en_haut"])
        self.assertEqual(structure["bot"]["top_position"], 5)
        self.assertTrue(structure["bot"]["can_manage_roles"])

    def test_bot_tout_en_haut(self):
        structure = d.structure_serveur(None, fausse_guild(position_bot=10))
        self.assertTrue(structure["bot"]["tout_en_haut"])
        admin = next(r for r in structure["roles"] if r["name"] == "Admin")
        self.assertTrue(admin["applicable"])
        self.assertFalse(admin["trop_haut"])

    def test_sans_permission_gerer_roles(self):
        structure = d.structure_serveur(
            None, fausse_guild(gerer_roles=False))
        self.assertFalse(structure["bot"]["can_manage_roles"])
        self.assertFalse(any(r["applicable"] for r in structure["roles"]))

    def test_salons_types_et_categories(self):
        structure = d.structure_serveur(None, fausse_guild())
        par_nom = {c["name"]: c for c in structure["channels"]}
        self.assertEqual(par_nom["annonces"]["type"], "news")
        self.assertEqual(par_nom["annonces"]["category_name"], "Général")
        self.assertEqual(par_nom["vocal"]["type"], "voice")
        self.assertEqual(par_nom["posts"]["type"], "forum")
        self.assertIsNone(par_nom["vocal"]["category_id"])

    def test_aucune_donnee_membre(self):
        structure = d.structure_serveur(None, fausse_guild())
        texte = repr(structure)
        self.assertNotIn("members", texte)
        self.assertNotIn("permissions\"", texte.replace(
            "can_manage_roles", ""))


class TestValidationChoix(unittest.TestCase):
    def test_role_nom_existant(self):
        guild = fausse_guild()
        self.assertIsNone(d._valider_choix_structure(
            guild, {"role_gerant": "Gérant"}))
        erreur = d._valider_choix_structure(
            guild, {"role_gerant": "Inexistant"})
        # Erreur grand public : le libellé de l'écran, pas le
        # nom technique du champ.
        self.assertIn("rôle gérant", erreur)
        self.assertNotIn("role_gerant", erreur)

    def test_salon_id_et_type(self):
        guild = fausse_guild()
        self.assertIsNone(d._valider_choix_structure(
            guild, {"salon_annonces": 200000000000000002}))
        self.assertIsNotNone(d._valider_choix_structure(
            guild, {"salon_annonces": 999999999999999999}))
        # Un salon vocal ne peut pas recevoir les annonces.
        self.assertIsNotNone(d._valider_choix_structure(
            guild, {"salon_logs": 200000000000000004}))
        # Forum accepté pour les posts.
        self.assertIsNone(d._valider_choix_structure(
            guild, {"salon_posts": 200000000000000005}))

    def test_role_ping_id(self):
        guild = fausse_guild()
        self.assertIsNone(d._valider_choix_structure(
            guild, {"role_ping_annonces": 300000000000000001}))
        self.assertIsNotNone(d._valider_choix_structure(
            guild, {"role_ping_annonces": 999999999999999999}))

    def test_liste_vide_ne_bloque_pas(self):
        guild = types.SimpleNamespace(id=int(GUILD), roles=[], channels=[])
        self.assertIsNone(d._valider_choix_structure(
            guild, {"role_gerant": "Peu importe",
                    "salon_logs": 200000000000000003}))


class _FauxBot:
    def __init__(self, guild):
        self.guild = guild
        self.user = types.SimpleNamespace(id=400000000000000001)

    def get_guild(self, guild_id):
        return self.guild if str(guild_id) == GUILD else None


class TestApiStructure(unittest.IsolatedAsyncioTestCase):
    ENV = {
        "DISCORD_CLIENT_ID": "123456789012345678",
        "DISCORD_CLIENT_SECRET": "secret-oauth-de-test",
        "DASHBOARD_BASE_URL": "https://admin-boukibot.example.com",
        "SESSION_SECRET": "secret-de-session-de-test-32-caracteres",
    }

    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        self.app = d.creer_app(bot=_FauxBot(fausse_guild()),
                               db_handler=None, env=self.ENV)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.app["sessions"]["s"] = {
            "user": {"id": "987654321098765432"},
            "guilds": [{"id": GUILD, "name": "Serveur", "icon": None,
                        "permissions": "8", "owner": False}],
            "csrf": "jeton", "expires": time.time() + 3600,
        }
        self.cookie = "boukibot_session=" + d.signer_session(
            "s", self.ENV["SESSION_SECRET"])

    async def asyncTearDown(self):
        await self.client.close()

    async def test_structure_reservee_aux_gerants(self):
        chemin = f"/api/guilds/{GUILD}/structure"
        sans = await self.client.get(
            chemin, headers={"Host": "admin-boukibot.example.com"})
        self.assertEqual(sans.status, 401)
        reponse = await self.client.get(chemin, headers={
            "Host": "admin-boukibot.example.com", "Cookie": self.cookie})
        self.assertEqual(reponse.status, 200)
        donnees = await reponse.json()
        self.assertEqual(len(donnees["roles"]), 6)
        self.assertEqual(len(donnees["channels"]), 4)
        self.assertFalse(donnees["bot"]["tout_en_haut"])


class TestInterfaceSelecteurs(unittest.TestCase):
    def test_html_et_js(self):
        page = d._page_html("BoukiBot", None, "fr")
        # 3 rôles config + ping + 3 salons + 4 rôles item + salaire.
        self.assertEqual(page.count("data-selecteur="), 12)
        self.assertIn('id="alerte-hierarchie"', page)
        self.assertNotIn("nom exact", page)
        self.assertNotIn("ID du salon", page)
        self.assertNotIn("ID Discord du rôle", page)
        page_en = d._page_html("BoukiBot", None, "en")
        self.assertIn("Manager role", page_en)
        self.assertIn("Announcements channel", page_en)
        js = d._JS
        for marqueur in ("initSelecteurs", "chargerStructure",
                         "/structure", "chip-retirer", "trop_haut",
                         "tout en", "very top", "required_roles",
                         "given_roles", "removed_roles",
                         "excluded_roles"):
            self.assertIn(marqueur, js)
        self.assertIn(".selecteur-liste", d._CSS)
        self.assertIn(".chip", d._CSS)
        self.assertIn(".alerte-hierarchie", d._CSS)


if __name__ == "__main__":
    unittest.main()


class TestCompteEtBrouillon(unittest.TestCase):
    def test_page_compte(self):
        page = d._page_html("BoukiBot", None, "fr")
        self.assertIn('id="vue-compte"', page)
        self.assertIn("Mon compte", page)
        # Langue et Mes données dans Mon compte, pas dans l'en-tête/accueil.
        entete = page.split("</header>")[0]
        self.assertNotIn("selecteur-langue", entete)
        self.assertNotIn("vue-mes-donnees", page.split('id="vue-compte"')[0]
                         .split('id="vue-serveurs"')[-1])
        compte = page.split('id="vue-compte"')[1].split('id="vue-dashboard"')[0]
        self.assertIn("selecteur-langue", compte)
        self.assertIn("vue-mes-donnees", compte)
        self.assertIn('id="btn-deconnexion"', compte)
        # Avatar dans l'en-tête, le rail et le profil.
        for identifiant in ("avatar-utilisateur",
                            "compte-avatar", "btn-compte"):
            self.assertIn(f'id="{identifiant}"', page)
        page_en = d._page_html("BoukiBot", None, "en")
        self.assertIn("My account", page_en)

    def test_js_brouillon_et_routes(self):
        js = d._JS
        for marqueur in ("boukibot_brouillon_", "restaurerBrouillon",
                         "effacerBrouillon", "ouvrirCompte",
                         "afficherUtilisateur", "avatar_url",
                         "/compte"):
            self.assertIn(marqueur, js)
        self.assertNotIn("Brouillon restauré", js)
        self.assertIn(".chip-utilisateur", d._CSS)
        self.assertIn(".sous-titre { display:none; }", d._CSS)

    def test_routes_compte(self):
        app = d.creer_app(bot=None, db_handler=None, env={
            "DISCORD_CLIENT_ID": "123456789012345678",
            "DISCORD_CLIENT_SECRET": "secret-oauth-de-test",
            "DASHBOARD_BASE_URL": "https://admin-boukibot.example.com",
            "SESSION_SECRET": "secret-de-session-de-test-32-caracteres",
        })
        chemins = {route.resource.canonical
                   for route in app.router.routes()}
        self.assertIn("/compte", chemins)
        self.assertIn("/admin/compte", chemins)
