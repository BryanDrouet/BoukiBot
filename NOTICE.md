# Notices et licences tierces

Audit du 18 décembre 2026. BoukiBot n'embarque aucune bibliothèque
JS/CSS, aucune police et aucune icône tierce dans le site : CSS et JS
sont écrits dans le projet, la typographie est celle du système de
l'utilisateur, les emojis sont rendus par la plateforme de
l'utilisateur ou servis par le CDN Discord (contenu des serveurs).

## Code d'origine

BoukiBot est une version modifiée de
[UnbelievaBoat-Python-Bot](https://github.com/NoNameSpecified/UnbelievaBoat-Python-Bot)
par Kendrik, sous licence MIT modifiée : usage, modification,
publication et vente autorisés, à condition d'inclure l'avis de
copyright et de permission d'origine, un lien visible vers le dépôt
original et une mention des modifications. Ce fichier et le README
remplissent ces conditions.

## Dépendances Python (requirements.txt, non épinglées)

| Bibliothèque | Licence | Commercial |
|---|---|---|
| discord.py | MIT | oui |
| aiohttp | Apache-2.0 et MIT (llhttp vendu) | oui |
| Babel | BSD-3-Clause, données CLDR sous licence Unicode | oui |
| requests | Apache-2.0 | oui |

Transitives résolues à l'audit : aiohappyeyeballs (PSF-2.0),
aiosignal, frozenlist, multidict, propcache, yarl (Apache-2.0),
attrs, charset-normalizer, urllib3 (MIT), idna (BSD-3-Clause),
typing_extensions (PSF-2.0), certifi (MPL-2.0, fichier de certificats
Mozilla non modifié). Toutes permissives : compatibles avec
PolyForm Noncommercial pour le code de Bryan et avec un usage
commercial futur par Bryan. Obligations : conserver les avis de
copyright/licence des bibliothèques quand on redistribue leur code
(les wheels pip les incluent déjà) ; certifi en MPL-2.0 n'impose le
partage que des modifications de certifi lui-même, il n'y en a pas.

Python lui-même : PSF License, permissive. Image Docker
`python:3.11-slim` (Debian) : composants libres, avis dans l'image.

## Point de vigilance : PyQt6

`AppLanceurDeBot.py` (lanceur Windows personnel, hors production,
absent de requirements.txt et du dépôt public) utilise PyQt6,
double licence GPL v3 ou licence commerciale Riverbank, pas de
LGPL. Tant qu'il reste un outil personnel non distribué, aucun
souci. Si le lanceur devait être distribué ou vendu : soit le
publier sous GPL v3, soit acheter la licence commerciale PyQt,
soit le réécrire avec une bibliothèque permissive (ex. PySide6 en
LGPL, ou tkinter). Il ne doit pas être inclus dans une offre
commerciale PolyForm/propriétaire en l'état.

## Images distantes

Les icônes affichées dans les embeds viennent du CDN Discord
(avatars, icônes de serveurs, emojis des serveurs : contenu des
utilisateurs, affiché via l'API Discord) et de `BOT_ICON`
(configuration du serveur). Vérifier que l'image configurée dans
`BOT_ICON` appartient bien au projet avant tout usage commercial.
