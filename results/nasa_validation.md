# Validation sur données réelles : NASA / IMS (roulements usés jusqu'à la casse)

Données : 3 essais de l'Université de Cincinnati (IMS), publiés par la NASA. 4 roulements sur un arbre
à 2000 tr/min ; 1 seconde de vibration à 20 480 Hz toutes les 10 minutes ; essais arrêtés à la casse.
9 464 enregistrements au total. Préparation : `python scripts/nasa_ims.py prepare`.

Protocole : le modèle apprend sur les 300 premières mesures (~2 jours sains), puis surveille la suite
sans connaître la date de casse. La limite « panne » (RMS = 3 x la normale) est choisie sur l'essai 1
seulement, puis appliquée telle quelle aux essais 2 et 3.

## Ce que montrent les vraies données

Sur ces roulements, la vibration reste **presque normale pendant des semaines, puis explose en 1 à 3 jours** :

| Avant la casse | Essai 1 (roul. 3) | Essai 2 (roul. 1) | Essai 3 (roul. 3) |
|---|---|---|---|
| 5 jours | x1,21 | – | x1,05 |
| 2 jours | x1,38 | x1,38 | x1,22 |
| 1 jour | x1,48 | x2,05 | x2,06 |
| à la casse | x5,0 | x5,5 | x7,1 |

## 1. Détection (même modèle que pour les pompes)

| Essai | Roulement cassé | Résultat |
|---|---|---|
| 2 | 1 | ✅ alerte **3 jours avant** la casse, **bon roulement** accusé, aucune fausse alerte |
| 1 | 3 et 4 | 🟡 bon roulement (3) accusé, mais alerte ouverte **22 jours** avant et jamais refermée : signe précoce possible (kurtosis), inutilisable tel quel |
| 3 | 3 | ❌ fausse alerte **33 jours** avant sur les roulements 2, 1, 4 : toute la machine a dérivé (température, lubrification…) |

## 2. Prévision du nombre de jours restants

| Essai | 1re prévision | Qualité de la date annoncée |
|---|---|---|
| 1 (roul. 3) | 3,9 j avant | annonce 5 à 7 j quand il reste 1 à 2 j |
| 2 (roul. 1) | 2,1 j avant | annonce 1 à 4,5 j quand il reste 0,5 à 2 j |
| 3 (roul. 3) | 1,7 j avant | annonce 4,5 j quand il reste 1,2 à 1,7 j |

- ✅ Une **dégradation est signalée 1,7 à 3,9 jours avant chaque casse**.
- ❌ **Le nombre de jours n'est pas fiable** : souvent trop optimiste (2 à 5 fois trop long), et la
  fourchette est trop étroite (la vraie date en sort souvent).

## Conclusions

1. **Sur le simulateur, la prévision était excellente parce que l'usure y était régulière.** Sur de vrais
   roulements, la dégradation est brutale et irrégulière : prolonger une tendance ne donne pas une date fiable.
2. **Promesse honnête aujourd'hui :** « alerte 2 à 3 jours avant la casse d'un roulement », pas
   « date de panne au jour près ».
3. **Problème confirmé sur données réelles :** une dérive de toute la machine provoque des fausses alertes
   (essai 3). C'est le chantier « modes de fonctionnement » déjà identifié.
4. **Piste d'amélioration la plus prometteuse :** l'analyse fréquentielle (spectre d'enveloppe, fréquences
   de défaut des roulements). Elle détecte un défaut de roulement plus tôt que le niveau global (RMS),
   mais demande des capteurs rapides (plusieurs kHz), ce que permet un accéléromètre sur ESP32.

Citation : J. Lee, H. Qiu, G. Yu, J. Lin, and Rexnord Technical Services (2007). IMS, University of
Cincinnati. "Bearing Data Set", NASA Prognostics Data Repository, NASA Ames Research Center, Moffett Field, CA.
