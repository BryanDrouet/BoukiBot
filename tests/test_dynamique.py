"""Monnaie dynamique par serveur et présence personnalisée."""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import guild_config as g
import presence_config as pc
import presentation as p


class TestValidationMonnaie(unittest.TestCase):
    def test_nom_emoji_pluriel(self):
        updates, erreur = g.valider_monnaie(
            nom="Pièce", emoji="🪙", pluriel="Pièces d'or")
        self.assertIsNone(erreur)
        self.assertEqual(updates["nom_monnaie"], "Pièce")
        self.assertEqual(updates["monnaie"], "🪙")
        self.assertEqual(updates["nom_monnaie_pluriel"], "Pièces d'or")

    def test_emoji_personnalise(self):
        for emoji in ("<:Piece:123456789012345678>",
                      "<a:Piece:123456789012345678>", "💎", "🏦"):
            updates, erreur = g.valider_monnaie(emoji=emoji)
            self.assertIsNone(erreur, emoji)
            self.assertEqual(updates["monnaie"], emoji)

    def test_refus(self):
        for kwargs in ({"nom": ""}, {"nom": "x" * 31},
                       {"nom": "<@123>"}, {"emoji": "or"},
                       {"emoji": "<:Piece:abc>"}, {"emoji": "€"},
                       {"pluriel": "x" * 31}, {}):
            updates, erreur = g.valider_monnaie(**kwargs)
            self.assertIsNone(updates, kwargs)
            self.assertIsNotNone(erreur, kwargs)

    def test_pluriel_auto_et_configure(self):
        self.assertEqual(g.pluriel_monnaie({"nom_monnaie": "Crédit"}),
                         "Crédits")
        self.assertEqual(g.pluriel_monnaie({"nom_monnaie": "Francs"}),
                         "Francs")
        self.assertEqual(g.pluriel_monnaie(
            {"nom_monnaie": "Franc",
             "nom_monnaie_pluriel": "Francs suisses"}), "Francs suisses")
        updates, erreur = g.valider_monnaie(pluriel="")
        self.assertIsNone(erreur)
        self.assertEqual(updates["nom_monnaie_pluriel"], "")


class TestMonnaieDansLesMessages(unittest.TestCase):
    def tearDown(self):
        p.set_contexte_serveur({"mode": "rp"})

    def test_remplacement_tous_modes(self):
        # Même en mode RP, une monnaie configurée remplace Bouken partout.
        p.set_contexte_serveur({
            "mode": "rp", "nom_monnaie": "Pièce",
            "nom_monnaie_pluriel": "Pièces d'or", "monnaie": "🪙"})
        texte = p.retoucher_texte(
            "1,234 Boukens, 1 Bouken <:Bouken:123456789012345678>")
        self.assertIn("Pièces d'or", texte)
        self.assertIn("1 Pièce", texte)
        self.assertIn("🪙", texte)
        self.assertNotIn("Bouken", texte)

    def test_defaut_boukistan_inchange(self):
        p.set_contexte_serveur({"mode": "rp"})
        self.assertEqual(p.retoucher_texte("100 Boukens"), "100 Boukens")
        self.assertEqual(p.montant_signe(1), "+1 Bouken")
        self.assertEqual(p.montant_signe(2500), "+2\u202f500 Boukens")

    def test_montant_signe_personnalise(self):
        p.set_contexte_serveur({
            "mode": "generique", "nom_monnaie": "Crédit",
            "monnaie": "💎"})
        self.assertEqual(p.montant_signe(1), "+1 Crédit")
        self.assertEqual(p.montant_signe(-3), "−3 Crédits")
        self.assertEqual(p.montant(42), "💎 42")

    def test_handler_base_dynamique(self):
        import database
        database.set_current_currency({
            "nom_monnaie": "Pièce", "nom_monnaie_pluriel": "Pièces",
            "monnaie": "🪙"})
        try:
            handler = database.pythonboat_database_handler.__new__(
                database.pythonboat_database_handler)
            handler._currency_symbol_override = None
            self.assertEqual(handler.currency_symbol, "🪙")
            self.assertEqual(handler.currency_name, "Pièce")
            self.assertEqual(handler.currency_plural, "Pièces")
        finally:
            database.set_current_currency({})


class TestPresencePersonnalisee(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._path = patch.object(
            pc, "_PATH", os.path.join(self.tmp.name, "presence.json"))
        self._path.start()

    def tearDown(self):
        self._path.stop()
        self.tmp.cleanup()

    def test_validation(self):
        textes, erreur = pc.valider_textes([
            {"type": "watching", "texte": "les {monnaie} de {serveurs}"},
            "compter les pièces"])
        self.assertIsNone(erreur)
        self.assertEqual(textes[1]["type"], "playing")
        for invalide in ([{"type": "streaming", "texte": "x"}],
                         [{"texte": ""}], [{"texte": "x" * 129}],
                         [{"texte": "{serveur}"}], [{"texte": "{oups"}],
                         ["x"] * 13, "pas une liste"):
            textes, erreur = pc.valider_textes(invalide)
            self.assertIsNone(textes, invalide)
            self.assertIsNotNone(erreur, invalide)

    def test_stockage_et_reset(self):
        self.assertEqual(pc.charger_textes(), [])
        pc.enregistrer_textes([{"type": "playing", "texte": "/help"}])
        self.assertEqual(pc.charger_textes(),
                         [{"type": "playing", "texte": "/help"}])
        pc.enregistrer_textes([])
        self.assertEqual(pc.charger_textes(), [])
        with self.assertRaises(ValueError):
            pc.enregistrer_textes([{"texte": "{inconnu}"}])

    def test_rendu_placeholders_et_defaut(self):
        rendus = p.textes_presence(
            3, personnalises=[{"type": "watching",
                               "texte": "les {monnaie} de {serveurs}"}],
            monnaie_nom="Pièces")
        self.assertEqual(rendus,
                         [("watching", "les Pièces de 3 serveurs")])
        defaut = p.textes_presence(1)
        self.assertTrue(any("/help" in texte for _t, texte in defaut))

    def test_serveur_historique_seul(self):
        with patch.dict(os.environ, {"GUILD_ID": "111"}):
            self.assertTrue(pc.est_serveur_historique(111))
            self.assertTrue(pc.est_serveur_historique("111"))
            self.assertFalse(pc.est_serveur_historique(222))
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(pc.est_serveur_historique(111))


class TestDashboardDynamique(unittest.TestCase):
    def test_valider_config_monnaie_complete(self):
        import dashboard as d
        updates, erreur = d.valider_config({
            "nom_monnaie": "Pièce", "nom_monnaie_pluriel": "Pièces",
            "monnaie": "<:Piece:123456789012345678>",
            "role_banque": "Banque", "role_jos": "JOs",
            "salon_logs": "123456789012345678",
            "emoji_worked": "✅", "emoji_error": "⛔"})
        self.assertIsNone(erreur)
        self.assertEqual(updates["salon_logs"], 123456789012345678)
        for invalide in ({"monnaie": "or"}, {"nom_monnaie": "x" * 31},
                         {"salon_logs": "abc"}, {"emoji_error": "non"}):
            updates, erreur = d.valider_config(invalide)
            self.assertIsNone(updates, invalide)
            self.assertIsNotNone(erreur, invalide)


if __name__ == "__main__":
    unittest.main()
