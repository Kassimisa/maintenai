"""Entraîne et évalue le détecteur sur SKAB.

Deux protocoles :
- per-file (protocole officiel SKAB) : pour chaque expérience, le modèle apprend sur les
  premières lignes (fonctionnement normal) puis surveille la suite. C'est le cas réel d'une
  machine qu'on installe : on apprend son comportement normal, puis on la surveille.
- global : un seul modèle appris sur l'enregistrement « anomaly-free », testé partout.

Métriques :
- par seconde : précision, rappel, F1, taux de fausses alertes ;
- par panne (ce que vit le technicien) : part des pannes détectées, délai médian d'alerte,
  fausses alertes par heure (épisodes d'alerte sans panne en cours ni dans les 2 minutes).

Usage :
    python -m maintenai.anomaly.train                         # modèle par défaut
    python -m maintenai.anomaly.train --sensitivity precis
    python -m maintenai.anomaly.train --compare               # méthodes + sensibilités
"""
import argparse
import json

import numpy as np
import pandas as pd
from sklearn.metrics import f1_score, precision_score, recall_score

from maintenai.anomaly.data import list_experiments, load_anomaly_free, load_file
from maintenai.anomaly.model import METHODS, SENSITIVITY, AnomalyDetector
from maintenai.config import MODELS_DIR, RESULTS_DIR

GRACE_S = 120  # après une panne, la machine met du temps à revenir à la normale


def episodes(flags: np.ndarray) -> list[tuple[int, int]]:
    """(début, fin) de chaque suite de 1 consécutifs."""
    idx = np.flatnonzero(flags)
    if not len(idx):
        return []
    br = np.flatnonzero(np.diff(idx) > 1)
    return list(zip(np.r_[idx[0], idx[br + 1]], np.r_[idx[br], idx[-1]]))


def detection_events(y_true: np.ndarray, y_pred: np.ndarray) -> list[float | None]:
    """Pour chaque épisode d'anomalie : délai (s) avant la première alerte, ou None si raté."""
    out = []
    for a, b in episodes(np.asarray(y_true)):
        hit = np.flatnonzero(np.asarray(y_pred)[a:b + 1])
        out.append(float(hit[0]) if len(hit) else None)
    return out


def false_alert_episodes(y_true: np.ndarray, y_pred: np.ndarray, grace: int = GRACE_S) -> int:
    """Épisodes d'alerte sans aucune panne en cours ni terminée depuis moins de `grace` s."""
    tolerance = pd.Series(np.asarray(y_true)).rolling(grace + 1, min_periods=1).max().to_numpy()
    return sum(1 for a, b in episodes(np.asarray(y_pred)) if tolerance[a:b + 1].max() == 0)


def metrics(y_true, y_pred, events: list | None = None, false_eps: int | None = None) -> dict:
    y_true = pd.Series(y_true).astype(int)
    y_pred = pd.Series(y_pred).astype(int)
    normal = y_true == 0
    out = {
        "precision": round(precision_score(y_true, y_pred, zero_division=0), 3),
        "recall": round(recall_score(y_true, y_pred, zero_division=0), 3),
        "f1": round(f1_score(y_true, y_pred, zero_division=0), 3),
        "false_alarm_rate": round(float(y_pred[normal].mean()) if normal.any() else 0.0, 3),
        "n_points": int(len(y_true)),
    }
    if events:
        delays = [d for d in events if d is not None]
        out["events_detected"] = round(len(delays) / len(events), 3)
        out["median_delay_s"] = float(np.median(delays)) if delays else None
    if false_eps is not None:
        out["false_alerts_per_hour"] = round(false_eps / (len(y_true) / 3600), 2)
    return out


def run(protocol: str = "per-file", train_rows: int = 400, **params) -> dict:
    experiments = list_experiments()
    global_model = None
    if protocol == "global":
        global_model = AnomalyDetector(**params).fit(load_anomaly_free())
        global_model.save(MODELS_DIR / f"detector_global_{global_model.method}.joblib")

    rows, events, false_eps = [], {}, {}
    for group, files in experiments.items():
        for path in files:
            df = load_file(path)
            if protocol == "per-file":
                model = AnomalyDetector(**params).fit(df.iloc[:train_rows])
                test = df.iloc[train_rows:]
                pred = model.predict(df)[train_rows:]  # fenêtres calculées sur tout le flux
            else:
                test = df
                pred = global_model.predict(df)
            y_true = test["anomaly"].to_numpy()
            events.setdefault(group, []).extend(detection_events(y_true, pred))
            false_eps[group] = false_eps.get(group, 0) + false_alert_episodes(y_true, pred)
            rows.append(pd.DataFrame({"group": group, "y_true": y_true, "y_pred": pred}))

    allp = pd.concat(rows, ignore_index=True)
    all_events = [e for ev in events.values() for e in ev]
    shown = AnomalyDetector(**params)
    return {
        "protocol": protocol,
        "params": {"method": shown.method, "window": shown.window, "long_factor": shown.long_factor,
                   "smooth": shown.smooth, "sensitivity": params.get("sensitivity", shown.sensitivity),
                   "threshold_factor": shown.threshold_factor, "train_rows": train_rows},
        "overall": metrics(allp.y_true, allp.y_pred, all_events, sum(false_eps.values())),
        "by_group": {g: metrics(d.y_true, d.y_pred, events[g], false_eps[g])
                     for g, d in allp.groupby("group")},
    }


def print_table(results: dict[str, dict]) -> None:
    table = pd.DataFrame({k: v["overall"] for k, v in results.items()}).T
    print(table.drop(columns="n_points").to_string())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--protocol", choices=["per-file", "global"], default="per-file")
    parser.add_argument("--method", choices=METHODS, default="mahalanobis")
    parser.add_argument("--sensitivity", choices=SENSITIVITY, default="equilibre")
    parser.add_argument("--factor", type=float, help="multiplicateur du seuil (remplace --sensitivity)")
    parser.add_argument("--window", type=int, default=10, help="fenêtre glissante courte (s)")
    parser.add_argument("--smooth", type=int, default=15, help="lissage du score (s), 1 = aucun")
    parser.add_argument("--train-rows", type=int, default=400, help="lignes d'apprentissage (per-file)")
    parser.add_argument("--compare", action="store_true", help="compare méthodes et sensibilités")
    args = parser.parse_args()
    RESULTS_DIR.mkdir(exist_ok=True)

    if args.compare:
        configs = {
            "iforest (référence de départ)": dict(method="iforest", long_factor=1, smooth=1,
                                                  threshold_quantile=0.99, threshold_factor=1.0),
            "autoencoder": dict(method="autoencoder"),
            "pca": dict(method="pca"),
            **{f"mahalanobis · {s}": dict(method="mahalanobis", sensitivity=s) for s in SENSITIVITY},
        }
        summary = {}
        for name, cfg in configs.items():
            print(f"... {name}", flush=True)
            summary[name] = run(args.protocol, args.train_rows, **cfg)
        out = RESULTS_DIR / f"comparison_{args.protocol}.json"
        out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        print()
        print_table(summary)
        print(f"\nRésultats enregistrés dans {out}")
        return

    params = dict(method=args.method, window=args.window, smooth=args.smooth, sensitivity=args.sensitivity)
    if args.factor is not None:
        params["threshold_factor"] = args.factor
    report = run(args.protocol, args.train_rows, **params)
    out = RESULTS_DIR / f"metrics_{args.protocol}.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nProtocole : {report['protocol']}  |  paramètres : {report['params']}")
    print_table({"global": report, **{g: {"overall": m} for g, m in report["by_group"].items()}})
    print(f"\nRésultats enregistrés dans {out}")


if __name__ == "__main__":
    main()
