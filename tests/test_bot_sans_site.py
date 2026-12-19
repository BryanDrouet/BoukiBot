"""Bot 100 % gérable sans site (étape A, 19 décembre 2026).

Annonce libre titre + message, ajustement de solde cash + banque
en delta avec création de compte, édition d'un item existant,
champ de config vidé (rôle, salon, emoji) et nom de serveur
personnalisé : tout en slash commands, i18n 13 langues.
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("BOT_TOKEN", "test")

import discord

import announces
import anonymisation
import database
import guild_config as g
import presentation

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USER = 111111111111111111
GUILD = 333333333333333333


def _handler(tmp):
    handler = database.pythonboat_database_handler.__new__(
        database.pythonboat_database_handler)
    handler._legacy_path = os.path.join(tmp, "database.json")
    handler._guilds_dir = os.path.join(tmp, "guilds")
    handler._caches = {}
    handler._io_lock = threading.Lock()
    handler._currency_symbol_override = None
    handler.client = None
    handler.variable_dict = {"slut": 0, "crime": 1, "work": 2,
                             "rob": 3, "adventure": 4}
    handler.discord_error_rgb_code = discord.Color.red()
    handler.discord_blue_rgb_code = discord.Color.blue()
    handler.discord_success_rgb_code = discord.Color.green()
    return handler


class TestAnnonceLibre(unittest.IsolatedAsyncioTestCase):
    CFG = {"role_gerant": "Gérant", "salon_annonces": 111,
           "role_ping_annonces": 222, "salon_logs": 333}

    def _bot(self, salon):
        bot = MagicMock()
        bot.get_channel.side_effect = (
            lambda identifiant: salon if identifiant == 111 else None)
        return bot

    async def test_publie_titre_message_et_ping(self):
        salon = SimpleNamespace(send=AsyncMock())
        with patch.object(announces, "publier_log", new=AsyncMock()):
            publie, salon_id = await announces.publier_annonce_libre(
                dict(self.CFG), self._bot(salon), MagicMock(),
                "  Soirée jeux  ", "Vendredi 20 h, venez nombreux !")
        self.assertTrue(publie)
        self.assertEqual(salon_id, "111")
        self.assertEqual(salon.send.await_count, 2)
        self.assertIn("<@&222>", salon.send.await_args_list[0].args[0])
        embed = salon.send.await_args_list[1].kwargs["embed"]
        self.assertIn("Soirée jeux", embed.title)
        self.assertIn("Vendredi 20 h", embed.description)
        # Le texte libre ne peut pinger personne.
        mentions = salon.send.await_args_list[1].kwargs["allowed_mentions"]
        self.assertFalse(mentions.everyone)
        self.assertFalse(mentions.users)
        self.assertFalse(mentions.roles)

    async def test_sans_role_ping_aucune_mention_cassee(self):
        salon = SimpleNamespace(send=AsyncMock())
        cfg = dict(self.CFG, role_ping_annonces="")
        with patch.object(announces, "publier_log", new=AsyncMock()):
            publie, _ = await announces.publier_annonce_libre(
                cfg, self._bot(salon), MagicMock(), "Titre", "Message")
        self.assertTrue(publie)
        self.assertEqual(salon.send.await_count, 1)
        self.assertIn("embed", salon.send.await_args.kwargs)

    async def test_salon_absent_et_textes_invalides(self):
        bot = MagicMock()
        bot.get_channel.return_value = None
        publie, code = await announces.publier_annonce_libre(
            dict(self.CFG, salon_annonces=""), bot, MagicMock(),
            "Titre", "Message")
        self.assertEqual((publie, code), (False, "salon_absent"))
        publie, code = await announces.publier_annonce_libre(
            dict(self.CFG), bot, MagicMock(), "Titre", "Message")
        self.assertEqual((publie, code), (False, "salon_absent"))
        for titre, message, attendu in (
                ("", "Message", "titre"),
                ("x" * 257, "Message", "titre"),
                ("Titre", "  ", "message"),
                ("Titre", "x" * 4001, "message")):
            publie, code = await announces.publier_annonce_libre(
                dict(self.CFG), bot, MagicMock(), titre, message)
            self.assertEqual((publie, code), (False, attendu))

    async def test_envoi_refuse(self):
        salon = SimpleNamespace(
            send=AsyncMock(side_effect=discord.HTTPException(
                MagicMock(status=403), "refusé")))
        publie, code = await announces.publier_annonce_libre(
            dict(self.CFG), self._bot(salon), MagicMock(),
            "Titre", "Message")
        self.assertEqual((publie, code), (False, "envoi_refuse"))


class BaseBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.handler = _handler(self.tmp.name)
        database.set_current_guild(GUILD)

    def tearDown(self):
        database.set_current_guild(None)
        self.tmp.cleanup()


class TestAjusterSolde(BaseBase):
    def test_cree_le_compte_et_applique_les_deltas(self):
        resultat = self.handler.ajuster_solde(USER, 500, 2000)
        self.assertEqual(resultat, {"created": True, "clamped": False,
                                    "cash": 500, "bank": 2000,
                                    "total": 2500})
        contenu = self.handler._load_json()
        self.assertEqual(len(contenu["userdata"]), 1)
        # Pseudonymisé : jamais l'ID Discord en clair.
        self.assertEqual(contenu["userdata"][0]["user_id"],
                         anonymisation.pseudonyme(USER))
        self.assertNotIn(str(USER), json.dumps(contenu["userdata"]))

    def test_creer_un_compte_a_zero(self):
        resultat = self.handler.ajuster_solde(USER, 0, 0)
        self.assertTrue(resultat["created"])
        self.assertEqual(resultat["total"], 0)

    def test_delta_negatif_plafonne_a_zero(self):
        self.handler.ajuster_solde(USER, 100, 50)
        resultat = self.handler.ajuster_solde(USER, -150, -20)
        self.assertEqual(resultat, {"created": False, "clamped": True,
                                    "cash": 0, "bank": 30, "total": 30})

    def test_solde_negatif_preexistant_ramene_a_zero(self):
        contenu = self.handler._load_json()
        contenu["userdata"] = [{
            "user_id": anonymisation.pseudonyme(USER),
            "cash": -40, "bank": 10, "items": "none",
            "used_items": "none"}]
        self.handler.overwrite_json(contenu)
        resultat = self.handler.ajuster_solde(USER, 0, 5)
        self.assertTrue(resultat["clamped"])
        self.assertEqual((resultat["cash"], resultat["bank"]), (0, 15))

    def test_delta_invalide_refuse(self):
        for delta in ("100", 1.5, True, 10 ** 12 + 1):
            with self.assertRaises(ValueError):
                self.handler.ajuster_solde(USER, delta, 0)


class TestModifierItem(BaseBase):
    def setUp(self):
        super().setUp()
        contenu = self.handler._load_json()
        contenu["items"] = [{
            "name": "vip", "display_name": "VIP", "price": 1000,
            "description": "Ancien", "duration": 30,
            "amount_in_stock": 5, "max_amount": 2,
            "required_roles": ["none"], "given_roles": ["none"],
            "removed_roles": ["none"], "excluded_roles": ["none"],
            "maximum_balance": "none", "reply_message": "Merci",
            "expiration_date": "2999-01-01 00:00:00.000000",
            "item_img_url": "EMPTY", "vendeur": "none"}]
        contenu["userdata"] = [{
            "user_id": anonymisation.pseudonyme(USER), "cash": 0,
            "bank": 0, "items": [["vip", 1]], "used_items": "none"}]
        self.handler.overwrite_json(contenu)

    def test_modification_partielle(self):
        statut, item = self.handler.modifier_item("vip", {
            "display_name": "VIP doré", "price": 2500,
            "amount_in_stock": "unlimited",
            "given_roles": ["123456789012345678"],
            "vendeur": f"<@{USER}>"})
        self.assertEqual(statut, "success")
        self.assertEqual(item["display_name"], "VIP doré")
        self.assertEqual(item["price"], 2500)
        self.assertEqual(item["amount_in_stock"], "unlimited")
        self.assertEqual(item["description"], "Ancien")  # inchangé
        contenu = self.handler._load_json()
        # Inventaires des membres intacts.
        self.assertEqual(contenu["userdata"][0]["items"], [["vip", 1]])

    def test_duree_recalcule_expiration(self):
        statut, item = self.handler.modifier_item(
            "vip", {"duration": 10})
        self.assertEqual(statut, "success")
        self.assertNotEqual(item["expiration_date"],
                            "2999-01-01 00:00:00.000000")

    def test_erreurs_grand_public(self):
        self.assertEqual(
            self.handler.modifier_item("absent", {"price": 1}),
            ("error", "item_introuvable"))
        self.assertEqual(self.handler.modifier_item("vip", {}),
                         ("error", "aucun_changement"))
        for updates in ({"price": -1}, {"display_name": "  "},
                        {"amount_in_stock": -2},
                        {"given_roles": ["pas-un-role"]},
                        {"item_img_url": "http://exemple.fr/x.png"},
                        {"champ_inconnu": 1}):
            self.assertEqual(self.handler.modifier_item("vip", updates),
                             ("error", "valeur_invalide"), updates)
        # Rien n'a bougé après les refus.
        item = self.handler._load_json()["items"][0]
        self.assertEqual(item["price"], 1000)


class TestConfigSansSite(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._patches = [
            patch.object(g, "_PATH",
                         os.path.join(self.tmp.name, "guild_configs.json")),
            patch.object(g, "_LEGACY_PATH",
                         os.path.join(self.tmp.name, "absent.json")),
        ]
        for patcher in self._patches:
            patcher.start()

    def tearDown(self):
        for patcher in self._patches:
            patcher.stop()
        self.tmp.cleanup()

    def test_vider_role_salon_emoji(self):
        g.set_config(GUILD, role_gerant="Gérants", salon_annonces=111,
                     emoji_worked="✅")
        cfg = g.vider_champ(GUILD, "role_gerant")
        self.assertEqual(cfg["role_gerant"], "")
        self.assertEqual(cfg["salon_annonces"], "111")
        cfg = g.vider_champ(GUILD, "salon_annonces")
        self.assertEqual(cfg["salon_annonces"], "")
        cfg = g.vider_champ(GUILD, "emoji_worked")
        self.assertEqual(cfg["emoji_worked"], "")
        # Persisté : relu depuis le fichier, toujours vide.
        self.assertEqual(g.get_config(GUILD)["role_gerant"], "")

    def test_vider_ne_retombe_pas_sur_les_defauts_historiques(self):
        with patch.dict(os.environ, {"GUILD_ID": str(GUILD)}):
            g.set_config(GUILD, role_gerant="Gérants")
            cfg = g.vider_champ(GUILD, "role_gerant")
            self.assertEqual(cfg["role_gerant"], "")

    def test_vider_champ_inconnu_refuse(self):
        with self.assertRaises(ValueError):
            g.vider_champ(GUILD, "monnaie")

    def test_nom_serveur_personnalise_et_vider(self):
        cfg = g.set_config(GUILD, nom_serveur="  Mon   Royaume  ")
        self.assertEqual(cfg["nom_serveur"], "Mon Royaume")
        # Un autre réglage ne l'écrase pas.
        cfg = g.set_config(GUILD, modules={"crime": False})
        self.assertEqual(cfg["nom_serveur"], "Mon Royaume")
        cfg = g.vider_champ(GUILD, "nom_serveur")
        self.assertEqual(cfg["nom_serveur"], "")
        with self.assertRaises(ValueError):
            g.set_config(GUILD, nom_serveur="x" * 101)


class TestTextesEtI18n(unittest.TestCase):
    def _lire(self, *chemin):
        with open(os.path.join(RACINE, *chemin), encoding="utf-8") as f:
            return f.read()

    def test_commandes_declarees(self):
        main = self._lire("main.py")
        for extrait in ('name="libre"', 'name="solde-ajuster"',
                        'name="item-modifier"', 'name="vider"',
                        "nom_serveur: app_commands.Range[str, 1, 100]",
                        "pseudo_discord(membre)"):
            self.assertIn(extrait, main)
        # modules/langue n'écrasent plus le nom personnalisé.
        self.assertNotIn("nom_serveur=interaction.guild.name", main)

    def test_aucun_renvoi_dashboard_dans_les_textes_du_bot(self):
        for fichier in ("main.py", "announces.py", "presentation.py"):
            texte = self._lire(fichier)
            self.assertNotIn("dans le dashboard", texte, fichier)
            self.assertNotIn("onglet Présence", texte, fichier)

    def test_aide_staff_a_jour(self):
        lignes = [cmd for cmd, _desc in presentation.AIDE["staff"][2]]
        texte = " ".join(lignes)
        for extrait in ("solde-ajuster", "item-modifier",
                        "/annonce libre", "/config vider"):
            self.assertIn(extrait, texte)

    def test_i18n_13_langues_parite_et_nouvelles_cles(self):
        catalogues = {}
        for nom in sorted(os.listdir(os.path.join(RACINE, "locales"))):
            with open(os.path.join(RACINE, "locales", nom),
                      encoding="utf-8") as f:
                catalogues[nom] = json.load(f)
        self.assertEqual(len(catalogues), 13)
        reference = set(catalogues["fr.json"])
        for nom, catalogue in catalogues.items():
            self.assertEqual(set(catalogue), reference, nom)
            for cle in ("core.annonce_libre_ok", "core.solde_ajuste",
                        "core.item_modifie", "core.config_champ_vide"):
                self.assertIn(cle, catalogue, nom)
                self.assertTrue(catalogue[cle].strip(), (nom, cle))
            for cle, valeur in catalogue.items():
                if cle.startswith("cmd.") and isinstance(valeur, str):
                    self.assertLessEqual(len(valeur), 100, (nom, cle))

    def test_readme_gestion_sans_site(self):
        readme = self._lire("README.md")
        self.assertTrue("Gérer sans site" in readme
                        or "bot seul" in readme)
        self.assertIn("/annonce libre", readme)
        self.assertIn("solde-ajuster", readme)


class TestDistributionBotSeul(unittest.TestCase):
    def test_dashboard_absent_ne_bloque_pas_le_bot(self):
        # Distribution publique « bot seul » : sans dashboard.py,
        # l'import est protégé et l'état passe à « désactivé ».
        with open(os.path.join(RACINE, "main.py"),
                  encoding="utf-8") as fichier:
            source = fichier.read()
        self.assertIn("except ImportError:", source)
        self.assertIn('Distribution « bot seul »', source)

if __name__ == "__main__":
    unittest.main()
