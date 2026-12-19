"""Dashboard : modales d'ajout, champs décrits, tableaux uniformes,
modules évidents et absents de la navigation quand désactivés."""
import glob
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestModalesAjout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = d._page_html("BoukiBot", "", "fr", "/")

    def test_bouton_solde_et_modale(self):
        self.assertIn('data-ouvrir-modale="voile-solde"', self.page)
        self.assertIn("Ajouter un solde", self.page)
        # Une phrase qui explique ce qu'est un solde.
        self.assertIn("L&#x27;argent d&#x27;un membre : "
                      "cash + banque.", self.page)
        self.assertIn('id="voile-solde" class="voile-confirmation '
                      'voile-modale" hidden', self.page)
        self.assertIn('id="form-ajustement" class="modale-formulaire"',
                      self.page)
        # Le formulaire n'est plus affiché en permanence dans le panneau.
        panneau = self.page.split('id="onglet-economie"', 1)[1] \
            .split('id="onglet-boutique"', 1)[0]
        self.assertNotIn('id="form-ajustement"', panneau)

    def test_modales_item_et_salaire(self):
        for voile, formulaire in (("voile-item", "form-item"),
                                  ("voile-salaire", "form-salaire")):
            self.assertIn(f'data-ouvrir-modale="{voile}"', self.page)
            self.assertIn(f'id="{formulaire}" class="modale-formulaire"',
                          self.page)
        # Modèle item : remplit puis ouvre la modale.
        self.assertIn('ouvrirModale("voile-item", $("modele-item"))',
                      d._JS)

    def test_modale_fermeture_et_focus(self):
        self.assertIn("function ouvrirModale", d._JS)
        self.assertIn("function fermerModale", d._JS)
        self.assertIn('e.key === "Escape"', d._JS)
        self.assertIn("declencheurModale.focus()", d._JS)
        # Fermeture après succès, pas avant.
        for voile in ("voile-solde", "voile-item", "voile-salaire"):
            self.assertIn(f'fermerModale($("{voile}"))', d._JS)
        # Mère opaque, contenu fils défilant.
        self.assertIn(".modale-formulaire {", d._CSS)
        mere = d._CSS.split(".modale-formulaire {", 1)[1].split("}", 1)[0]
        self.assertIn("overflow:hidden", mere)
        self.assertIn("background:var(--panneau)", mere)
        contenu = d._CSS.split(".modale-contenu { flex:1;", 1)[1] \
            .split("}", 1)[0]
        self.assertIn("overflow-y:auto", contenu)


class TestChampsDecrits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = d._page_html("BoukiBot", "", "fr", "/")

    def test_label_description_champ(self):
        # Modèle partout : label, description d'une ligne, champ.
        self.assertGreaterEqual(self.page.count('class="aide-champ"'), 30)
        for champ in ("adj-user-id", "adj-cash", "adj-bank",
                      "item-name", "item-price", "salaire-montant",
                      "annonce-titre", "annonce-message",
                      "cfg-nom-serveur", "cfg-nom-monnaie"):
            avant = self.page.split(f'id="{champ}"', 1)[0]
            self.assertIn('class="aide-champ"', avant.rsplit("<label", 1)[1],
                          champ)
        # Description tenue sur une ligne.
        aide = d._CSS.split(".aide-champ {", 1)[1].split("}", 1)[0]
        self.assertIn("white-space:nowrap", aide)
        self.assertIn("text-overflow:ellipsis", aide)

    def test_variables_modules_decrites(self):
        self.assertIn("AIDES_VARIABLES", d._JS)
        self.assertIn('"aide-champ"', d._JS)
        self.assertIn("champ-variable", d._JS)


class TestTableauxUniformes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = d._page_html("BoukiBot", "", "fr", "/")

    def test_classement_dix_premiers(self):
        self.assertIn("Classement (10 premiers)", self.page)
        self.assertIn("donnees.users.slice(0, 10)", d._JS)
        self.assertIn("Les 10 plus grosses fortunes du serveur.",
                      self.page)
        # Clic sur une ligne : modale solde préremplie.
        self.assertIn('ouvrirModale("voile-solde", ligne)', d._JS)

    def test_mere_opaque_fondu_sur_contenu(self):
        self.assertEqual(self.page.count('class="tableau"'), 3)
        self.assertEqual(self.page.count('class="tableau-contenu"'), 3)
        mere = d._CSS.split(".tableau { background:", 1)[1].split("}", 1)[0]
        self.assertIn("overflow:hidden", mere)
        self.assertIn("border:1px solid var(--bord)", mere)
        # Fondu sur le contenu fils, jamais sur la mère.
        self.assertIn('.tableau-contenu, .modale-contenu"', d._JS_LANGUE)
        self.assertNotIn('".tableau,', d._JS_LANGUE)
        self.assertNotIn(".tableau-conteneur", d._CSS + d._JS_LANGUE)

    def test_items_salaires_en_tableaux(self):
        self.assertIn('<tbody id="liste-items"></tbody>', self.page)
        self.assertIn('<tbody id="liste-salaires"></tbody>', self.page)
        self.assertIn('const ligne = el("tr");', d._JS)
        self.assertIn("ligneTableau", d._JS)


class TestModulesNav(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = d._page_html("BoukiBot", "", "fr", "/")

    def test_config_generale_evidente(self):
        self.assertIn('<details class="section-repliable" open>'
                      '<summary>Modules activés</summary>', self.page)
        self.assertIn("Active ou coupe chaque partie du bot.", self.page)
        for nom in ("crime", "posts", "boutique", "salaires", "jeux"):
            self.assertIn(f'class="case module-carte" '
                          f'for="cfg-mod-{nom}"', self.page)
            self.assertIn(f'data-etat-module="{nom}"', self.page)
        self.assertIn("majEtatsModules", d._JS)

    def test_module_desactive_absent_nav(self):
        self.assertIn("function majNavModules", d._JS)
        self.assertIn("bouton.hidden = !moduleActif(module)", d._JS)
        self.assertIn('if (ONGLETS_MODULES[nom] && !moduleActif(nom)) '
                      'nom = "configuration";', d._JS)
        # Catégorie vide masquée aussi.
        self.assertIn("cat.hidden = boutons.length > 0", d._JS)


class TestLocalesModales(unittest.TestCase):
    def test_parite_13_locales(self):
        catalogues = {}
        for chemin in sorted(glob.glob(os.path.join(RACINE, "locales",
                                                    "*.json"))):
            with open(chemin, encoding="utf-8") as f:
                catalogues[os.path.basename(chemin)] = json.load(f)
        self.assertEqual(len(catalogues), 13)
        reference = set(catalogues["fr.json"])
        for nom, catalogue in catalogues.items():
            self.assertEqual(set(catalogue), reference, nom)
            self.assertIn("web.admin.ajouter_solde", catalogue)
            self.assertIn("web.admin.solde_aide", catalogue)
            self.assertIn("10", catalogue["web.admin.classement_titre"])


if __name__ == "__main__":
    unittest.main()
