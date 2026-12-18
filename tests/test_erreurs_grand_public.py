"""Erreurs grand public et bug du rôle JOs (double espace stocké).

Le réglage historique du Boukistan stockait « GJO •  Gérant JOem »
avec deux espaces : l'enregistrement de la configuration était
refusé alors que le rôle existe. La correspondance tolérante
(espaces/séparateurs) répare sans perdre le réglage, et toutes les
erreurs affichées parlent en mots de tous les jours, sans nom de
champ technique.
"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as d
import guild_config
import presence_config
import variables_modules


def role(rid, nom):
    return types.SimpleNamespace(id=rid, name=nom, position=1)


def guild_boukistan():
    roles = [
        role(300000000000000001, "GBB・Gérant BoukiBot"),
        role(300000000000000002, "M・Mafieux"),
        role(300000000000000003, "BDB・Banque Du Boukistan"),
        role(300000000000000004, "GJO • Gérant JOem"),
    ]
    return types.SimpleNamespace(
        id=1297646267882668092, name="République du Boukistan",
        roles=roles, channels=[])


class TestBugRoleJos(unittest.TestCase):
    def test_double_espace_accepte_et_canonique(self):
        updates = {"role_jos": "GJO •  Gérant JOem"}
        erreur = d._valider_choix_structure(guild_boukistan(), updates)
        self.assertIsNone(erreur)
        self.assertEqual(updates["role_jos"], "GJO • Gérant JOem")

    def test_separateur_voisin_accepte(self):
        updates = {"role_gerant": "GBB • Gérant BoukiBot"}
        erreur = d._valider_choix_structure(guild_boukistan(), updates)
        self.assertIsNone(erreur)
        self.assertEqual(updates["role_gerant"], "GBB・Gérant BoukiBot")

    def test_config_affichee_avec_vrai_nom(self):
        publique = d._config_publique(
            {"role_jos": "GJO •  Gérant JOem"}, guild_boukistan())
        self.assertEqual(publique["role_jos"], "GJO • Gérant JOem")

    def test_defaut_historique_sans_double_espace(self):
        from config import JOs
        self.assertEqual(JOs, "GJO • Gérant JOem")

    def test_role_vraiment_absent_erreur_grand_public(self):
        updates = {"role_jos": "Rôle Disparu"}
        erreur = d._valider_choix_structure(guild_boukistan(), updates)
        self.assertEqual(
            erreur,
            "Le rôle JOs choisi n'existe plus sur le serveur, "
            "choisis-en un autre dans la liste.")
        self.assertNotIn("role_jos", erreur)


class TestErreursGrandPublic(unittest.TestCase):
    TECHNIQUES = ("role_jos", "role_gerant", "salon_annonces",
                  "cash_delta", "bank_delta", "Champ(s)", "JSON",
                  "CSRF", "booléen", "ID Discord", "role_id",
                  "required_roles", "item_img_url", "maximum_balance",
                  "min_revenue", "Placeholder", "placeholder")

    def assert_grand_public(self, erreur):
        self.assertTrue(erreur)
        for mot in self.TECHNIQUES:
            self.assertNotIn(mot, erreur)

    def test_valider_config(self):
        for payload in ({"token": "x"}, {"mode": "autre"},
                        {"langue": "xx"}, {"role_jos": ""},
                        {"salon_logs": "abc"}, {"modules": {}},
                        {"modules": {"crime": "oui"}},
                        {"nom_serveur": 42}, {}):
            _updates, erreur = d.valider_config(payload)
            self.assert_grand_public(erreur)

    def test_item_salaire_variables_presence(self):
        _item, erreur = d._valider_item({"name": "deux mots"})
        self.assert_grand_public(erreur)
        _item, erreur = d._valider_item(
            {"name": "vip", "price": "cher"})
        self.assert_grand_public(erreur)
        self.assertIn("prix", erreur)
        _valeur, erreur = variables_modules.valider_variable(
            "min_revenue", 99999999999)
        self.assert_grand_public(erreur)
        self.assertIn("gain minimum", erreur)
        _valeur, erreur = variables_modules.valider_variable(
            "inconnue", 1)
        self.assert_grand_public(erreur)
        _textes, erreur = presence_config.valider_textes(
            [{"type": "playing", "texte": "Salut {inconnu}"}])
        self.assert_grand_public(erreur)
        _valeur, erreur = guild_config.valider_langue("xx")
        self.assert_grand_public(erreur)
        _valeur, erreur = guild_config.valider_emoji_monnaie(
            "pas un emoji", "de succès")
        self.assertIn("emoji de succès", erreur)

    def test_js_sans_code_erreur_technique(self):
        page = d._JS
        self.assertNotIn('"Erreur " + reponse.status', page)
        self.assertIn("normaliserNomRole", page)


if __name__ == "__main__":
    unittest.main()
