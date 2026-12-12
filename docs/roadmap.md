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
- [x] Variables à deux échelles de temps, 3 niveaux de sensibilité (précision jusqu'à 0.89)
- [x] Explication des alertes (part de chaque capteur), surveillance temps réel, modèle par machine
- [x] Passerelle + tableau de bord : santé %, pré-alerte, hors ligne, acquittement, réapprentissage
- [x] Simulateur de pompe (5 pannes) pour tester toute la chaîne sans usine
- [ ] Notifications (e-mail / SMS / WhatsApp) et comptes utilisateurs
- [ ] Base de données (historique long) et connexion MQTT aux capteurs ESP32
- [ ] Autoencodeur LSTM / convolutif (réseau qui voit la séquence entière)
- [ ] Historique d'interventions consultable par l'assistant
- [ ] Collecte terrain : ESP32 + MPU6050 / ADXL345 → MQTT → MaintenAI
