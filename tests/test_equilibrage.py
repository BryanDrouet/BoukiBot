"""Rééquilibrage économique : modèle calé sur le salaire médian
français, pertes plafonnées, migration des anciens défauts."""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("BOT_TOKEN", "test")

import database
import equilibrage
from game_libs.roulette import resultat_gagnant


def _module(nom):
    return next(v for v in database.VARIABLES_DEFAUT if v["name"] == nom)


class TestModele(unittest.TestCase):
    def test_revenu_actif_regulier_proche_du_median(self):
        work = _module("work")
        gain_moyen = (work["min_revenue"] + work["max_revenue"]) / 2
        # 3 /work par jour + salaire de rôle médian.
        journalier = 3 * gain_moyen + \
            equilibrage.SALAIRES_ROLES_JOURNALIERS["median_qualifie"]
        mensuel = journalier * 30
        self.assertGreaterEqual(mensuel, 0.9 * 2238)
        self.assertLessEqual(mensuel, equilibrage.SALAIRE_MOYEN_MENSUEL)

    def test_work_max_theorique_borne(self):
        work = _module("work")
        par_jour = 24 * 60 // work["delay"]
        self.assertLessEqual(par_jour * work["max_revenue"] * 30, 4000)

    def test_esperances_activites_equilibrees(self):
        for nom in ("slut", "crime", "adventure"):
            module = _module(nom)
            gain_moyen = (module["min_revenue"]
                          + module["max_revenue"]) / 2
            esperance = equilibrage.esperance_activite(
                module["proba"], gain_moyen,
                equilibrage.PLAFONDS_PERTES[nom])
            self.assertLessEqual(abs(esperance), 1, nom)

    def test_grille_salaires_mines(self):
        grille = equilibrage.SALAIRES_ROLES_JOURNALIERS
        self.assertLess(grille["surface_tri_debutant"],
                        grille["median_qualifie"])
        self.assertLess(grille["median_qualifie"],
                        grille["mineur_de_fond"])
        # Même le dirigeant, /work inclus, reste sous le 9e décile.
        self.assertLess((grille["dirigeant"] + 45) * 30, 4441)


class TestPlafonds(unittest.TestCase):
    def test_perte_plafonnee_en_absolu(self):
        # 30 % de 200 000 vaudrait 60 000 : plafonné à 60.
        self.assertEqual(
            equilibrage.perte_plafonnee(200000, 200000, 30, 60), 60)

    def test_perte_jamais_sous_zero(self):
        self.assertEqual(equilibrage.perte_plafonnee(1000, 10, 50, 60), 10)
        self.assertEqual(equilibrage.perte_plafonnee(-200000, -5, 50, 60), 0)

    def test_gain_rob_plafonne(self):
        self.assertEqual(equilibrage.gain_plafonne(200000, 10, 60), 60)
        self.assertEqual(equilibrage.gain_plafonne(400, 10, 60), 40)


class TestMigration(unittest.TestCase):
    def test_ancien_defaut_generique_migre(self):
        content = {"variables": [
            {"name": "work", "delay": 10, "min_revenue": 50,
             "max_revenue": 200, "win_phrases": ["perso"]},
            {"name": "crime", "delay": 60, "min_revenue": 200,
             "max_revenue": 600, "proba": 30,
             "min_lose_amount_percentage": 10,
             "max_lose_amount_percentage": 30},
        ]}
        self.assertTrue(database.migrer_variables_defaut(content))
        work, crime = content["variables"]
        self.assertEqual(work["delay"], 240)
        self.assertEqual(work["win_phrases"], ["perso"])
        self.assertEqual(crime["max_revenue"], 120)

    def test_reglage_manuel_jamais_ecrase(self):
        content = {"variables": [
            {"name": "work", "delay": 10, "min_revenue": 50,
             "max_revenue": 100000}]}
        self.assertFalse(database.migrer_variables_defaut(content))
        self.assertEqual(content["variables"][0]["max_revenue"], 100000)

    def test_nouveaux_defauts_stables(self):
        content = {"variables": copy.deepcopy(database.VARIABLES_DEFAUT)}
        self.assertFalse(database.migrer_variables_defaut(content))


class TestRoulette(unittest.TestCase):
    SLOTS = {'0': 'green', '1': 'rouge', '2': 'noir', '11': 'noir',
             '12': 'rouge', '36': 'rouge'}

    def test_vraies_couleurs(self):
        # 11 est noir bien qu'impair, 12 rouge bien que pair.
        self.assertTrue(resultat_gagnant("noir", "11", self.SLOTS))
        self.assertFalse(resultat_gagnant("rouge", "11", self.SLOTS))
        self.assertTrue(resultat_gagnant("rouge", "12", self.SLOTS))

    def test_zero_perdant_couleur_et_parite(self):
        for mise in ("noir", "rouge", "odd", "even"):
            self.assertFalse(resultat_gagnant(mise, "0", self.SLOTS), mise)
        self.assertTrue(resultat_gagnant("0", "0", self.SLOTS))


if __name__ == "__main__":
    unittest.main()
