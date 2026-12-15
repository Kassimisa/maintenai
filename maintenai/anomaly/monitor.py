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

import joblib
import numpy as np
import pandas as pd

from maintenai.anomaly.model import SENSITIVITY, AnomalyDetector
from maintenai.anomaly.modes import STOPPED, ModeDetector, ModeTracker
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


def make_detector(normal_df: pd.DataFrame, sensitivity: str = "equilibre",
                  sensors: list[str] | None = None, **mode_options) -> ModeDetector:
    """Détecteur d'une vraie machine : un « normal » par régime de marche, arrêts reconnus."""
    return ModeDetector(sensors=sensors or sensor_columns(normal_df), sensitivity=sensitivity,
                        **mode_options).fit(normal_df)


def train_machine(machine: str, normal_df: pd.DataFrame, sensitivity: str = "equilibre",
                  sensors: list[str] | None = None, **mode_options) -> ModeDetector:
    detector = make_detector(normal_df, sensitivity, sensors, **mode_options)
    detector.save(model_path(machine))
    return detector


def load_machine(machine: str) -> AnomalyDetector | ModeDetector:
    path = model_path(machine)
    if not path.exists():
        raise FileNotFoundError(f"Aucun modèle pour « {machine} ». Entraînez-le d'abord (commande train).")
    model = joblib.load(path)
    if not isinstance(model, (AnomalyDetector, ModeDetector)):
        raise TypeError(f"{path} ne contient pas un modèle MaintenAI.")
    return model


# --- alertes -----------------------------------------------------------------------------
def top_sensors(shares: pd.Series, n: int = 3) -> list[dict]:
    best = shares.sort_values(ascending=False).head(n)
    return [{"sensor": s, "label": SENSOR_LABELS.get(s, s), "share": round(float(v), 2)}
            for s, v in best.items() if v > 0]


# Hystérésis : une alerte s'ouvre au-dessus du seuil, mais ne se referme que lorsque le score
# est redescendu SOUS le niveau d'attention (0,75 x seuil) pendant `merge_gap` mesures. Sans
# cela, une usure lente dont le score oscille autour du seuil ouvre et ferme des dizaines
# d'alertes pour un seul et même problème.
RELEASE_RATIO = 0.75
# Regroupement : un même problème (mêmes capteurs en cause) qui réapparaît moins de 48 h après
# la fin de son alerte rouvre cette alerte au lieu d'en créer une nouvelle (début d'usure : la
# machine fait des allers-retours autour du seuil pendant des jours). Après une réparation
# (réapprentissage), on repart de zéro : voir `repaired` dans la passerelle.
REGROUP_S = 48 * 3600


def same_problem(previous: dict, new_top: list[dict], gap_s: float) -> bool:
    """Vrai si la nouvelle alerte prolonge la précédente (délai court, capteurs en commun)."""
    if previous.get("end") is None or previous.get("repaired") or gap_s > REGROUP_S or gap_s < 0:
        return False
    old = {s["sensor"] for s in previous.get("top_sensors", [])[:2]}
    return bool(old & {s["sensor"] for s in new_top[:2]})


def group_alerts(alerts: list[dict]) -> list[dict]:
    """Fusionne les réapparitions d'un même problème (voir REGROUP_S)."""
    out: list[dict] = []
    for a in alerts:
        prev = out[-1] if out else None
        gap = (pd.Timestamp(a["start"]) - pd.Timestamp(prev["end"])).total_seconds() if prev else None
        if prev and same_problem(prev, a["top_sensors"], gap):
            if a["severity"] >= prev["severity"]:  # explication prise au pic
                prev.update(severity=a["severity"], top_sensors=a["top_sensors"])
            prev["frozen"] = sorted(set(prev["frozen"]) | set(a["frozen"]))
            prev["end"] = a["end"]
            prev["occurrences"] += 1
            prev["duration_s"] = int((pd.Timestamp(prev["end"]) - pd.Timestamp(prev["start"])).total_seconds())
        else:
            out.append({**a, "occurrences": 1})
    return out


def alert_episodes(scores: np.ndarray, threshold: float, merge_gap: int = 30, skip: int = 0,
                   release: float = RELEASE_RATIO, blind: np.ndarray | None = None) -> list[tuple[int, int]]:
    """(début, fin) de chaque épisode d'alerte, en indices de lignes.
    `blind` : mesures non jugées (arrêt, stabilisation) : l'état de l'alerte n'y change pas."""
    episodes, start, last, calm = [], None, 0, 0
    for i in range(skip, len(scores)):
        if blind is not None and blind[i]:
            continue
        s = scores[i]
        if start is None:
            if s > threshold:
                start, last, calm = i, i, 0
            continue
        if s > release * threshold:
            calm, last = 0, i
        else:
            calm += 1
            if calm >= merge_gap:
                episodes.append((start, last))
                start = None
    if start is not None:
        episodes.append((start, last))
    return episodes


def find_alerts(detector: AnomalyDetector, df: pd.DataFrame, merge_gap: int = 30,
                skip: int = 0) -> list[dict]:
    """Épisodes d'alerte (avec hystérésis, voir RELEASE_RATIO), chacun expliqué.
    `skip` : lignes ignorées en début (apprentissage)."""
    if isinstance(detector, ModeDetector):
        st = detector.states(df)
        scores, blind = detector.score(df, st), detector.blind(df, st)
        get_shares = lambda: detector.contributions(df, st)  # noqa: E731
    else:
        scores, blind = detector.score(df), None
        get_shares = lambda: detector.contributions(df)  # noqa: E731
    eps = alert_episodes(scores, detector.threshold, merge_gap, skip, blind=blind)
    if not eps:
        return []
    starts, ends = [a for a, _ in eps], [b for _, b in eps]
    shares = get_shares()
    stuck = detector.frozen(df)
    alerts = []
    for a, b in zip(starts, ends):
        peak = a + int(np.argmax(scores[a:b + 1]))
        alerts.append({
            "frozen": [s for s in stuck.columns if stuck[s].iloc[a:b + 1].any()],
            "start": str(df.index[a]),
            "end": str(df.index[b]),
            "duration_s": int((df.index[b] - df.index[a]).total_seconds()) + 1,
            "severity": round(float(scores[peak] / detector.threshold), 2),
            "top_sensors": top_sensors(shares.iloc[a:b + 1].mean()),
        })
    return group_alerts(alerts)


def describe_alert(alert: dict) -> str:
    """Phrase lisible par un technicien (et transmise à l'assistant IA)."""
    sensors = ", ".join(f"{s['label']} ({s['share']:.0%})" for s in alert["top_sensors"])
    text = (f"Anomalie du {alert['start']} au {alert['end']} ({alert['duration_s']} s), "
            f"gravité x{alert['severity']} par rapport au seuil. Capteurs en cause : {sensors}.")
    if alert.get("occurrences", 1) > 1:
        text += f" Problème réapparu {alert['occurrences']} fois (aggravation probable)."
    if alert.get("frozen"):
        text += (" Capteur figé (valeur qui ne varie plus) : "
                 + ", ".join(SENSOR_LABELS.get(s, s) for s in alert["frozen"])
                 + ". Vérifier le capteur et son câblage avant la machine.")
    return text


class StreamMonitor:
    """Surveillance temps réel : appeler update() à chaque nouvelle mesure (1 par seconde).

    Donne exactement le même score que l'analyse d'un fichier complet. Une alerte s'ouvre
    dès que le score lissé dépasse le seuil et se ferme après `merge_gap` secondes calmes.
    """

    def __init__(self, detector: AnomalyDetector | ModeDetector, merge_gap: int = 30):
        self.detector = detector
        self.merge_gap = merge_gap
        self._rows: deque = deque(maxlen=detector.history_needed)
        self._raw: deque = deque(maxlen=max(detector.smooth, 1))
        self._calm = 0
        self.active: dict | None = None
        self.tracker = ModeTracker(detector) if isinstance(detector, ModeDetector) else None

    def prime(self, df: pd.DataFrame) -> None:
        """Reprend l'historique récent (fin d'apprentissage) sans rejouer chaque mesure."""
        if self.tracker is not None:
            st = self.detector.states(df)
            self.tracker.prime(st)
            raw = self.detector.raw_scores(df, st)
        else:
            raw = self.detector.raw_scores(df)
        self._raw.extend(float(r) for r in raw[-self._raw.maxlen:])
        tail = df.iloc[-self._rows.maxlen:]
        self._rows.extend((t, {k: v for k, v in r.items()}) for t, r in zip(tail.index, tail.to_dict("records")))

    def update(self, timestamp, values: dict) -> dict:
        ts = pd.Timestamp(timestamp)
        self._rows.append((ts, values))
        buf = pd.DataFrame([v for _, v in self._rows], index=[t for t, _ in self._rows])
        det, label, variant = self.detector, None, "full"
        if self.tracker is not None:
            label, variant = self.tracker.update(ts, buf)
            det = self.detector._detector(label, variant)
            self._raw.append(float(det.raw_scores(buf)[-1] / det.threshold) if det else 0.0)
        else:
            self._raw.append(float(self.detector.raw_scores(buf)[-1]))
        score = float(np.mean(self._raw))
        thr = self.detector.threshold
        event = None
        blind = variant is None
        mode = self.detector.mode_name(label, variant) if self.tracker is not None else None
        if blind:
            pass  # arrêt / stabilisation : l'alerte en cours reste en l'état
        elif score > thr:
            self._calm = 0
            shares = det.contributions(buf).iloc[-1].reindex(list(self.detector.sensors)).fillna(0)
            if self.active is None:
                self.active = {"start": str(buf.index[-1]), "severity": 0.0}
                event = "start"
            severity = round(score / thr, 2)
            if severity >= self.active["severity"]:  # explication prise au pic de la panne
                self.active["severity"] = severity
                self.active["top_sensors"] = top_sensors(shares)
            stuck = self.detector.frozen(buf).iloc[-1]
            self.active["frozen"] = sorted(set(self.active.get("frozen", [])) | set(stuck[stuck].index))
        elif self.active is not None:
            # hystérésis : l'alerte reste ouverte tant que le score n'est pas revenu
            # nettement dans la zone normale (sous le niveau d'attention)
            if score > RELEASE_RATIO * thr:
                self._calm = 0
            else:
                self._calm += 1
                if self._calm >= self.merge_gap:
                    self.active["end"] = str(buf.index[-1])
                    event = "end"
        # en alerte : épisode ouvert et score pas encore revenu dans la zone normale
        alert = self.active is not None and event != "end" and (blind or score > RELEASE_RATIO * thr)
        status = {"time": str(buf.index[-1]), "score": round(score, 3),
                  "threshold": round(self.detector.threshold, 3), "alert": bool(alert),
                  "event": event, "alert_info": dict(self.active) if self.active else None,
                  "judged": not blind, "mode": mode, "stopped": label == STOPPED,
                  "mode_label": label, "variant": variant}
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
