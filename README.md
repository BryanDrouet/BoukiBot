# BoukiBot

Bot d'économie Discord multi-serveurs : banque, salaires, boutique,
blackjack, roulette, crime, classement — en slash commands, avec un
dashboard web pour les gérants.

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

## Démarrage rapide

Voir [docs/installation-auto-hebergement.md](docs/installation-auto-hebergement.md)
et [docs/variables-environnement.md](docs/variables-environnement.md).

En résumé : crée une application Discord, copie `.env.example` vers
`.env`, renseigne ton `BOT_TOKEN`, puis `docker compose up -d --build`.

## Contribuer

Voir [CONTRIBUTING.md](CONTRIBUTING.md). Pour une faille de sécurité,
voir [SECURITY.md](SECURITY.md).

## Licence

[PolyForm Noncommercial 1.0.0](LICENSE) : tu peux utiliser, modifier et
partager BoukiBot librement, mais **pas l'utiliser à des fins
commerciales** (vente du bot ou de ses services).
