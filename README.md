# 🔧 MaintenAI

**Un copilote IA pour les techniciens de maintenance industrielle.**

MaintenAI aide les PME industrielles à réduire les arrêts imprévus :

1. **Détection d'anomalies** : le système apprend le fonctionnement normal d'une machine à partir de ses capteurs (vibration, courant, pression, température, débit) et lève une alerte quand le comportement s'en écarte, avant la panne.
2. **Assistant IA** : le technicien pose ses questions en français ; l'assistant répond pas à pas à partir des manuels techniques de l'usine et **cite ses sources** (fichier, page).
3. **Les deux sont reliés** : une alerte machine peut être transmise à l'assistant pour obtenir les vérifications recommandées.

> Projet de la **Team Kaizen** · programme **UM6P Explorer** (cohorte Fall 2026).

---

## Le problème

| | |
|---|---|
| ⚠️ Pannes imprévues | Maintenance surtout réactive : chaque arrêt bloque la production |
| 🐢 Diagnostic lent | Il dépend de quelques techniciens seniors |
| 📚 Documentation dispersée | Manuels papier, PDF, Excel, mémoire des équipes |

Détails business : [docs/lean_canvas.md](docs/lean_canvas.md) · Feuille de route : [docs/roadmap.md](docs/roadmap.md)

---

## Architecture

```
 Capteurs machine ──► Détection d'anomalies ──► Alerte
 (vibration, courant,   (Mahalanobis +              │
  pression, débit…)      fenêtres glissantes)       ▼
                                             Assistant IA (RAG) ◄── Manuels PDF indexés
                                             Ollama en local          (source + page)
                                                    │
                                                    ▼
                                         Interface Streamlit (démo)
```

```
maintenai/
├── app/streamlit_app.py        # démo : surveillance + assistant
├── maintenai/
│   ├── config.py               # chemins, capteurs, modèles Ollama
│   ├── anomaly/
│   │   ├── data.py             # chargement SKAB
│   │   ├── features.py         # moyennes / écarts-types glissants
│   │   ├── model.py            # AnomalyDetector (Mahalanobis, PCA, autoencodeur, Isolation Forest)
│   │   ├── train.py            # entraînement, évaluation, comparaison des méthodes
│   │   └── monitor.py          # usage réel : modèle par machine, alertes expliquées, temps réel
│   ├── gateway.py              # passerelle : reçoit les mesures, surveille, sert le tableau de bord
│   ├── dashboard/index.html    # tableau de bord web (sans dépendance internet)
│   ├── simulator/              # machine virtuelle : pompe simulée + envoi des mesures
│   └── assistant/
│       ├── ollama_client.py    # API locale Ollama
│       ├── ingest.py           # PDF → morceaux → embeddings
│       └── rag.py              # recherche + réponse avec sources
├── scripts/
│   ├── download_skab.py        # télécharge le jeu de données
│   └── plot_experiment.py      # graphique d'une expérience
├── docs/                       # Lean Canvas, feuille de route
├── data/                       # données (non versionnées, voir data/README.md)
├── results/                    # métriques de référence
└── tests/
```

---

## Installation

**En usine (Windows)** : `powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Service`
installe tout, télécharge les modèles d'IA locale, vérifie avec les tests et démarre MaintenAI automatiquement.
Guide complet pour l'usine : [docs/GUIDE_UTILISATEUR.md](docs/GUIDE_UTILISATEUR.md) · sauvegarde :
`scripts\backup.ps1` · versions : [CHANGELOG.md](CHANGELOG.md).

Pour développer : Python 3.10+ et [Ollama](https://ollama.com) pour l'assistant.

```bash
git clone https://github.com/<votre-compte>/maintenai.git
cd maintenai
python -m venv .venv
.venv\Scripts\activate          # Windows  (Linux/Mac : source .venv/bin/activate)
pip install -r requirements.txt
```

## Utilisation

### 1. Détection d'anomalies

```bash
python scripts/download_skab.py              # télécharge SKAB (~35 fichiers CSV)
python -m maintenai.anomaly.train            # entraîne et évalue
python -m maintenai.anomaly.train --compare  # compare méthodes et sensibilités
python -m maintenai.anomaly.monitor demo     # rejoue une expérience comme un flux temps réel
python scripts/plot_experiment.py valve1 0   # graphique d'une expérience
```

### Surveiller une vraie machine

Fichier CSV : une colonne date/heure + une colonne par capteur, **1 mesure par seconde** (séparateur `,` ou `;` détecté automatiquement). Tous les capteurs numériques sont utilisés, quels que soient leurs noms.

```bash
# 1. apprendre le fonctionnement normal (données SANS panne, idéalement plusieurs heures)
python -m maintenai.anomaly.monitor train --machine pompe-01 --csv normal.csv --sensitivity equilibre
# 2. analyser de nouvelles mesures
python -m maintenai.anomaly.monitor check --machine pompe-01 --csv mesures.csv --out alertes.json
```

Exemple de sortie :

```
⚠️ Anomalie du 2020-03-09 16:27:26 au 2020-03-09 16:33:22 (274 s), gravité x17.5 par rapport au seuil.
   Capteurs en cause : Débit (L/min) (94%), Température fluide (°C) (2%), Vibration 2 (g) (1%).
```

En temps réel (passerelle capteurs, MQTT…) :

```python
from maintenai.anomaly.monitor import StreamMonitor, load_machine

monitor = StreamMonitor(load_machine("pompe-01"))
status = monitor.update(timestamp, {"Current": 2.41, "Pressure": 0.12, ...})  # 1 fois par seconde
if status["event"] == "start":
    print("ALERTE", status["alert_info"]["top_sensors"])
```

### Plateforme de surveillance (passerelle + tableau de bord)

```bash
python -m maintenai.gateway          # puis ouvrir http://127.0.0.1:8000
```

Au **premier lancement**, la page demande de créer le compte administrateur (uniquement depuis l'ordinateur où tourne la passerelle). Tout est enregistré dans une base **SQLite** (`data/maintenai.db`) : mesures, alertes, réglages, comptes, journal des actions. Aucune connexion internet n'est nécessaire.

| Fonction | Détail |
|---|---|
| **Surveillance** | État de chaque machine, **santé en %**, score d'anomalie, capteurs en direct, capteurs en cause et vérifications conseillées, prévision de panne |
| **Régimes de marche et arrêts** | L'IA apprend chaque régime (ex. 100 % et 60 % de charge) et reconnaît l'arrêt : ni un arrêt ni un changement de charge ne déclenchent d'alerte. Après un changement, elle attend que la machine se stabilise (durée apprise, y compris pour les températures) |
| **Comptes** | Administrateur (tout) et technicien (consulter, acquitter). Mots de passe hachés (PBKDF2), session de 12 h, blocage après 5 essais |
| **Acquittement** | Au nom du compte connecté, avec date et heure |
| **Notifications** | E-mail (SMTP) et webhook (n8n, Slack, Teams…) : nouvelle alerte, alerte réapparue, capteur figé, panne prévue, machine hors ligne. Bouton « Envoyer un test » |
| **Réglages par machine** | Nom, emplacement, sensibilité, durée d'apprentissage, limites critiques (prévision) |
| **Rapport de maintenance** | Par machine : disponibilité, temps en alerte, santé moyenne, alertes, délai de prise en charge. Export Excel et impression PDF |
| **Connexion des capteurs** | Chaque capteur envoie ses mesures avec une **clé d'appareil** (Réglages → Connexion des capteurs), remplaçable en un clic |
| **Journal** | Qui a acquitté, réappris, modifié un réglage, créé un compte |

| État | Signification |
|---|---|
| 🟣 Apprentissage | La passerelle apprend le fonctionnement normal |
| 🟢 Normal | Santé > 50 % |
| 🟠 Attention | Pré-alerte : la machine dépasse tout ce qui a été vu en marche normale |
| 🔴 Alerte | Score au-dessus du seuil : capteurs en cause affichés |
| ⚫ À l'arrêt | Arrêt reconnu : pas d'alerte (une alerte déjà ouverte reste ouverte) |
| 🔵 Stabilisation | Changement de régime en cours : la machine n'est pas jugée quelques minutes |
| ⚪ Hors ligne | Plus aucune mesure (capteur ou réseau) |

**Durée d'apprentissage :** au moins **30 min** si la machine change de charge ou s'arrête (idéal : quelques heures couvrant une journée de production). En dessous, le tableau de bord l'indique. Mesuré sur le simulateur : 0 fausse alerte avec 30 min et plus.

### Prévision de panne (combien de jours avant la panne ?)

Quand un indicateur se dégrade progressivement (vibrations qui montent, débit qui baisse…), la passerelle estime **dans combien de jours il atteindra sa limite critique**, avec une fourchette :

> 📉 Panne probable dans **9,4 jours** (entre 8,3 et 11 jours) · Vibration 2 : 0,287 g → limite 0,350 g · dégradation accélérée

Méthode : moyenne horaire de chaque capteur → tendance des 7 derniers jours (droite, ou courbe accélérée si l'usure s'aggrave de plus en plus vite) → prolongée jusqu'à la limite critique (`CRITICAL_LIMITS` dans `maintenai/config.py`, à régler avec les valeurs du constructeur) → fourchette par propagation de l'incertitude. Aucune prévision n'est donnée tant qu'aucun indicateur n'a réellement quitté sa valeur normale : une machine saine ne reçoit pas de date de panne.

```bash
# usure d'un roulement à partir du 2e jour, panne au 22e jour (1 mesure toutes les 2 min, ~5 min de démo)
python -m maintenai.simulator.send --machine pompe-02 --speed 0 --step 120 --duration 25j --fault roulement@2j:20j
```

Résultats sur usure simulée (2 types x 3 essais) : panne annoncée **13 jours à l'avance**, erreur médiane **0,5 jour** sur les 10 derniers jours, vraie date dans la fourchette **92 %** du temps, **aucune** fausse prévision sur machine saine.

⚠️ **Validation sur vraies pannes (NASA / IMS, 3 roulements usés jusqu'à la casse) :** une dégradation est signalée **1,7 à 3,9 jours avant chaque casse**, mais **le nombre de jours annoncé n'est pas fiable** (souvent 2 à 5 fois trop long) : sur de vrais roulements, la vibration reste presque normale pendant des semaines puis explose en 1 à 3 jours. La promesse honnête est donc « alerte quelques jours avant », pas « date de panne au jour près ». Détails : [results/nasa_validation.md](results/nasa_validation.md).

### Simulateur de machine (tester sans usine)

```bash
# voir ce que la machine virtuelle envoie, sans rien lancer d'autre
python -m maintenai.simulator.send --dry-run --fault vanne@60:60

# chaîne complète : terminal 1 = passerelle, terminal 2 = machine virtuelle
python -m maintenai.gateway
python -m maintenai.simulator.send --machine pompe-01 --speed 20 --fault vanne@500:120 --fault surchauffe@800:200

# machine qui change de charge et s'arrête : 20 min à 100 %, 10 min à 60 %, 5 min d'arrêt, en boucle
python -m maintenai.simulator.send --machine pompe-03 --speed 20 --modes 1:20min,0.6:10min,0:5min --fault desequilibre@2h:10min
```

Le simulateur lit tout seul la clé d'appareil (`data/device_key.txt`, écrite par la passerelle).

Pannes simulables : `vanne`, `desequilibre`, `cavitation`, `surchauffe`, `capteur` (soudaines), `roulement`, `encrassement` (usures lentes jusqu'à la panne). Format `type@début:durée`, en secondes ou avec unité (`15min`, `6h`, `20j`) ; `--step 120` = une mesure toutes les 2 minutes de temps simulé. `--source skab` rejoue une vraie expérience SKAB, `--out mesures.csv` enregistre les mesures.

### 2. Assistant de diagnostic guidé

Dans le tableau de bord, menu **Assistant de diagnostic** (ou bouton **Diagnostiquer** sur une alerte) :

1. le technicien décrit le problème avec ses mots (« la pompe vibre et fait un bruit de gravier ») ;
   fautes d'orthographe, abréviations et négations sont comprises ; si la machine est en alerte,
   les capteurs en cause sont pris en compte automatiquement ;
2. l'assistant pose **une question à la fois**, toujours celle qui départage le mieux les causes
   restantes (gain d'information), avec un « Comment vérifier ? » pour chaque question ;
3. la liste des **causes possibles** se met à jour à chaque réponse ;
4. quand une cause domine : **procédure de réparation, consignes de sécurité, durée indicative** ;
   si ce n'est pas réparé, la cause est écartée et la recherche continue ; sinon, passage au responsable ;
5. chaque diagnostic terminé est **enregistré comme intervention** (qui, quand, symptômes, vérifications,
   cause) et favorise cette cause la prochaine fois sur la même machine.

Le raisonnement suit une base de connaissances de dépannage (`maintenai/assistant/kb.py` : 9 symptômes,
16 causes, 28 vérifications pour pompe centrifuge + moteur) : rapide, sans invention, et vérifiable.
Le modèle de langage **local** (Ollama, rien ne sort de l'usine) répond seulement aux **questions libres**
du technicien (« c'est quoi la cavitation ? »), réponse marquée « à vérifier ». Sans Ollama, le diagnostic
guidé fonctionne quand même.

Évaluation avec des techniciens simulés (`python scripts/assistant_eval.py` ; 640 diagnostics,
10 % de réponses incertaines ou fausses) :

| Mesure | Résultat |
|---|---|
| Bonne cause proposée en premier | **77 %** |
| Réparé en 2 propositions au plus | **90 %** |
| Réparé au final | **94 %** |
| Questions posées en moyenne | **4,0** |
| Descriptions de terrain comprises | **20/20** |

⚠️ Ces chiffres mesurent la logique de l'assistant face à sa propre base, pas sa justesse sur de vraies
pannes : à valider avec des techniciens et l'historique d'interventions d'une usine pilote.

#### Connaissance tirée de données réelles

- **Tableaux de dépannage officiels des constructeurs**, transcrits ligne par ligne dans
  `maintenai/assistant/manual_kb.py` : pompes Grundfos NK/NKG (p. 44-46) et CR/CRI/CRN (p. 35-36), pompe
  verticale Goulds VIC (p. 25-26), moteurs WEG (p. 53-54) et ABB (p. 20-21), roulements SKF (p. 44-63) :
  **160 lignes « défaut → cause → remède »**. La base a été corrigée partout où un constructeur la contredisait
  (liens manquants, cause « défaut interne du moteur (bobinage) » et vérifications ajoutées : sens de
  rotation, tuyauteries qui tirent sur la pompe, isolement du bobinage).
  Résultat : **160/160 lignes couvertes et cohérentes** (test automatique).
- Chaque diagnostic affiche **« ✅ Confirmé par le constructeur »** avec la page et la ligne exacte du manuel.
- **Cas réels** : 18 621 ordres de travail réels sur des pompes (UWA, engins miniers) ; pour chaque cause,
  le nombre de cas et des exemples (`python scripts/build_real_cases.py`). Ce sont surtout des pompes
  hydrauliques : on n'en tire pas de pourcentages, seulement des exemples.

En terminal : `python -m maintenai.assistant.diagnose` · vérification constructeur : `python -m maintenai.assistant.manual_kb`.

#### Données publiques de maintenance

`data/public_maintenance/` (non publié : chaque jeu garde sa licence) contient ≈ 700 000 ordres de travail
réels (UWA), des comptes rendus annotés par des experts en modes de défaillance ISO 14224 (FMC-MWO2KG,
MaintIE), un corpus d'abréviations de techniciens (MaintNorm), l'ontologie ISO 14224 et 2 667 questions
d'experts capteurs ↔ défaillances (FailureSensorIQ, IBM AssetOpsBench). `python scripts/public_data_report.py`
produit `results/public_data_report.md` : inventaire, compréhension de vrais comptes rendus (anglais), ce qui
casse vraiment sur les pompes, et modes de défaillance par machine (pompe, moteur, compresseur, ventilateur).

#### Manuels constructeurs

Neuf documents officiels, téléchargés sur les sites des constructeurs, sont dans `data/manuals/` (non publiés
sur GitHub, ~41 Mo, 1 153 extraits indexés dans la **base vectorielle Qdrant** locale, `data/qdrant/`) : pompes Grundfos NK/NKG, NB/NBG, CR/CRI/CRN (+ instructions de
réparation), CRK/MTR, pompe verticale Goulds VIC ; moteurs WEG et ABB basse tension ; guide SKF
« Bearing damage and failure analysis » (analyse des défaillances de roulements, 106 pages). Une fois indexés (commandes ci-dessous), chaque diagnostic
affiche **« 📖 manuel, page N »** (lien qui ouvre le PDF à la bonne page), et le modèle local cite le manuel
quand il répond à une question libre. Les manuels étant en anglais, la recherche utilise les termes anglais
de la base de connaissances.

```bash
ollama pull nomic-embed-text                 # modèle d'embeddings
ollama pull qwen3.5:9b                       # modèle de chat (ou un autre, voir plus bas)
# copiez des manuels PDF dans data/manuals/ (ou ajoutez-les depuis Réglages → Documentation technique)
python -m maintenai.assistant.ingest         # indexation incrémentale (seuls les PDF nouveaux ou modifiés)
python -m maintenai.assistant.rag "La pompe vibre anormalement, que vérifier ?"
```
La passerelle indexe aussi les nouveaux manuels toute seule au démarrage. Qdrant tourne en mode local
(fichiers dans `data/qdrant/`, aucun serveur à installer) ; sans Qdrant, la recherche revient à l'index numpy.

#### Historique de maintenance de l'usine (GMAO)

**Réglages → Historique de maintenance → Importer** : export CSV ou Excel de la GMAO (SAP PM, Maximo, CARL…),
colonnes reconnues en français et en anglais (modèle : `docs/modele_export_GMAO.csv`). Chaque ordre de
travail est rattaché à une cause de la base et indexé dans Qdrant (collection `historique`). Pendant un
diagnostic, l'assistant affiche **« 📋 Cas similaires dans votre historique »** (même machine d'abord, même
cause) et classe plus haut les causes qui reviennent souvent sur la machine. Testé avec 300 ordres de travail
réels (UWA) : import en 8 s, colonnes reconnues automatiquement.

Changer de modèle : variables d'environnement `MAINTENAI_CHAT_MODEL`, `MAINTENAI_EMBED_MODEL`, `OLLAMA_URL`.

### Démo en un clic

```powershell
powershell -ExecutionPolicy Bypass -File scripts\demo.ps1
```
Lance la passerelle, une pompe qui tombe en panne et un compresseur sain, puis ouvre le tableau de bord.
Déroulé de présentation et chiffres à citer : [docs/DEMO.md](docs/DEMO.md).

### 3. Démo Streamlit (ancienne)

```bash
streamlit run app/streamlit_app.py
```

### Tests et contrôle qualité

```bash
pytest                               # 93 tests automatiques
python scripts/quality_check.py      # contrôle qualité complet (~2 min), rapport dans results/quality_report.md
```

Le contrôle qualité compare 23 mesures à des objectifs chiffrés : tests automatiques, banc d'essai SKAB (précision, rappel, pannes détectées, délai, fausses alertes), 5 types de pannes simulées x 3 essais (détection, bon capteur accusé, délai), 6 h de machine saine (fausses alertes), vitesse en temps réel (≈ 9 ms par mesure, soit plus de 100 machines par passerelle), prévision de panne sur usure lente (jours d'avance, erreur, fourchette, fausses prévisions, une seule alerte par usure) et **régimes de marche** (charge variable et arrêts : fausses alertes, 9 pannes à différentes charges, alerte maintenue pendant un arrêt).

---

## Résultats actuels (référence)

Jeu de données : **SKAB** (pompe à eau, 8 capteurs, 34 expériences avec anomalies étiquetées).
Protocole : pour chaque expérience, le modèle apprend sur les 400 premières secondes (fonctionnement normal), puis surveille la suite.

### Comparaison des méthodes

```bash
python -m maintenai.anomaly.train --compare
```

| Méthode | Précision | Rappel | F1 | Pannes détectées | Délai médian | Fausses alertes / heure |
|---|---|---|---|---|---|---|
| Isolation Forest (référence de départ) | 0.69 | 0.58 | 0.63 | 34/34 | 3 s | 78 |
| Autoencodeur (réseau de neurones) | 0.78 | 0.83 | 0.81 | 32/34 | 33 s | 0.76 |
| PCA | 0.79 | 0.83 | 0.81 | 32/34 | 29,5 s | 1.36 |
| Mahalanobis · sensible | 0.74 | **0.89** | 0.81 | **34/34** | **21,5 s** | 1.82 |
| **Mahalanobis · équilibré (défaut)** | **0.79** | **0.83** | **0.81** | **32/34** | **28 s** | **0.61** |
| Mahalanobis · précis | **0.85** | 0.71 | 0.77 | 30/34 | 48,5 s | 0.91 |

*Précision / rappel / F1 : calculés seconde par seconde. Fausses alertes / heure : épisodes d'alerte sans panne en cours ni terminée depuis moins de 2 minutes (la machine met du temps à revenir à la normale).*

Modèle retenu : **distance de Mahalanobis** sur les capteurs + moyennes/écarts-types glissants à **deux échelles** (10 s et 30 s), score lissé sur 15 s. Seuil = le score le plus élevé observé pendant l'apprentissage × une marge qui dépend de la sensibilité **et de la durée d'apprentissage** (×6 après 400 s, ×2 après 1 h, ×1,5 après 6 h : plus le modèle a vu de données, moins il a besoin de marge). Chaque alerte indique **les capteurs en cause** (part de chaque capteur dans le score).
Une règle dédiée détecte aussi les **capteurs figés** (capteur qui ne varie presque plus pendant 30 s par rapport à son bruit habituel : bloqué, débranché, câble coupé), invisibles pour un modèle statistique.

*Correction de décembre 2026 :* les premières mesures de chaque apprentissage (fenêtres glissantes incomplètes) gonflaient le seuil d'environ 7 fois. Elles sont maintenant écartées et les marges ont été recalibrées ; les chiffres ci-dessus sont ceux de la version corrigée (l'ancien tableau affichait F1 0.81, précision 0.81, 32/34 pannes, 0.9 fausse alerte/h).

**Ce qu'on en retient :**
- **F1 : 0.63 → 0.81 et fausses alertes : 78 → 0.61 par heure** par rapport à la référence de départ. Le gain vient de trois idées : tenir compte des **corrélations entre capteurs** (courant, débit et pression varient ensemble sur une pompe saine), regarder **deux échelles de temps**, et **lisser le score** pour ignorer les pics isolés.
- **Résultat vérifié** : en réglant les paramètres sur la moitié des expériences et en testant sur l'autre moitié, on obtenait encore F1 = 0.81 (précision 0.78) avec la version précédente (à refaire sur la version corrigée). Le gain n'est pas dû à un sur-ajustement.
- **La sensibilité est un choix métier** : l'usine choisit entre rater le moins de pannes (*sensible*) et ne presque jamais déranger le technicien pour rien (*précis*).
- **D'où viennent les « fausses alertes » restantes ?** 60 % tombent dans les 2 minutes qui suivent la fin d'une panne : la pompe n'est pas encore revenue à la normale, l'alerte est donc justifiée en pratique. Vues par le technicien, il reste **moins d'une fausse alerte par heure**.
- **Limite connue :** sur ce jeu de données, un F1 seconde par seconde au-delà de ~0.81 n'est pas atteignable avec cette approche (étiquettes au début/fin exacts de chaque manipulation, alors que la machine réagit avec retard). Deux pannes très discrètes sont manquées en profil équilibré ; le profil sensible les détecte toutes (34/34).
- Apprendre le comportement normal **de chaque machine** reste indispensable : un modèle unique appris ailleurs donne 84 % de fausses alertes (protocole global). Avec quelques heures de données normales au lieu de 400 secondes, les fausses alertes baisseront encore.

Fichiers : [results/comparison_per-file.json](results/comparison_per-file.json), [results/metrics_per-file.json](results/metrics_per-file.json), [results/metrics_global.json](results/metrics_global.json)

---

## Données

Voir [data/README.md](data/README.md) : sources (SKAB, MetroPT-3, AI4I), licences et critères d'une bonne donnée.
Les données des clients pilotes sont confidentielles et ne sont **jamais** versionnées.

## Équipe

**Team Kaizen** : [Prénom Nom] · Maryam ELALAMI

## Licence

À définir. Note : SKAB est distribué sous GPL-3.0 ; ce dépôt ne contient pas ses données, il les télécharge.
