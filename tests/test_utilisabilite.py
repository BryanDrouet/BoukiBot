"""Audit d'utilisabilité : parcours pratiques mobile et desktop."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d


class TestUtilisabilite(unittest.TestCase):
    def test_entete_public_mobile_compact(self):
        # En-tête simple : marque + bouton gérants, pas de burger.
        self.assertIn(".barre .bouton-gerants { margin-left:auto;",
                      d._CSS_PUBLIC)
        self.assertNotIn("menu-burger", d._CSS_PUBLIC)
        self.assertNotIn(".barre nav { order:3;", d._CSS_PUBLIC)
        self.assertIn(".section, .fonction { scroll-margin-top:7.5rem; }",
                      d._CSS_PUBLIC)

    def test_simulation_slash_optionnel(self):
        self.assertIn('saisie.value.replace(/^\\//, "")', d._JS_PUBLIC)
        self.assertIn('saisie.addEventListener("focus", ouvrir);',
                      d._JS_PUBLIC)

    def test_config_enregistrement_partiel(self):
        # Plus de blocage si un rôle/salon n'est pas encore choisi.
        self.assertNotIn("Choisis un rôle et un salon dans chaque liste",
                         d._JS)
        self.assertIn('...($("cfg-role-gerant").value', d._JS)
        self.assertIn('...($("cfg-salon-logs").value', d._JS)

    def test_barre_enregistrer_collante(self):
        self.assertIn(".barre-enregistrer { position:sticky;",
                      d._CSS)
        page = d._page_html("BoukiBot", "")
        self.assertIn('id="barre-enregistrer-config" hidden', page)
        self.assertIn('id="config-modifiee"', page)

    def test_ajustement_membre_selectionnable(self):
        page = d._page_html("BoukiBot", "")
        self.assertIn("Touche un membre dans le classement", page)
        self.assertIn('id="adj-membre-choisi"', page)
        self.assertIn('ligne.classList.add("selectionne")', d._JS)
        # Classement mobile sans défilement latéral.
        self.assertIn("#onglet-economie th:nth-child(6)", d._CSS)

    def test_cibles_tactiles(self):
        self.assertIn(".chip-retirer { min-height:var(--cible); "
                      "min-width:var(--cible);", d._CSS)

    def test_nav_modules_persistante_sans_burger(self):
        page = d._page_html("BoukiBot", "")
        self.assertNotIn('id="btn-menu-modules"', page)
        self.assertNotIn("☰", page)
        # Nav hors vue serveur : visible sur accueil, compte, dashboard.
        self.assertLess(page.index('id="barre-modules"'),
                        page.index('id="vue-serveurs"'))
        # Sans serveur choisi, un onglet renvoie au choix du serveur ;
        # la carte serveur ouvre ensuite le module choisi.
        self.assertIn("Choisis un serveur pour ouvrir ce module.", d._JS)
        self.assertIn("ouvrirServeur(serveur.id, etat.moduleActuel);",
                      d._JS)

    def test_recherche_serveurs_longue_liste(self):
        self.assertIn('id="recherche-serveur"', d._page_html("BoukiBot", ""))
        self.assertIn("etat.serveurs.length <= 6", d._JS)

    def test_retours_chargement_et_erreur(self):
        self.assertIn('message(T("Chargement du serveur…", '
                      '"Loading server…"));', d._JS)
        self.assertIn("e.statut !== 401", d._JS)


if __name__ == "__main__":
    unittest.main()


class TestRestesAudit(unittest.TestCase):
    def test_config_sous_sections_repliables(self):
        page = d._page_html("BoukiBot", "")
        self.assertEqual(page.count('class="section-repliable"'), 5)
        self.assertIn('<details class="section-repliable" open><summary>',
                      page)
        self.assertIn(".section-repliable summary", d._CSS)

    def test_pas_d_onglet_general_presence(self):
        page = d._page_html("BoukiBot", "")
        self.assertNotIn('id="onglet-presence"', page)
        self.assertNotIn('id="onglet-btn-presence"', page)
        self.assertNotIn("rendrePresence", d._JS)

    def test_variables_modules_libelles_lisibles(self):
        self.assertIn("LIBELLES_VARIABLES", d._JS)
        self.assertIn("Chance de réussite (%)", d._JS)
        self.assertIn("Délai entre deux utilisations (minutes)", d._JS)
        self.assertIn("libelleVariable(variable)", d._JS)
        self.assertIn("libelleModule(module.name)", d._JS)
        self.assertNotIn('el("label", variable)', d._JS)

    def test_rail_sans_nom_sous_les_icones(self):
        # Le nom sous l'icône cassait l'alignement du rail.
        self.assertNotIn("rail-libelle", d._JS)
        self.assertNotIn(".rail-libelle", d._CSS)
