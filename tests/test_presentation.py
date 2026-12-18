"""Tests de la présentation BoukiBot (sans token, sans connexion)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord

import presentation as p


class TestFormats(unittest.TestCase):
    def test_nombre(self):
        self.assertEqual(p.nombre(0), "0")
        self.assertEqual(p.nombre(999), "999")
        self.assertEqual(p.nombre(1234567), "1\u202f234\u202f567")
        self.assertEqual(p.nombre(-1234), "-1\u202f234")
        self.assertEqual(p.nombre(1234.6), "1\u202f235")

    def test_montant(self):
        self.assertIn("1\u202f234", p.montant(1234, symbole="B"))
        self.assertTrue(p.montant_signe(500, symbole="B").startswith("+500"))
        self.assertTrue(p.montant_signe(-500, symbole="B").startswith("−500"))
        self.assertTrue(p.montant_signe(0, symbole="B").startswith("0"))

    def test_duree(self):
        self.assertEqual(p.duree(45), "45 s")
        self.assertEqual(p.duree(180), "3 min")
        self.assertEqual(p.duree(7500), "2 h 05")
        self.assertEqual(p.duree(3600), "1 h")

    def test_usage(self):
        texte = p.usage("deposit <montant>", "+deposit <montant>",
                        "deposit montant:500")
        self.assertIn("`/deposit <montant>`", texte)
        self.assertIn("`+deposit <montant>`", texte)
        self.assertIn("Exemple", texte)


class TestRetouches(unittest.TestCase):
    def test_tutoiement(self):
        self.assertIn("Tu as déposé", p.retoucher_texte("Vous avez déposé"))
        self.assertIn("demande de l'aide",
                      p.retoucher_texte("demandez de l'aide au staff"))
        self.assertIn("Tu pourras travailler",
                      p.retoucher_texte("Vous pourrez travailler"))

    def test_montants_anglais(self):
        self.assertEqual(p.retoucher_texte("Solde : 1,234,567 Bouken"),
                         "Solde : 1\u202f234\u202f567 Bouken")

    def test_usage_slash(self):
        texte = p.retoucher_texte("Usage:\n`blackjack <amount or all>`")
        self.assertIn("Utilisation : `/blackjack <montant ou all>`", texte)

    def test_phrase_rp_intacte(self):
        phrase = "Tu casses, tu répares. RATIO !"
        self.assertEqual(p.retoucher_texte(phrase), phrase)


class TestFabrique(unittest.TestCase):
    def test_embed_categorie(self):
        embed = p.creer_embed("banque", titre="Ton solde",
                              description="Cash : 1,000")
        self.assertTrue(embed.title.startswith("🏦"))
        self.assertIn("1\u202f000", embed.description)
        # Vrai footer signé, horodatage natif, aucune ligne -#.
        self.assertNotIn("-#", embed.description)
        self.assertEqual(embed.footer.text,
                         "BoukiBot • Économie du serveur")
        self.assertIsNotNone(embed.timestamp)
        self.assertEqual(embed.color, p.CATEGORIES["banque"][0])

    def test_embed_erreur_avec_usage(self):
        embed = p.embed_erreur("Il manque le montant.",
                               p.usage("deposit <montant>"))
        self.assertIn("Il manque le montant.", embed.description)
        self.assertIn("/deposit", embed.description)
        self.assertEqual(embed.color, p.CATEGORIES["erreur"][0])

    def test_harmoniser_ancien_embed(self):
        embed = discord.Embed(
            description="Vous avez déposé 12,500 dans votre banque !",
            color=discord.Color.green())
        embed.add_field(name="**Cash**", value="1,234,567")
        embed.set_footer(text="BoukiBot | 18 décembre 2026 à 10:44")
        p.harmoniser(embed)
        self.assertIn("Tu as déposé 12\u202f500", embed.description)
        self.assertIn("1\u202f234\u202f567", embed.fields[0].value)
        self.assertNotIn("-#", embed.description)
        self.assertEqual(embed.footer.text,
                         "BoukiBot • Économie du serveur")
        self.assertIsNotNone(embed.timestamp)
        # La couleur d'origine est conservée sans catégorie imposée.
        self.assertEqual(embed.color, discord.Color.green())

    def test_harmoniser_footer_metier_conserve(self):
        embed = discord.Embed(description="Assistant")
        embed.set_footer(text="Taper ``cancel`` pour quitter")
        p.harmoniser(embed)
        self.assertIn("Tape ``cancel``", embed.footer.text)
        self.assertIn("BoukiBot • Économie du serveur",
                      embed.footer.text)
        self.assertNotIn("<t:", embed.footer.text)
        self.assertNotIn("-# BoukiBot", embed.description)

    def test_footer_pas_en_double_creer_puis_harmoniser(self):
        # Bug salon logs : creer_embed pose la signature, harmoniser la
        # rajoutait par-dessus.
        embed = p.creer_embed("succes", titre="En ligne")
        p.harmoniser(embed)
        self.assertNotIn("-#", embed.description or "")
        self.assertEqual(embed.footer.text.count("BoukiBot"), 1)
        self.assertEqual(
            embed.footer.text.count("Économie du serveur"), 1)
        self.assertIsNotNone(embed.timestamp)

    def test_footer_idempotent_et_empile(self):
        embed = discord.Embed(description="Test")
        embed.set_footer(
            text="BoukiBot • République du Boukistan • "
                 "18 décembre 2026 à 10:44\n"
                 "BoukiBot | 18 décembre 2026 à 10:44")
        p.harmoniser(embed)
        premier = (embed.description, embed.footer.text, embed.timestamp)
        p.harmoniser(embed)
        self.assertEqual(
            (embed.description, embed.footer.text, embed.timestamp),
            premier)
        self.assertEqual(embed.footer.text,
                         "BoukiBot • Économie du serveur")

    def test_footer_pagination_conservee(self):
        embed = discord.Embed(description="Classement")
        embed.set_footer(
            text="BoukiBot | 18 décembre 2026 à 10:44 | "
                 "Page 1/3  •  Votre place : 2nd")
        p.harmoniser(embed)
        self.assertIn("Page 1/3", embed.footer.text)
        self.assertIn("Votre place : 2nd", embed.footer.text)
        self.assertEqual(embed.footer.text.count("BoukiBot"), 1)
        self.assertNotIn("<t:", embed.footer.text)

    def test_footer_heure_paris(self):
        # 10:26 UTC = 11:26 Europe/Paris en décembre (bug salon logs).
        from datetime import datetime, timezone
        texte = p.date_fr(datetime(2026, 12, 18, 10, 26,
                                   tzinfo=timezone.utc))
        self.assertEqual(texte, "18 décembre 2026 à 11:26")

    def test_embed_demarrage_une_seule_signature(self):
        # Reproduit l'embed « BoukiBot est en ligne ! » du salon logs :
        # creer_embed puis harmoniser, une seule signature au final.
        embed = p.creer_embed(
            "succes", titre="🎉 BoukiBot est en ligne !",
            description="La République du Boukistan peut reprendre "
                        "ses affaires.", miniature=True)
        embed.add_field(name="Statut", value="🟢 En ligne")
        p.harmoniser(embed)
        # Embed à champs : rien au-dessus des champs, signature en
        # vrai footer, date en horodatage natif.
        self.assertNotIn("-#", embed.description)
        self.assertEqual(embed.footer.text,
                         "BoukiBot • Économie du serveur")
        self.assertIsNotNone(embed.timestamp)

    def test_log_demarrage_sobre(self):
        embed = p.embed_log_demarrage(18, 3, "abcdef123456")
        self.assertEqual(embed.title, "🟢 BoukiBot en ligne")
        self.assertEqual(
            embed.description,
            "18 commandes • 3 serveurs • `abcdef1`")
        self.assertEqual(embed.fields, [])
        self.assertIsNone(embed.thumbnail.url)
        self.assertEqual(embed.footer.text,
                         "BoukiBot • Économie du serveur")
        self.assertIsNotNone(embed.timestamp)
        sans_commit = p.embed_log_demarrage(18, 1)
        self.assertTrue(sans_commit.description.endswith("1 serveur"))

    def test_log_demarrage_debug_sans_doublon(self):
        # Retour Bryan : chaque info une seule fois. Pas d'uptime en
        # plus du « En ligne depuis » relatif, pas de champ Serveurs
        # (déjà en description), pas de Version (commit déjà en
        # description), état une seule fois, une page debug fusionnée.
        from datetime import datetime, timezone
        debug = {
            "serveurs": 3, "membres": 1234, "salons": 56,
            "shards": [{"id": 0, "latence_ms": 31, "connecte": True},
                       {"id": 1, "latence_ms": None,
                        "connecte": False}],
            "nb_shards": 2, "shards_connectes": 1,
            "etat": "partiellement en ligne", "uptime_secondes": 3725,
            "demarre_utc": datetime(2026, 12, 18, 10, 26,
                                    tzinfo=timezone.utc),
            "commit": "abcdef1", "mode": "rp", "python": "3.11.9",
            "discord_py": "2.5.2", "memoire_mo": 128,
            "dashboard": "actif", "site": "boukibot.example.com",
            "admin": "admin-boukibot.example.com", "pid": 42,
            "plateforme": "Linux x86_64", "intents_membres": True,
            "intents_messages": True, "utilisateurs_cache": 99,
        }
        pages = p.pages_log_demarrage(19, 3, "abcdef123456",
                                      debug=debug)
        self.assertEqual(len(pages), 2)
        resume, debug_page = pages
        self.assertEqual(
            resume.description,
            "19 commandes • 3 serveurs • `abcdef1`")
        champs = {f.name: f.value for f in resume.fields}
        self.assertEqual(list(champs), ["État", "En ligne depuis"])
        self.assertEqual(champs["État"], "partiellement en ligne")
        # Un seul rendu du démarrage : relatif natif, rien d'autre.
        self.assertRegex(champs["En ligne depuis"],
                         r"^<t:\d+:R>$")
        self.assertEqual(debug_page.title, "🛠️ Debug")
        champs_debug = {f.name: f.value for f in debug_page.fields}
        self.assertEqual(
            list(champs_debug),
            ["Latence", "Dashboard", "Mémoire", "Mode", "Python",
             "discord.py"])
        self.assertEqual(champs_debug["Latence"],
                         "Shard 0 : 31 ms\n"
                         "Shard 1 : — (déconnecté)")
        self.assertEqual(champs_debug["Dashboard"], "actif")
        self.assertEqual(champs_debug["Mémoire"], "128 Mo")
        self.assertEqual(champs_debug["Mode"], "rp")
        self.assertEqual(champs_debug["Python"], "3.11.9")
        self.assertEqual(champs_debug["discord.py"], "2.5.2")
        # Rien de peu utile ni en double dans tout le message.
        tout = "\n".join(
            [page.title or "" for page in pages]
            + [page.description or "" for page in pages]
            + [f"{f.name} {f.value}" for page in pages
               for f in page.fields])
        for absent in ("Uptime", "Membres", "Salons", "Version",
                       "Sites", "PID", "Plateforme", "Intents",
                       "Cache", "boukibot.example.com", "(connecté)"):
            self.assertNotIn(absent, tout)
        self.assertEqual(tout.count("abcdef1"), 1)
        self.assertEqual(tout.count("partiellement en ligne"), 1)
        for index, page in enumerate(pages, start=1):
            # Footer unique de pagination, sans signature ni date.
            self.assertEqual(page.footer.text, f"Page {index}/2")
            self.assertNotIn("<t:", page.footer.text)
            self.assertIsNotNone(page.timestamp)
        # Boutons de navigation et timeout.
        vue = p.VuePagesLog(pages)
        self.assertEqual(vue.timeout, 300)
        self.assertTrue(vue.precedent.disabled)
        self.assertFalse(vue.suivant.disabled)

    def test_log_demarrage_en_ligne_sans_etat(self):
        # État « en ligne » : déjà dit par le titre, pas de champ.
        # Un seul shard connecté : latence seule, sans id ni mention.
        from datetime import datetime, timezone
        debug = {"etat": "en ligne",
                 "demarre_utc": datetime(2026, 12, 18, 10, 26,
                                         tzinfo=timezone.utc),
                 "shards": [{"id": 0, "latence_ms": 31,
                             "connecte": True}],
                 "dashboard": "actif"}
        resume, debug_page = p.pages_log_demarrage(19, 1, debug=debug)
        self.assertEqual([f.name for f in resume.fields],
                         ["En ligne depuis"])
        champs = {f.name: f.value for f in debug_page.fields}
        self.assertEqual(champs["Latence"], "31 ms")

    def test_timestamp_discord_helper(self):
        from datetime import datetime, timezone
        moment = datetime(2026, 12, 18, 10, 26, tzinfo=timezone.utc)
        self.assertEqual(p.timestamp_discord(moment, "f"),
                         f"<t:{int(moment.timestamp())}:f>")
        self.assertTrue(p.timestamp_dans(3600).endswith(":R>"))
        self.assertTrue(p.timestamp_discord(style="nimporte")
                        .endswith(":f>"))

    def test_aucun_timestamp_footer_titre_auteur(self):
        embed = discord.Embed(title="Titre <t:1234567890:f>",
                              description="Corps")
        embed.set_author(name="Auteur <t:1234567890:R>")
        embed.set_footer(text="Info <t:1234567890:f>")
        p.harmoniser(embed)
        self.assertNotIn("<t:", embed.title)
        self.assertNotIn("<t:", embed.author.name)
        self.assertNotIn("<t:", embed.footer.text or "")

    def test_sans_description_et_description_longue(self):
        embed = discord.Embed(title="Sans description")
        embed.add_field(name="Champ", value="Valeur")
        p.harmoniser(embed)
        self.assertIsNone(embed.description)
        self.assertEqual(embed.footer.text,
                         "BoukiBot • Économie du serveur")
        self.assertIsNotNone(embed.timestamp)
        long = discord.Embed(description="x" * 4090)
        p.harmoniser(long)
        self.assertNotIn("-# BoukiBot", long.description)
        self.assertIsNotNone(long.timestamp)
        self.assertIn("BoukiBot", long.footer.text)

    def test_ancienne_ligne_signature_retiree(self):
        embed = discord.Embed(
            description="Corps\n\n-# BoukiBot • République du "
                        "Boukistan • <t:1234567890:f>")
        p.harmoniser(embed)
        self.assertEqual(embed.description, "Corps")
        self.assertEqual(embed.footer.text,
                         "BoukiBot • Économie du serveur")


if __name__ == "__main__":
    unittest.main()


class TestAide(unittest.TestCase):
    def tearDown(self):
        p.set_contexte_serveur({"mode": "rp"})

    def test_vue_ensemble_generique(self):
        embed = p.embed_aide(cfg={"mode": "rp"})
        self.assertIn("Bienvenue", embed.title)
        self.assertNotIn("Boukistan", embed.title)
        self.assertEqual(len(embed.fields), len(p.AIDE))

    def test_categories(self):
        for cle in p.AIDE:
            embed = p.embed_aide(cle, cfg={"mode": "rp"})
            self.assertLess(len(embed.fields[0].value), 1024)
            self.assertIn("/", embed.fields[0].value)

    def test_modules_desactives_masques(self):
        cfg = {"mode": "generique",
               "modules": {"crime": False, "jeux": False, "boutique": True,
                           "salaires": False, "posts": False}}
        embed = p.embed_aide(cfg=cfg, nom_serveur="Serveur Test")
        noms = [f.name for f in embed.fields]
        self.assertNotIn("🕶️ Crime et mafia", noms)
        self.assertNotIn("🎲 Jeux", noms)
        self.assertIn("Serveur Test", embed.title)
        travail = p.embed_aide("travail", cfg=cfg, nom_serveur="Serveur Test")
        self.assertNotIn("/salaire", travail.fields[0].value)


class TestModeGenerique(unittest.TestCase):
    def tearDown(self):
        p.set_contexte_serveur({"mode": "rp"})

    def test_footer_et_phrases_preservees(self):
        p.set_contexte_serveur(
            {"mode": "generique", "nom_serveur": "Serveur Test",
             "nom_monnaie": "Pièce", "monnaie": "🪙"})
        embed = p.creer_embed(
            "banque", titre="Solde",
            description="Citoyens du Boukistan, vos Boukens et 5 Bouken "
                        "<:Bouken:123> pour la République")
        self.assertEqual(embed.footer.text, "BoukiBot • Serveur Test")
        self.assertNotIn("-#", embed.description)
        # Phrases existantes préservées telles quelles, jamais
        # neutralisées, même en générique.
        self.assertIn("Citoyens du Boukistan", embed.description)
        self.assertIn("Pièces", embed.description)
        self.assertIn("5 Pièce", embed.description)
        self.assertIn("<:Bouken:123>", embed.description)

    def test_ancien_mode_rp_devient_generique(self):
        p.set_contexte_serveur({"mode": "rp"})
        embed = p.creer_embed(
            "banque", titre="Solde",
            description="Citoyens du Boukistan, vos Boukens")
        self.assertEqual(embed.footer.text,
                         "BoukiBot • Économie du serveur")
        self.assertNotIn("-#", embed.description)
        self.assertIn("Boukistan", embed.description)


class TestPresence(unittest.TestCase):
    def test_textes_generiques(self):
        textes = p.textes_presence(3)
        self.assertGreaterEqual(len(textes), 5)
        for type_activite, texte in textes:
            self.assertIn(type_activite,
                          ("playing", "watching", "listening", "competing"))
            self.assertNotIn("Boukistan", texte)
        self.assertTrue(any("3 serveurs" in t for _, t in textes))
        self.assertTrue(any("/help" in t for _, t in textes))
