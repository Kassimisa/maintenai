"""Surveillance des machines en conditions réelles.

- un modèle par machine, appris sur SON fonctionnement normal, sauvegardé dans models/machines/ ;
- analyse d'un fichier de mesures -> liste d'alertes (début, fin, gravité, capteurs en cause) ;
- surveillance temps réel : une mesure par seconde via StreamMonitor.update().

Usage :
    python -m maintenai.anomaly.monitor train --machine pompe-01 --csv normal.csv
    python -m maintenai.anomaly.monitor check --machine pompe-01 --csv mesures.csv
    python -m maintenai.anomaly.monitor demo            # rejoue une expérience SKAB en temps réel

Format CSV : une colonne date/heure + une colonne numérique par capteur, 1 mesure par seconde,
séparateur détecté automatiquement (',' ou ';').
"""
import argparse
import json
import re
import time
from collections import deque
from pathlib import Path

import numpy as np
import pandas as pd

from maintenai.anomaly.model import SENSITIVITY, AnomalyDetector
from maintenai.config import MODELS_DIR, SENSOR_LABELS

MACHINES_DIR = MODELS_DIR / "machines"
LABEL_COLUMNS = {"anomaly", "changepoint"}  # étiquettes SKAB, jamais utilisées comme capteurs


# --- fichiers ----------------------------------------------------------------------------
def read_sensor_csv(path: Path) -> pd.DataFrame:
    """Lit un CSV de mesures : la colonne date/heure devient l'index."""
    df = pd.read_csv(path, sep=None, engine="python")
    time_col = next((c for c in df.columns if c.lower() in {"datetime", "timestamp", "time", "date"}),
                    df.columns[0])
    df[time_col] = pd.to_datetime(df[time_col], errors="coerce")
    if df[time_col].isna().all():
        raise ValueError(f"Colonne date/heure introuvable dans {path} (essayé : {time_col!r}).")
    return df.dropna(subset=[time_col]).set_index(time_col).sort_index()


def sensor_columns(df: pd.DataFrame) -> list[str]:
    """Colonnes numériques utilisables comme capteurs."""
    return [c for c in df.select_dtypes("number").columns if c not in LABEL_COLUMNS]


def model_path(machine: str) -> Path:
    if not re.fullmatch(r"[\w.-]+", machine):
        raise ValueError("Nom de machine : lettres, chiffres, '-', '_' ou '.' uniquement.")
    return MACHINES_DIR / f"{machine}.joblib"


def train_machine(machine: str, normal_df: pd.DataFrame, sensitivity: str = "equilibre",
                  sensors: list[str] | None = None) -> AnomalyDetector:
    detector = AnomalyDetector(sensors=sensors or sensor_columns(normal_df), sensitivity=sensitivity)
    detector.fit(normal_df)
    detector.save(model_path(machine))
    return detector


def load_machine(machine: str) -> AnomalyDetector:
    path = model_path(machine)
    if not path.exists():
        raise FileNotFoundError(f"Aucun modèle pour « {machine} ». Entraînez-le d'abord (commande train).")
    return AnomalyDetector.load(path)


# --- alertes -----------------------------------------------------------------------------
def top_sensors(shares: pd.Series, n: int = 3) -> list[dict]:
    best = shares.sort_values(ascending=False).head(n)
    return [{"sensor": s, "label": SENSOR_LABELS.get(s, s), "share": round(float(v), 2)}
            for s, v in best.items() if v > 0]


def find_alerts(detector: AnomalyDetector, df: pd.DataFrame, merge_gap: int = 30,
                skip: int = 0) -> list[dict]:
    """Regroupe les secondes en alerte en épisodes (deux épisodes à moins de `merge_gap` s
    sont fusionnés) et explique chacun. `skip` : lignes ignorées en début (apprentissage)."""
    scores = detector.score(df)
    flags = scores > detector.threshold
    flags[:skip] = False
    idx = np.flatnonzero(flags)
    if not len(idx):
        return []
    breaks = np.flatnonzero(np.diff(idx) > merge_gap)
    starts, ends = np.r_[idx[0], idx[breaks + 1]], np.r_[idx[breaks], idx[-1]]
    shares = detector.contributions(df)
    alerts = []
    for a, b in zip(starts, ends):
        peak = a + int(np.argmax(scores[a:b + 1]))
        alerts.append({
            "start": str(df.index[a]),
            "end": str(df.index[b]),
            "duration_s": int(b - a + 1),
            "severity": round(float(scores[peak] / detector.threshold), 2),
            "top_sensors": top_sensors(shares.iloc[a:b + 1].mean()),
        })
    return alerts


def describe_alert(alert: dict) -> str:
    """Phrase lisible par un technicien (et transmise à l'assistant IA)."""
    sensors = ", ".join(f"{s['label']} ({s['share']:.0%})" for s in alert["top_sensors"])
    return (f"Anomalie du {alert['start']} au {alert['end']} ({alert['duration_s']} s), "
            f"gravité x{alert['severity']} par rapport au seuil. Capteurs en cause : {sensors}.")


class StreamMonitor:
    """Surveillance temps réel : appeler update() à chaque nouvelle mesure (1 par seconde).

    Donne exactement le même score que l'analyse d'un fichier complet. Une alerte s'ouvre
    dès que le score lissé dépasse le seuil et se ferme après `merge_gap` secondes calmes.
    """

    def __init__(self, detector: AnomalyDetector, merge_gap: int = 30):
        self.detector = detector
        self.merge_gap = merge_gap
        self._rows: deque = deque(maxlen=detector.history_needed)
        self._raw: deque = deque(maxlen=max(detector.smooth, 1))
        self._calm = 0
        self.active: dict | None = None

    def update(self, timestamp, values: dict) -> dict:
        self._rows.append((pd.Timestamp(timestamp), values))
        buf = pd.DataFrame([v for _, v in self._rows], index=[t for t, _ in self._rows])
        self._raw.append(float(self.detector.raw_scores(buf)[-1]))
        score = float(np.mean(self._raw))
        alert = score > self.detector.threshold
        event = None
        if alert:
            self._calm = 0
            shares = self.detector.contributions(buf).iloc[-1]
            if self.active is None:
                self.active = {"start": str(buf.index[-1]), "severity": 0.0}
                event = "start"
            severity = round(score / self.detector.threshold, 2)
            if severity >= self.active["severity"]:  # explication prise au pic de la panne
                self.active["severity"] = severity
                self.active["top_sensors"] = top_sensors(shares)
        elif self.active is not None:
            self._calm += 1
            if self._calm >= self.merge_gap:
                self.active["end"] = str(buf.index[-1])
                event = "end"
        status = {"time": str(buf.index[-1]), "score": round(score, 3),
                  "threshold": round(self.detector.threshold, 3), "alert": bool(alert),
                  "event": event, "alert_info": dict(self.active) if self.active else None}
        if event == "end":
            self.active = None
        return status


# --- ligne de commande -------------------------------------------------------------------
def _cmd_train(args) -> None:
    df = read_sensor_csv(args.csv)
    sensors = args.sensors.split(",") if args.sensors else None
    det = train_machine(args.machine, df, args.sensitivity, sensors)
    print(f"Modèle « {args.machine} » entraîné sur {len(df)} mesures, {len(det.sensors)} capteurs "
          f"({', '.join(det.sensors)}).\nSensibilité : {args.sensitivity} · enregistré dans "
          f"{model_path(args.machine)}")


def _cmd_check(args) -> None:
    det = load_machine(args.machine)
    alerts = find_alerts(det, read_sensor_csv(args.csv))
    if not alerts:
        print("✅ Aucune anomalie détectée.")
    for a in alerts:
        print("⚠️ " + describe_alert(a))
    if args.out:
        Path(args.out).write_text(json.dumps(alerts, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Alertes enregistrées dans {args.out}")


def _cmd_demo(args) -> None:
    from maintenai.anomaly.data import list_experiments, load_file

    path = list_experiments()[args.group][args.number]
    df = load_file(path)
    det = AnomalyDetector(sensitivity=args.sensitivity).fit(df.iloc[:400])
    print(f"Démo : {args.group}/{path.name} · apprentissage sur 400 s · surveillance de {len(df) - 400} s\n")
    mon = StreamMonitor(det)
    for ts, row in df.iterrows():
        status = mon.update(ts, row[list(det.sensors)].to_dict())
        if ts < df.index[400]:
            continue  # période d'apprentissage : le flux remplit l'historique, sans affichage
        if status["event"] == "start":
            sensors = ", ".join(f"{s['label']} ({s['share']:.0%})" for s in status["alert_info"]["top_sensors"])
            print(f"⚠️  {status['time']}  ALERTE  · capteurs en cause : {sensors}")
        elif status["event"] == "end":
            print(f"✅ {status['time']}  retour à la normale (gravité max x{status['alert_info']['severity']})")
        if args.speed:
            time.sleep(1 / args.speed)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("train", help="apprend le fonctionnement normal d'une machine")
    p.add_argument("--machine", required=True)
    p.add_argument("--csv", required=True, type=Path, help="mesures SANS panne")
    p.add_argument("--sensitivity", choices=SENSITIVITY, default="equilibre")
    p.add_argument("--sensors", help="capteurs à utiliser, séparés par des virgules (défaut : tous)")
    p.set_defaults(func=_cmd_train)

    p = sub.add_parser("check", help="analyse un fichier de mesures et liste les alertes")
    p.add_argument("--machine", required=True)
    p.add_argument("--csv", required=True, type=Path)
    p.add_argument("--out", help="fichier JSON des alertes")
    p.set_defaults(func=_cmd_check)

    p = sub.add_parser("demo", help="rejoue une expérience SKAB comme un flux temps réel")
    p.add_argument("--group", default="valve1", choices=["valve1", "valve2", "other"])
    p.add_argument("--number", type=int, default=0)
    p.add_argument("--sensitivity", choices=SENSITIVITY, default="equilibre")
    p.add_argument("--speed", type=float, default=0, help="mesures par seconde affichées (0 = max)")
    p.set_defaults(func=_cmd_demo)

    args = parser.parse_args()
    try:
        args.func(args)
    except (ValueError, FileNotFoundError) as exc:
        parser.exit(1, f"Erreur : {exc}\n")


if __name__ == "__main__":
    main()
