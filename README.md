# BoukiBot

Bot d'économie Discord multi-serveurs : banque, salaires, boutique,
blackjack, roulette, crime, classement — en slash commands,
100 % gérable depuis Discord, en slash commands — ce dépôt contient
le bot seul, sans site web.

> 🌐 **Site officiel : [boukibot.bryan.ovh](https://boukibot.bryan.ovh)** —
> présentation, commandes et statut du bot.
> ⭐ **Code open source : [github.com/BryanDrouet/BoukiBot](https://github.com/BryanDrouet/BoukiBot)**
> — une star fait toujours plaisir !

[![Stars GitHub](https://img.shields.io/github/stars/BryanDrouet/BoukiBot?style=flat&color=e5483c)](https://github.com/BryanDrouet/BoukiBot)

- **Personnalisable par serveur** : nom et emoji de la monnaie, modules
  activables, mode RP ou générique, nom et photo du bot.
- **13 langues** : langue par serveur (`/config langue`), descriptions de
  commandes localisées.
- **Prêt à grandir** : sharding automatique, commande `/statuts`.
- **Respectueux des données** : pseudonymisation des identifiants
  stockés, export et suppression des données personnelles
  (`/donnees exporter`, `/donnees supprimer`), purges automatiques.

Créé au Boukistan.

## Gérer le bot

Tout se gère depuis Discord : installation
avec le seul `BOT_TOKEN`, puis `/config serveur` (nom personnalisé
du serveur, monnaie, salons, rôles, emojis, mode), `/config vider`
(remettre un rôle, un salon ou un emoji à vide), `/config modules`,
`/config langue`, `/config personnaliser`, `/admin` (argent,
`/admin solde-ajuster` en delta cash + banque avec création de
compte, `/admin item-modifier` pour éditer un item, salaires,
modules d'activité) et `/annonce libre` (titre + message
personnalisés).

## Démarrage rapide

Voir [docs/installation-auto-hebergement.md](docs/installation-auto-hebergement.md)
et [docs/variables-environnement.md](docs/variables-environnement.md).

En résumé : crée une application Discord, copie `.env.example` vers
`.env`, renseigne ton `BOT_TOKEN` (seule variable obligatoire), puis `docker compose up -d --build`. Invite ensuite le bot et
lance `/config serveur` sur ton serveur.

## Contribuer

Voir [CONTRIBUTING.md](CONTRIBUTING.md). Pour une faille de sécurité,
voir [SECURITY.md](SECURITY.md).

## Licence

[PolyForm Noncommercial 1.0.0](LICENSE) : tu peux utiliser, modifier et
partager BoukiBot librement, mais **pas l'utiliser à des fins
commerciales** (vente du bot ou de ses services).
