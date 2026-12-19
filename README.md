# BoukiBot

Bot d'économie Discord multi-serveurs : banque, salaires, boutique,
blackjack, roulette, crime, classement — en slash commands,
100 % gérable sans site (dashboard web optionnel pour les gérants).

> 🌐 **Site officiel : [boukibot.bryan.ovh](https://boukibot.bryan.ovh)** —
> présentation, commandes et statut du bot.
> ⭐ **Code open source : [github.com/BryanDrouet/BoukiBot](https://github.com/BryanDrouet/BoukiBot)**
> — une star fait toujours plaisir !

[![Site web](https://img.shields.io/badge/site-boukibot.bryan.ovh-35c759)](https://boukibot.bryan.ovh)
[![Stars GitHub](https://img.shields.io/github/stars/BryanDrouet/BoukiBot?style=flat&color=e5483c)](https://github.com/BryanDrouet/BoukiBot)

- **Personnalisable par serveur** : nom et emoji de la monnaie, modules
  activables, mode RP ou générique, nom et photo du bot.
- **13 langues** : langue par serveur (`/config langue`), descriptions de
  commandes localisées, site public et dashboard traduits.
- **Prêt à grandir** : sharding automatique, page de statut publique,
  commande `/statuts`.
- **Respectueux des données** : pseudonymisation des identifiants
  stockés, export et suppression des données personnelles
  (`/donnees exporter`, `/donnees supprimer`), purges automatiques.

Créé au Boukistan.

## Gérer sans site

Tout se gère depuis Discord, sans site ni dashboard : installation
avec le seul `BOT_TOKEN`, puis `/config serveur` (nom personnalisé
du serveur, monnaie, salons, rôles, emojis, mode), `/config vider`
(remettre un rôle, un salon ou un emoji à vide), `/config modules`,
`/config langue`, `/config personnaliser`, `/admin` (argent,
`/admin solde-ajuster` en delta cash + banque avec création de
compte, `/admin item-modifier` pour éditer un item, salaires,
modules d'activité) et `/annonce libre` (titre + message
personnalisés). Sans les variables du dashboard, le serveur web ne
démarre pas et le bot fonctionne normalement.

## Démarrage rapide

Voir [docs/installation-auto-hebergement.md](docs/installation-auto-hebergement.md)
et [docs/variables-environnement.md](docs/variables-environnement.md).

En résumé : crée une application Discord, copie `.env.example` vers
`.env`, renseigne ton `BOT_TOKEN` (seule variable obligatoire, sans
site), puis `docker compose up -d --build`. Invite ensuite le bot et
lance `/config serveur` sur ton serveur.

## Contribuer

Voir [CONTRIBUTING.md](CONTRIBUTING.md). Pour une faille de sécurité,
voir [SECURITY.md](SECURITY.md).

## Licence

[PolyForm Noncommercial 1.0.0](LICENSE) : tu peux utiliser, modifier et
partager BoukiBot librement, mais **pas l'utiliser à des fins
commerciales** (vente du bot ou de ses services).
