"""Initiatives : copier commande, latence 24 h, icône bot dynamique."""
import json
import os
import tempfile
import time
import unittest

import dashboard
import presentation
import statut


class FauxShard:
    def __init__(self, latence):
        self.latency = latence

    def is_closed(self):
        return False


class FauxBot:
    def __init__(self, latences=(0.05, 0.07)):
        self.shards = {i: FauxShard(v) for i, v in enumerate(latences)}
        self.guilds = []

    def is_ready(self):
        return True


class TestCopierCommande(unittest.TestCase):
    def test_boutons_copier_page_publique(self):
        page = dashboard._page_publique_html(
            "BoukiBot", "", "https://example.com/invite",
            "https://example.com/admin", "fr")
        self.assertIn('data-copier="/banque solde"', page)
        self.assertIn('class="bouton-copier"', page)
        self.assertIn("Copier la commande", page)
        self.assertIn('id="copie-retour"', page)
        self.assertIn("navigator.clipboard.writeText",
                      dashboard._JS_PUBLIC)


class TestLatence24h(unittest.TestCase):
    def test_enregistrement_purge_et_resume(self):
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "latence.json")
            maintenant = time.time()
            vieux = {"t": maintenant - 25 * 3600, "ms": 999}
            with open(chemin, "w", encoding="utf-8") as f:
                json.dump([vieux], f)
            point = statut.enregistrer_echantillon(
                FauxBot(), maintenant=maintenant, chemin=chemin)
            self.assertEqual(point["ms"], 60)
            points = statut.lire_historique(maintenant, chemin)
            self.assertEqual(len(points), 1)  # le vieux point est purgé
            statut.enregistrer_echantillon(
                FauxBot((0.1,)), maintenant=maintenant + 300,
                chemin=chemin)
            points = statut.lire_historique(maintenant + 300, chemin)
            resume = statut.resume_historique(points)
            self.assertEqual((resume["min"], resume["max"]), (60, 100))

    def test_graphique_svg_et_etat_vide(self):
        vide = dashboard._graphique_latence_html([], "fr")
        self.assertIn("Mesures en cours de collecte.", vide)
        maintenant = time.time()
        points = [{"t": maintenant - 3600, "ms": 50},
                  {"t": maintenant, "ms": 80}]
        svg = dashboard._graphique_latence_html(points, "fr")
        self.assertIn("<svg", svg)
        self.assertIn("<polyline", svg)
        self.assertIn("Min 50 · Moy. 65 · Max 80 ms", svg)


class TestIconeBot(unittest.TestCase):
    def tearDown(self):
        presentation._icone_bot_dynamique = ""

    def test_icone_dynamique_cdn_uniquement(self):
        presentation.definir_icone_bot(
            "https://media.discordapp.net/attachments/x/y.png")
        self.assertIsNone(presentation.icone_bot())
        presentation.definir_icone_bot(
            "https://cdn.discordapp.com/avatars/1/abc.png?size=128")
        self.assertIn("size=128", presentation.icone_bot())
        embed = presentation.creer_embed(titre="Test", miniature=True)
        self.assertIn("cdn.discordapp.com", embed.footer.icon_url)
        self.assertIn("cdn.discordapp.com", embed.thumbnail.url)


if __name__ == "__main__":
    unittest.main()
