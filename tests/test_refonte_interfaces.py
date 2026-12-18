"""Refonte interfaces : public/statut/légal alignés dashboard."""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


def _pages():
    etat = {"etat": "en ligne", "shards": [], "commit": "",
            "verifie_utc": datetime.datetime.now(datetime.timezone.utc),
            "serveurs": 2, "shards_connectes": 1, "nb_shards": 1,
            "uptime_secondes": 60}
    return {
        "public": d._page_publique_html("BoukiBot", "", "https://x",
                                        "https://y"),
        "statut": d._page_statut_html("BoukiBot", "", etat, "https://y"),
        "legal": d._page_legale_html("Titre", "<p>x</p>", "BoukiBot",
                                     chemin="/confidentialite"),
    }


class TestRefonteInterfaces(unittest.TestCase):
    def test_entete_simple_sans_burger(self):
        # Plus de burger ni de navigation par ancres : marque à
        # gauche, bouton « Connexion » à
        # droite sur public/statut, marque seule sur légal (retour
        # accueil, liens légaux dans le bouton info).
        pages = _pages()
        for nom, page in pages.items():
            self.assertNotIn('class="menu-burger"', page, nom)
            entete = page[page.index('<header class="barre">'):
                          page.index("</header>")]
            self.assertNotIn("<nav", entete, nom)
        for nom in ("public", "statut"):
            page = pages[nom]
            entete = page[page.index('<header class="barre">'):
                          page.index("</header>")]
            self.assertIn('class="bouton secondaire bouton-gerants"',
                          entete, nom)
            self.assertIn("Connexion", entete, nom)
            self.assertNotIn("Espace gérants", page, nom)
            # Jamais rouge/danger sur ce bouton accueillant.
            self.assertNotIn("rouge", entete, nom)
            self.assertNotIn("danger", entete, nom)
            self.assertNotIn('href="#fonctionnalites"', page, nom)
            self.assertNotIn('href="#commandes"', page, nom)
            self.assertNotIn('href="#panel"', page, nom)
        self.assertNotIn("menu-burger", d._CSS_BASE)
        self.assertNotIn("lien-admin", d._CSS_PUBLIC)
        self.assertIn(".barre .bouton-gerants { margin-left:auto;",
                      d._CSS_PUBLIC)
        self.assertIn("border-color:var(--bord-vert);",
                      d._CSS_PUBLIC)

    def test_langue_automatique_sans_selecteur(self):
        # Public/statut/légal : pas de sélecteur, langue automatique.
        for nom, page in _pages().items():
            self.assertNotIn("selecteur-langue", page, nom)
        # ?lang= explicite : porté par les liens internes.
        page = d._page_publique_html("BoukiBot", "", "https://x",
                                     "https://y", langue_explicite=True)
        self.assertIn("/statut?lang=fr", page)
        self.assertIn("/confidentialite?lang=fr", page)
        admin = d._page_html("BoukiBot", "")
        self.assertEqual(admin.count('id="selecteur-langue"'), 1)
        pied = admin[admin.index('<details class="bouton-info">'):]
        self.assertNotIn("selecteur-langue", pied)

    def test_cartes_douces_mobile_first(self):
        self.assertIn(".hero { padding:var(--espace-5) var(--espace-4);",
                      d._CSS_PUBLIC)
        self.assertIn("#fonctionnalites { display:flex;", d._CSS_PUBLIC)

    def test_statut_shards_en_cartes_sans_description(self):
        etat = {"etat": "en ligne",
                "shards": [{"id": 0, "latence_ms": 107,
                            "connecte": True}],
                "commit": "abc1234",
                "verifie_utc": datetime.datetime.now(
                    datetime.timezone.utc),
                "serveurs": 2, "shards_connectes": 1, "nb_shards": 1,
                "uptime_secondes": 60}
        page = d._page_statut_html("BoukiBot", "", etat, "https://y")
        # Même design que les cartes du dessus, plus de tableau brut.
        self.assertNotIn("statut-table", page)
        self.assertNotIn("<table", page)
        self.assertIn('<div class="statut-carte"><p class="texte-principal">Shard 0</p>'
                      '<p class="valeur">107 ms</p>'
                      '<p class="texte-secondaire">connecté</p></div>', page)
        self.assertEqual(page.count('class="statut-grille"'), 2)
        # Description des shards retirée, date seule gardée.
        self.assertIn("Dernière vérification :", page)
        self.assertNotIn("Un shard est une connexion", page)

    def test_aucun_max_width(self):
        for css in (d._CSS_PUBLIC, d._CSS_LEGAL, d._CSS):
            self.assertNotIn("@media (max-width", css)


if __name__ == "__main__":
    unittest.main()
