"""Internationalisation : moteur i18n, config langue, présentation,
Translator slash. Catalogues factices injectés : aucun test ne dépend
du contenu réel de locales/ (en cours de traduction en parallèle).
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord
from discord import app_commands

import guild_config as g
import i18n
import presentation as p
import statut

CATALOGUES = {
    "fr": {
        "core.salut": "Salut {nom}",
        "core.objets": {"one": "{count} objet", "other": "{count} objets"},
        "core.seulement_fr": "Seulement en français",
    },
    "en": {
        "core.salut": "Hello {nom}",
        "core.objets": {"one": "{count} item", "other": "{count} items"},
        "phrase.Bienvenue !": "Welcome!",
        "phrase.Tu as gagné {montant} Bouken.": "You won {montant} Bouken.",
        "phrase.République du Boukistan": "Republic of Boukistan",
        "phrase.Économie du serveur": "Server economy",
        "phrase.Commandes": "Commands",
        "phrase.💰 Économie et banque": "💰 Economy and banking",
        "phrase.ton solde : cash, banque et total":
            "your balance: cash, bank and total",
        "cmd.🏓 Latence du bot": "🏓 Bot latency",
        "cmd.Trop long": "x" * 101,
    },
    "ru": {
        "core.objets": {"one": "{count} предмет", "few": "{count} предмета",
                        "many": "{count} предметов",
                        "other": "{count} предмета"},
    },
    "ar": {
        "core.objets": {"zero": "لا شيء", "one": "واحد", "two": "اثنان",
                        "few": "{count} قليلة", "many": "{count} كثيرة",
                        "other": "{count} أخرى"},
    },
    "ja": {"core.objets": {"other": "{count} 個"}},
    "de": {},
}


class BaseCatalogues(unittest.TestCase):
    def setUp(self):
        self._cache = dict(i18n._cache)
        self._motifs = dict(i18n._motifs_cache)
        i18n._cache.clear()
        i18n._cache.update({k: dict(v) for k, v in CATALOGUES.items()})
        i18n._motifs_cache.clear()
        p.set_contexte_serveur({"mode": "rp"})

    def tearDown(self):
        i18n._cache.clear()
        i18n._cache.update(self._cache)
        i18n._motifs_cache.clear()
        i18n._motifs_cache.update(self._motifs)
        p.set_contexte_serveur({"mode": "rp"})


class TestMoteur(BaseCatalogues):
    def test_traduire_et_repli_fr(self):
        self.assertEqual(i18n.traduire("core.salut", "en", nom="Ada"),
                         "Hello Ada")
        # Clé absente en allemand : repli français, jamais la clé brute.
        self.assertEqual(i18n.traduire("core.seulement_fr", "de"),
                         "Seulement en français")
        self.assertEqual(i18n.traduire("core.absente", "en"), "core.absente")
        # Variable manquante : placeholder conservé, pas d'exception.
        self.assertEqual(i18n.traduire("core.salut", "en"), "Hello {nom}")

    def test_pluriels(self):
        self.assertEqual(i18n.traduire("core.objets", "fr", count=0),
                         "0 objet")
        self.assertEqual(i18n.traduire("core.objets", "fr", count=2),
                         "2 objets")
        self.assertEqual(i18n.traduire("core.objets", "en", count=1),
                         "1 item")
        self.assertEqual(i18n.traduire("core.objets", "ru", count=1),
                         "1 предмет")
        self.assertEqual(i18n.traduire("core.objets", "ru", count=3),
                         "3 предмета")
        self.assertEqual(i18n.traduire("core.objets", "ru", count=5),
                         "5 предметов")
        self.assertEqual(i18n.traduire("core.objets", "ar", count=0), "لا شيء")
        self.assertEqual(i18n.traduire("core.objets", "ar", count=2), "اثنان")
        self.assertEqual(i18n.traduire("core.objets", "ja", count=1), "1 個")

    def test_traduire_texte_exact_motif_repli(self):
        self.assertEqual(i18n.traduire_texte("Bienvenue !", "en"),
                         "Welcome!")
        self.assertEqual(
            i18n.traduire_texte("Tu as gagné 500 Bouken.", "en"),
            "You won 500 Bouken.")
        # Phrase RP de la base sans traduction : texte d'origine gardé.
        phrase_rp = "Tu casses, tu répares. RATIO !"
        self.assertEqual(i18n.traduire_texte(phrase_rp, "en"), phrase_rp)
        self.assertEqual(i18n.traduire_texte("Bienvenue !", "fr"),
                         "Bienvenue !")

    def test_normaliser_et_priorite(self):
        self.assertEqual(i18n.normaliser_langue("en-US"), "en")
        self.assertEqual(i18n.normaliser_langue("pt_BR"), "pt")
        self.assertEqual(i18n.normaliser_langue("xx"), "fr")
        self.assertEqual(i18n.normaliser_langue(None), "fr")
        # Serveur > locale utilisateur > français.
        self.assertEqual(
            i18n.langue_serveur({"langue": "de"}, "en-US"), "de")
        self.assertEqual(i18n.langue_serveur({"langue": ""}, "en-US"), "en")
        self.assertEqual(i18n.langue_serveur({"langue": ""}, None), "fr")
        self.assertEqual(i18n.langue_serveur({"langue": "xx"}, "es-ES"), "es")
        self.assertEqual(len(i18n.LANGUES), 13)


class TestConfigLangue(unittest.TestCase):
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

    def test_defaut_auto_et_reglage(self):
        self.assertEqual(g.get_config(42)["langue"], "")
        self.assertEqual(g.set_config(42, langue="en")["langue"], "en")
        self.assertEqual(g.get_config(42)["langue"], "en")
        # Locale Discord acceptée et normalisée, auto = retour au défaut.
        self.assertEqual(g.set_config(42, langue="pt-BR")["langue"], "pt")
        self.assertEqual(g.set_config(42, langue="auto")["langue"], "")
        self.assertEqual(g.set_config(42, langue="ar")["langue"], "ar")
        self.assertEqual(g.set_config(42, langue="")["langue"], "")

    def test_langue_invalide_refusee(self):
        with self.assertRaises(ValueError):
            g.set_config(42, langue="xx")
        with self.assertRaises(ValueError):
            g.set_config(42, langue=123)
        self.assertEqual(g.valider_langue("en-US"), ("en", None))
        self.assertEqual(g.valider_langue("auto"), ("", None))
        self.assertIsNotNone(g.valider_langue("klingon")[1])

    def test_valeur_stockee_invalide_retombe_en_auto(self):
        with open(g._PATH, "w", encoding="utf-8") as f:
            json.dump({"42": {"langue": "klingon"}}, f)
        self.assertEqual(g.get_config(42)["langue"], "")


class TestPresentation(BaseCatalogues):
    def test_contexte_priorite_langue(self):
        p.set_contexte_serveur({"mode": "rp", "langue": "de"},
                               locale="en-US")
        self.assertEqual(p.langue_contexte(), "de")
        p.set_contexte_serveur({"mode": "rp", "langue": ""}, locale="en-US")
        self.assertEqual(p.langue_contexte(), "en")
        p.set_contexte_serveur({"mode": "rp"})
        self.assertEqual(p.langue_contexte(), "fr")

    def test_creer_embed_traduit(self):
        p.set_contexte_serveur({"mode": "rp", "langue": "en"})
        embed = p.creer_embed(
            "info", titre="Bienvenue !",
            description="Tu as gagné 500 Bouken.",
            footer_extra="Commandes")
        self.assertIn("Welcome!", embed.title)
        self.assertEqual(embed.description, "You won 500 Bouken.")
        self.assertIn("Server economy", embed.footer.text)
        self.assertIn("Commands", embed.footer.text)

    def test_harmoniser_traduit_et_idempotent(self):
        p.set_contexte_serveur({"mode": "rp", "langue": "en"})
        embed = discord.Embed(title="Bienvenue !",
                              description="Tu as gagné 500 Bouken.")
        embed.add_field(name="Commandes",
                        value="Tu as gagné 500 Bouken.")
        embed.set_footer(
            text="BoukiBot • République du Boukistan • Page 1/2")
        p.harmoniser(embed)
        self.assertEqual(embed.title, "Welcome!")
        self.assertEqual(embed.fields[0].name, "Commands")
        self.assertEqual(embed.fields[0].value, "You won 500 Bouken.")
        footer = embed.footer.text
        self.assertIn("Server economy", footer)
        self.assertIn("Page 1/2", footer)
        p.harmoniser(embed)
        self.assertEqual(embed.footer.text, footer)

    def test_repli_francais_sans_traduction(self):
        p.set_contexte_serveur({"mode": "rp", "langue": "en"})
        embed = p.creer_embed("info", description="Vous avez déposé.")
        self.assertIn("Tu as déposé", embed.description)

    def test_nombres_et_durees(self):
        self.assertEqual(p.nombre(1234567, langue="fr"), "1 234 567")
        self.assertEqual(p.nombre(1234567, langue="en"), "1,234,567")
        self.assertEqual(p.nombre(1234567, langue="de"), "1.234.567")
        p.set_contexte_serveur({"mode": "rp", "langue": "en"})
        self.assertEqual(p.nombre(1234), "1,234")
        self.assertEqual(p.duree(7500, langue="fr"), "2 h 05")
        self.assertEqual(p.duree(7500, langue="ru"), "2 ч 05")
        self.assertEqual(statut.formater_duree(2 * 86400 + 4 * 3600),
                         "2 j 4 h")
        self.assertEqual(
            statut.formater_duree(2 * 86400 + 4 * 3600, "en"), "2 d 4 h")

    def test_texte_localise_core_puis_phrase(self):
        p.set_contexte_serveur({"mode": "rp", "langue": "en"})
        self.assertEqual(
            p.texte_localise("Salut {nom}", cle="core.salut", nom="Ada"),
            "Hello Ada")
        self.assertEqual(p.texte_localise("Bienvenue !"), "Welcome!")
        self.assertEqual(
            p.texte_localise("Tu as gagné {montant} Bouken.", montant=500),
            "You won 500 Bouken.")

    def test_aide_traduite(self):
        embed = p.embed_aide(cfg={"mode": "rp", "langue": "en"})
        noms = [champ.name for champ in embed.fields]
        self.assertIn("💰 Economy and banking", noms)
        categorie = p.embed_aide("economie",
                                 cfg={"mode": "rp", "langue": "en"})
        self.assertIn("your balance", categorie.fields[0].value)
        # L'entrée /config langue est dans l'aide staff (découpée en
        # plusieurs champs si elle dépasse la limite Discord).
        staff = p.embed_aide("staff", cfg={"mode": "rp"})
        self.assertIn("/config langue",
                      "\n".join(champ.value for champ in staff.fields))


class TestTranslator(BaseCatalogues):
    def traduire(self, texte, locale, lieu):
        contexte = app_commands.TranslationContext(
            location=lieu, data=None)
        return asyncio.run(p.TraducteurCommandes().translate(
            app_commands.locale_str(texte), locale, contexte))

    def test_descriptions_traduites(self):
        lieu = app_commands.TranslationContextLocation.command_description
        self.assertEqual(
            self.traduire("🏓 Latence du bot",
                          discord.Locale.american_english, lieu),
            "🏓 Bot latency")
        # Absente du catalogue : None, Discord sert le français.
        self.assertIsNone(self.traduire(
            "Description inconnue", discord.Locale.american_english, lieu))
        # Français : défaut, pas de localisation.
        self.assertIsNone(self.traduire(
            "🏓 Latence du bot", discord.Locale.french, lieu))
        # Plus de 100 caractères : ignorée (limite Discord).
        self.assertIsNone(self.traduire(
            "Trop long", discord.Locale.american_english, lieu))

    def test_noms_non_traduits(self):
        for lieu in (
                app_commands.TranslationContextLocation.command_name,
                app_commands.TranslationContextLocation.group_name,
                app_commands.TranslationContextLocation.parameter_name):
            self.assertIsNone(self.traduire(
                "🏓 Latence du bot", discord.Locale.american_english, lieu))


if __name__ == "__main__":
    unittest.main()
