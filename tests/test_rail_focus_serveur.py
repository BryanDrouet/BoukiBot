"""Rail : le serveur choisi est centré d'emblée, onglet sans soulignement.

Retour de Bryan (captures dashboard) : à l'ouverture d'un serveur,
le rail doit emmener directement au serveur choisi, et le texte de
l'onglet actif (Configuration) ne doit pas être souligné.
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


def source():
    chemin = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "dashboard.py")
    with open(chemin, encoding="utf-8") as f:
        return f.read()


class TestRailFocusServeur(unittest.TestCase):
    def test_onglet_actif_sans_soulignement(self):
        css = d._CSS_ADMIN if hasattr(d, "_CSS_ADMIN") else source()
        m = re.search(r"\.onglets button\.actif \{([^}]*)\}", css)
        self.assertIsNotNone(m)
        self.assertNotIn("underline", m.group(1))
        # État actif toujours clair : fond vert plein, texte sombre, gras.
        self.assertIn("background:var(--vert)", m.group(1))
        self.assertIn("font-weight:700", m.group(1))

    def test_centrage_rail_defini(self):
        src = source()
        self.assertIn("function centrerRailServeur()", src)
        # Défilement du seul contenu du rail, deux axes (mobile
        # horizontal, PC vertical), jamais la page.
        bloc = src.split("function centrerRailServeur()")[1]
        bloc = bloc.split("\nfunction marquerRail()")[0]
        self.assertIn('document.querySelector(".rail-contenu")', bloc)
        self.assertIn('"#rail-liste .rail-bouton.actif"', bloc)
        self.assertIn("contenu.scrollTo({", bloc)
        self.assertIn("left: contenu.scrollLeft", bloc)
        self.assertIn("top: contenu.scrollTop", bloc)
        self.assertNotIn("window.scrollTo", bloc)
        self.assertNotIn("scrollIntoView", bloc)
        # Fluide, sauf mouvement réduit demandé par l'utilisateur.
        self.assertIn("prefers-reduced-motion", bloc)
        self.assertIn('"smooth"', bloc)
        # Rien si le rail est masqué (vue sélection / login).
        self.assertIn('$("rail-serveurs").hidden', bloc)
        self.assertIn('$("coquille").hidden', bloc)

    def test_centrage_a_chaque_marquage_du_rail(self):
        # marquerRail est appelé par montrer() (ouverture d'un
        # serveur, rechargement sur l'URL du serveur) et par
        # rendreRail() (liste reconstruite) : le centrage suit.
        src = source()
        bloc = src.split("function marquerRail()")[1]
        bloc = bloc.split("\nfunction rendreRail()")[0]
        self.assertIn("if (etat.serveurId) centrerRailServeur();", bloc)

    def test_centrage_au_redimensionnement(self):
        src = source()
        self.assertIn(
            'window.addEventListener("resize", () => {\n'
            "    if (etat.serveurId) centrerRailServeur();", src)


if __name__ == "__main__":
    unittest.main()
