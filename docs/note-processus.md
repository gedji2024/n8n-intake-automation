# Note de processus : réception des demandes de service

Projet personnel, données synthétiques. Le « avant » est un scénario type imaginé
pour l'exercice, pas l'observation d'une vraie équipe.

## Avant et après

| Étape | Avant (scénario) | Après (automatisé) |
|---|---|---|
| Réception | Demandes par courriel ou téléphone, ressaisies à la main | Une seule entrée, format vérifié à l'arrivée |
| Doublons | Repérés par hasard | Même numéro de demande : un seul billet |
| Fiche client | Recherchée à la main | Lue automatiquement, avec nouvelles tentatives en cas de panne |
| Répartition | Selon la personne qui lit | Règles écrites, les mêmes pour tous |
| Demandes sensibles | Traitées comme les autres | Bloquées jusqu'à l'accord d'un responsable |
| Pannes | Demandes perdues sans trace | Erreur enregistrée, demande à renvoyer |

## Qui traite, qui approuve

| Type de demande | Équipe | Accord exigé | Qui approuve |
|---|---|---|---|
| Accès | IT-Access | Si droits d'administrateur | Responsable sécurité |
| Incident | IT-Support | Non | - |
| Facturation | Finance-Billing | Non | - |
| Remboursement | Finance-Refunds | Si plus de 1 000 $ ou montant absent | Responsable finance |
| Correction de données | Data-Quality | Non | - |
| Suppression de données | Privacy-Office | Toujours | Responsable vie privée |
| RH confidentiel | HR-Confidential | Toujours | Responsable RH |
| Non reconnu | Manual-Triage | Non | - |

- **Client suspendu :** accord toujours exigé. Le responsable de compte approuve, sauf
  si une autre règle désigne déjà un responsable.
- **Client inconnu :** la demande va au tri manuel.
- **Accord :** 72 heures pour répondre. Sans réponse, la demande expire et aucun billet
  n'est créé.

## Priorités

| Priorité | Condition | Délai cible |
|---|---|---|
| P1 | Panne générale | 4 h |
| P2 | Mot d'urgence, ou client « gold » | 24 h |
| P3 | Les autres | 72 h |

Le délai est inscrit sur le billet. Aucune alerte ne se déclenche s'il est dépassé.

## À savoir avant de s'y fier

Lors du test sur données synthétiques, 4 demandes sensibles sur 30 n'ont pas été
reconnues et ont évité l'approbation. Les règles par mots-clés ne suffisent donc pas.
Avant un usage réel, il faudrait un champ « type de demande » obligatoire, une vraie
connexion pour les approbateurs et un avis envoyé à chaque demande d'accord.
