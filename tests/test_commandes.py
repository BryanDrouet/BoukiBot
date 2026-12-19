"""Inventaire des slash commands regroupées (audit 18 décembre 2026).

47 commandes à plat -> 17 de premier niveau ; + /config presence
= 48 endpoints. + /donnees exporter/supprimer (RGPD) = 18 de premier
niveau, 50 endpoints. + /statuts (panel statut)
= 19 de premier niveau, 52 endpoints (+ /config langue, i18n).
+ /admin apercu (démonstration générique, gérants) = 53 endpoints.
+ /serveur choisir (serveur MP, mode normal/RP) = 20 de premier
niveau, 54 endpoints.
+ bot sans site (19 décembre 2026) : /annonce libre,
/admin solde-ajuster, /admin item-modifier, /config vider
= 58 endpoints.
L'inventaire ne doit pas bouger sans le vouloir.
"""
import ast
import os
import unittest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DIRECTES = {
    'adventure', 'blackjack', 'crime', 'help', 'leaderboard', 'ping',
    'rob', 'roulette', 'slut', 'statuts', 'work',
}

GROUPES = {
    'admin': {'apercu', 'argent-ajouter', 'argent-retirer', 'argent-role',
              'classement', 'item-attribuer', 'item-creer', 'item-modifier',
              'item-retirer', 'item-supprimer', 'module-regler', 'module-voir', 'monnaie',
              'salaire-role-ajouter', 'salaire-role-retirer', 'solde-ajuster',
              'salaires-distribuer', 'salaires-reset'},
    'annonce': {'arret', 'depart', 'libre', 'maintenance', 'retour'},
    'banque': {'deposer', 'donner', 'retirer', 'solde', 'stats'},
    'boutique': {'acheter', 'catalogue', 'donner', 'inventaire', 'utiliser'},
    'config': {'langue', 'modules', 'personnaliser', 'presence', 'serveur',
               'vider'},
    'donnees': {'exporter', 'supprimer'},
    'post': {'modifier', 'publier', 'supprimer'},
    'salaire': {'recolter', 'roles'},
    'serveur': {'choisir'},
}


def commandes_declarees():
    """(directes, {groupe: sous-commandes}) lus dans main.py par AST."""
    with open(os.path.join(RACINE, "main.py"), encoding="utf-8") as f:
        arbre = ast.parse(f.read())
    variables = {}
    for noeud in arbre.body:
        if (isinstance(noeud, ast.Assign) and len(noeud.targets) == 1
                and isinstance(noeud.targets[0], ast.Name)
                and isinstance(noeud.value, ast.Call)
                and isinstance(noeud.value.func, ast.Attribute)
                and noeud.value.func.attr == "Group"):
            for mot_cle in noeud.value.keywords:
                if mot_cle.arg == "name":
                    variables[noeud.targets[0].id] = ast.literal_eval(
                        mot_cle.value)
    directes, groupes = set(), {}
    for noeud in arbre.body:
        if not isinstance(noeud, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorateur in noeud.decorator_list:
            if not isinstance(decorateur, ast.Call):
                continue
            fonction = decorateur.func
            if not (isinstance(fonction, ast.Attribute)
                    and fonction.attr == "command"):
                continue
            nom = None
            for mot_cle in decorateur.keywords:
                if mot_cle.arg == "name":
                    nom = ast.literal_eval(mot_cle.value)
            if nom is None:
                continue
            cible = fonction.value
            if isinstance(cible, ast.Attribute) and cible.attr == "tree":
                directes.add(nom)
            elif isinstance(cible, ast.Name) and cible.id in variables:
                groupes.setdefault(variables[cible.id], set()).add(nom)
    return directes, groupes


class TestInventaire(unittest.TestCase):
    def test_directes(self):
        directes, _ = commandes_declarees()
        self.assertEqual(directes, DIRECTES)

    def test_groupes(self):
        _, groupes = commandes_declarees()
        self.assertEqual(groupes, GROUPES)

    def test_20_top_level_58_endpoints(self):
        directes, groupes = commandes_declarees()
        self.assertEqual(len(directes) + len(groupes), 20)
        endpoints = len(directes) + sum(len(v) for v in groupes.values())
        self.assertEqual(endpoints, 58)


if __name__ == "__main__":
    unittest.main()
