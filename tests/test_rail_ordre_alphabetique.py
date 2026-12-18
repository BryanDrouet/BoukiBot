"""Rail serveurs : bot présent d'abord A→Z, absent ensuite A→Z.

Retour de Bryan : dans la barre du haut, ordre alphabétique, en
premier les serveurs où le bot est présent, puis ceux où il n'est
pas présent, aussi par ordre alphabétique. Accents et casse
ignorés, homonymes départagés proprement. La sélection des
serveurs consomme la même liste (/api/guilds), déjà séparée en
deux sections : elle hérite du même ordre dans chaque section.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


def serveur(id_, nom, present, nom_serveur=None):
    return {"id": str(id_), "name": nom, "bot_present": present,
            "nom_serveur": nom_serveur}


class TestRailOrdreAlphabetique(unittest.TestCase):
    def test_present_dabord_puis_absent_alphabetique(self):
        serveurs = [
            serveur(1, "Zèbre", False),
            serveur(2, "beta", True),
            serveur(3, "Alpha", False),
            serveur(4, "Éclair", True),
            serveur(5, "alpha", True),
            serveur(6, "École", False),
        ]
        serveurs.sort(key=d._cle_tri_serveur)
        self.assertEqual(
            [(s["name"], s["bot_present"]) for s in serveurs],
            [("alpha", True), ("beta", True), ("Éclair", True),
             ("Alpha", False), ("École", False), ("Zèbre", False)])

    def test_accents_casse_et_symboles_de_tete_ignores(self):
        # Nom affiché avec drapeau/séparateur : trié sur le vrai nom.
        serveurs = [
            serveur(1, "Boukistan", True,
                    nom_serveur="🏳| République du Boukistan"),
            serveur(2, "zoo", True),
            serveur(3, "atelier", True),
        ]
        serveurs.sort(key=d._cle_tri_serveur)
        self.assertEqual([s["name"] for s in serveurs],
                         ["atelier", "Boukistan", "zoo"])
        self.assertEqual(d._cle_tri_nom("  ÉLÉPHANT "), "elephant")
        self.assertEqual(d._cle_tri_nom(""), "")
        self.assertEqual(d._cle_tri_nom(None), "")

    def test_homonymes_departages_par_id(self):
        serveurs = [
            serveur(30, "Même Nom", True),
            serveur(10, "même nom", True),
            serveur(20, "MÊME NOM", True),
        ]
        serveurs.sort(key=d._cle_tri_serveur)
        # Même clé normalisée et même nom exact à la casse près :
        # ordre stable et déterministe par ID croissant (texte).
        self.assertEqual([s["id"] for s in serveurs],
                         ["10", "20", "30"])

    def test_api_guilds_utilise_ce_tri(self):
        # Rail et sélection lisent /api/guilds dans l'ordre reçu :
        # un seul tri côté serveur suffit pour les deux.
        chemin = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "dashboard.py")
        with open(chemin, encoding="utf-8") as f:
            src = f.read()
        bloc = src.split("async def api_guilds(request):")[1]
        bloc = bloc.split("\n# ---")[0]
        self.assertIn("resultat.sort(key=_cle_tri_serveur)", bloc)


if __name__ == "__main__":
    unittest.main()
