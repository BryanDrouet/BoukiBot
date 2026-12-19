# Contribuer à BoukiBot

Merci de ton intérêt ! BoukiBot est un bot d'économie Discord
multi-serveurs (banque, salaires, boutique, jeux, crime, classement),
personnalisable par serveur et traduit en 13 langues.

## Avant de commencer

- Ne commite jamais de secret (token, client secret, `.env`), de base de
  données de joueurs, de log ou de configuration de serveur réel.
- Les données de production vivent hors du dépôt, dans le dossier de
  données (`BOUKIBOT_DATA_DIR`).
- Pour une faille de sécurité, suis `SECURITY.md` au lieu d'ouvrir une
  issue publique.

## Environnement de développement

Python 3.11, puis :

```bash
pip install -r requirements.txt
cp .env.example .env   # renseigne ton propre BOT_TOKEN de test
python main.py
```

Utilise toujours un bot Discord de test et un serveur de test, jamais le
bot de production.

## Tests

```bash
python -m unittest discover -s tests
```

Toute modification doit passer la suite complète. Ajoute un test de
non-régression pour chaque bug corrigé. Le code doit rester compatible
Python 3.11.

## Traductions

Les catalogues vivent dans `locales/<code>.json`. Toute nouvelle clé doit
exister dans les 13 langues (repli français sinon) ; les tests de
couverture le vérifient.

## Pull requests

- Une PR = un sujet, description courte en français ou en anglais.
- Pas de donnée réelle dans les tests : IDs et soldes factices uniquement.
- Respecte le style existant : embeds via `presentation.py`, textes via
  les catalogues i18n, aucun secret en dur.
