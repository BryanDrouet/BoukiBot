# Politique de sécurité

## Signaler une vulnérabilité

Ne publie pas de faille en issue publique. Contacte le mainteneur en
privé sur Discord : **Bryan_Drouet**. Décris le problème, les étapes pour
le reproduire et l'impact estimé. Réponse visée sous 7 jours.

## Bonnes pratiques pour les auto-hébergeurs

- Le token du bot, le client secret OAuth, `SESSION_SECRET` et
  `DATA_PSEUDONYM_SECRET` sont des secrets : variables d'environnement
  uniquement, jamais dans le code ni dans git.
- Si un token a fuité (commit, capture d'écran, log), régénère-le
  immédiatement dans le portail développeur Discord.
- Ne change jamais `DATA_PSEUDONYM_SECRET` après le premier déploiement :
  les données pseudonymisées deviendraient illisibles.
- Sauvegarde le volume de données régulièrement et limite son accès.
- Garde l'image Docker et les dépendances à jour.
