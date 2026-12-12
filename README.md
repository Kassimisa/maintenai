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

Prérequis : Python 3.10+ et [Ollama](https://ollama.com) pour l'assistant.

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

### Tableau de bord de surveillance

```bash
python -m maintenai.gateway          # puis ouvrir http://127.0.0.1:8000
```

Une page web servie par la passerelle, sans connexion internet : liste des machines et leur état (apprentissage, normal, attention, alerte, hors ligne), **santé en %**, score d'anomalie avec les seuils, 8 capteurs en direct (le capteur en cause passe en rouge), historique des alertes avec **acquittement** par le technicien, bouton **réapprendre** après une réparation.

| État | Signification |
|---|---|
| 🔵 Apprentissage | La passerelle apprend le fonctionnement normal (400 premières mesures) |
| 🟢 Normal | Santé > 50 % |
| 🟠 Attention | Pré-alerte : la machine dépasse tout ce qui a été vu en marche normale (score > 0,75 × seuil) |
| 🔴 Alerte | Score au-dessus du seuil : capteurs en cause affichés |
| ⚪ Hors ligne | Plus aucune mesure depuis 10 s (capteur ou réseau) |

### Simulateur de machine (tester sans usine)

```bash
# voir ce que la machine virtuelle envoie, sans rien lancer d'autre
python -m maintenai.simulator.send --dry-run --fault vanne@60:60

# chaîne complète : terminal 1 = passerelle, terminal 2 = machine virtuelle
python -m maintenai.gateway
python -m maintenai.simulator.send --machine pompe-01 --speed 20 --fault vanne@500:120 --fault surchauffe@800:200
```

Pannes simulables : `vanne`, `desequilibre`, `cavitation`, `surchauffe`, `capteur` (format `type@début:durée`, en secondes). `--source skab` rejoue une vraie expérience SKAB, `--out mesures.csv` enregistre les mesures.

### 2. Assistant IA

```bash
ollama pull nomic-embed-text                 # modèle d'embeddings
ollama pull qwen3.5:9b                       # modèle de chat (ou un autre, voir plus bas)
# copiez des manuels PDF dans data/manuals/
python -m maintenai.assistant.ingest
python -m maintenai.assistant.rag "La pompe vibre anormalement, que vérifier ?"
```

Changer de modèle : variables d'environnement `MAINTENAI_CHAT_MODEL`, `MAINTENAI_EMBED_MODEL`, `OLLAMA_URL`.

### 3. Démo

```bash
streamlit run app/streamlit_app.py
```

### Tests

```bash
pytest
```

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
| Isolation Forest (référence de départ) | 0.73 | 0.50 | 0.59 | 33/34 | 6 s | 56 |
| Autoencodeur (réseau de neurones) | 0.64 | 0.95 | 0.77 | 33/34 | 0 s | 4.8 |
| PCA | 0.74 | 0.87 | 0.80 | 34/34 | 18 s | 2.1 |
| Mahalanobis · sensible | 0.77 | 0.86 | 0.81 | 33/34 | 21 s | 0.9 |
| **Mahalanobis · équilibré (défaut)** | **0.82** | **0.80** | **0.81** | **32/34** | **28 s** | **0.9** |
| Mahalanobis · précis | **0.89** | 0.65 | 0.75 | 29/34 | 58 s | **0** |

*Précision / rappel / F1 : calculés seconde par seconde. Fausses alertes / heure : épisodes d'alerte sans panne en cours ni terminée depuis moins de 2 minutes (la machine met du temps à revenir à la normale).*

Modèle retenu : **distance de Mahalanobis** sur les capteurs + moyennes/écarts-types glissants à **deux échelles** (10 s et 30 s), score lissé sur 15 s, seuil = 1,5 × le score le plus élevé observé pendant l'apprentissage. Chaque alerte indique **les capteurs en cause** (part de chaque capteur dans le score).

**Ce qu'on en retient :**
- **F1 : 0.59 → 0.81 et précision : 0.73 → 0.82** par rapport à la référence de départ. Le gain vient de trois idées : tenir compte des **corrélations entre capteurs** (courant, débit et pression varient ensemble sur une pompe saine), regarder **deux échelles de temps**, et **lisser le score** pour ignorer les pics isolés.
- **Résultat vérifié** : en réglant les paramètres sur la moitié des expériences et en testant sur l'autre moitié, on obtient encore F1 = 0.81 (précision 0.78) et, en profil précis, une précision de 0.89. Le gain n'est pas dû à un sur-ajustement.
- **La sensibilité est un choix métier** : l'usine choisit entre rater le moins de pannes (*sensible*) et ne presque jamais déranger le technicien pour rien (*précis*).
- **D'où viennent les « fausses alertes » restantes ?** 60 % tombent dans les 2 minutes qui suivent la fin d'une panne : la pompe n'est pas encore revenue à la normale, l'alerte est donc justifiée en pratique. Vues par le technicien, il reste **moins d'une fausse alerte par heure**.
- **Limite connue :** sur ce jeu de données, un F1 seconde par seconde au-delà de ~0.81 n'est pas atteignable avec cette approche (étiquettes au début/fin exacts de chaque manipulation, alors que la machine réagit avec retard). Deux pannes très discrètes sont manquées en profil équilibré (`other/2`, `other/4`) ; le profil sensible récupère `other/2`.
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
