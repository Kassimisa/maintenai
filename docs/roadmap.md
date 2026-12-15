# Feuille de route

Calée sur les sessions de mentoring UM6P Explorer F26.

| Période | Business | Technique |
|---|---|---|
| **→ 10 nov. 2026** (session 2) | 3–5 entretiens clients, Lean Canvas mis à jour | Dépôt initial, détecteur SKAB de référence |
| **Novembre** | 15–20 entretiens, choix d'un secteur prioritaire | Assistant IA sur 3–5 manuels de pompes/compresseurs |
| **→ 8 déc. 2026** (session 3) | Early adopters nommés | Démo Streamlit : surveillance + assistant reliés |
| **Décembre** | Proposition de pilote à 1–2 usines | Validation sur MetroPT-3 (vraies pannes) ; autoencodeur |
| **→ 5 janv. 2027** (session 4) | Lettres d'intention, test de prix | Pilote : capteurs ESP32 + accéléromètre sur une machine |
| **Après Explorer** | Candidature financement, U-Founders | Comptes par usine, hébergement, app mobile |

## Prochaines améliorations techniques

- [ ] Validation sur MetroPT-3 (étiquettes créées à partir des dates de panne)
- [x] Comparaison de 4 méthodes (Isolation Forest, PCA, autoencodeur, Mahalanobis) : F1 0.59 → 0.81
- [x] Délai de détection et part des pannes détectées dans les métriques
- [x] Variables à deux échelles de temps, 3 niveaux de sensibilité (précision jusqu'à 0.87)
- [x] Explication des alertes (part de chaque capteur), surveillance temps réel, modèle par machine
- [x] Passerelle + tableau de bord : santé %, pré-alerte, hors ligne, acquittement, réapprentissage
- [x] Simulateur de pompe (5 pannes) pour tester toute la chaîne sans usine
- [x] Détection des capteurs figés ; contrôle qualité automatique (23/23 conformes)
- [x] Prévision de panne par tendance (jours restants + fourchette), validée sur usure simulée
- [x] Validation NASA IMS (3 vraies casses) : alerte 1,7 à 3,9 j avant ; date de panne non fiable ; fausse alerte sur dérive machine (essai 3)
- [x] Régimes de marche et arrêts : chaque régime appris, arrêt reconnu, stabilisation après changement (0 fausse alerte en charge variable, 9/9 pannes vues)
- [x] Seuil adapté à la durée d'apprentissage ; correction du gonflement du seuil par les premières mesures
- [x] Capteur figé comparé au bruit habituel (plus de faux « capteur figé » sur machine à plusieurs régimes)
- [x] Base de données SQLite, comptes (admin / technicien), clé d'appareil, journal des actions
- [x] Notifications e-mail et webhook (n8n, Slack, Teams) ; réglages par machine ; rapport de maintenance (Excel, PDF)
- [ ] Dérive lente de toute la machine (NASA essai 3) : réapprentissage progressif à étudier
- [ ] Analyse fréquentielle des vibrations (spectre d'enveloppe) pour voir les défauts de roulement plus tôt
- [ ] MetroPT-3 (compresseur industriel)
- [ ] SMS / WhatsApp (via le webhook n8n) ; connexion MQTT aux capteurs ESP32
- [ ] Déploiement : HTTPS, sauvegarde automatique de la base, service Windows / Linux
- [ ] Autoencodeur LSTM / convolutif (réseau qui voit la séquence entière)
- [x] Assistant de diagnostic guidé : description libre → questions une à une → cause, réparation, sécurité
- [x] Interventions enregistrées et réutilisées par l'assistant sur la même machine
- [ ] Valider l'assistant avec 3–5 techniciens (scénarios réels, temps gagné)
- [ ] Étendre la base de connaissances : compresseurs, moteurs, convoyeurs
- [ ] Collecte terrain : ESP32 + MPU6050 / ADXL345 → MQTT → MaintenAI
