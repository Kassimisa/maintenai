# Journal des versions

## 1.0.0 (décembre 2026)

Première version complète, prête pour un pilote en usine.

**Surveillance et prédiction**
- Détection d'anomalies par machine (apprentissage du fonctionnement normal, plusieurs régimes de charge, arrêts).
- Explication : capteurs en cause, vérifications à faire, capteur figé.
- Alertes stables (hystérésis, regroupement des réapparitions), acquittement, historique, rapport de maintenance.
- Prévision de panne en jours (tendance vers la limite critique), validée honnêtement sur les roulements NASA IMS.

**Assistant de diagnostic**
- Diagnostic guidé par questions (16 causes, 28 vérifications) pour pompes centrifuges et moteurs électriques.
- Base de connaissances vérifiée contre **160 lignes** de tableaux de dépannage constructeurs
  (Grundfos NK/NKG et CR, WEG, ABB, Goulds VIC, SKF) : 160/160 alignées.
- Conversation naturelle ; réponses libres par IA locale (Ollama) appuyées sur les manuels, marquées « à vérifier ».
- **Base vectorielle Qdrant** (locale) : manuels indexés de façon incrémentale, ajout / retrait depuis Réglages.
- **Import de l'historique GMAO** (CSV / Excel, colonnes reconnues en français et en anglais) :
  cas similaires dans le diagnostic et causes fréquentes de la machine mieux classées.

**Produit**
- Comptes (administrateur / technicien), clé des capteurs, journal des actions.
- Notifications e-mail et webhook (Teams, Slack, n8n).
- Installation (`scripts/install.ps1`, démarrage automatique), sauvegarde (`scripts/backup.ps1`),
  guide d'utilisation (`docs/GUIDE_UTILISATEUR.md`).
