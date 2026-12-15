"""Données réelles NASA / IMS (Université de Cincinnati) : roulements usés jusqu'à la casse.

3 essais : 4 roulements sur un arbre à 2000 tr/min, charge de 2,7 tonnes. Toutes les 10 minutes,
1 seconde de vibration est enregistrée à 20 480 Hz. Chaque essai s'arrête quand un roulement casse :
  - essai 1 (oct.-nov. 2003, 35 j) : roulement 3 (bague intérieure) et roulement 4 (rouleaux)
  - essai 2 (févr. 2004, 7 j)      : roulement 1 (bague extérieure)
  - essai 3 (mars-avr. 2004, 31 j) : roulement 3 (bague extérieure)

Étape 1 (cette commande) : décompresse, calcule des indicateurs par fichier et par roulement, et
écrit un petit CSV par essai (data/nasa_ims/features_test{1,2,3}.csv, < 1 Mo chacun).

    python scripts/nasa_ims.py prepare            # ~5 à 10 minutes
    python scripts/nasa_ims.py prepare --cleanup  # supprime ensuite les fichiers bruts (~6 Go)

Source : https://data.nasa.gov/dataset/ims-bearings (IMS.zip). Citation : J. Lee, H. Qiu, G. Yu,
J. Lin, and Rexnord Technical Services (2007). IMS, University of Cincinnati. "Bearing Data Set",
NASA Prognostics Data Repository, NASA Ames Research Center, Moffett Field, CA.
"""
import argparse
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "data" / "nasa_ims"
RAW = DIR / "raw"
ZIP = DIR / "IMS.zip"

# essai -> (nombre de colonnes, colonne retenue pour chaque roulement 1..4)
# essai 1 : 2 accéléromètres par roulement (x, y) ; on garde le premier (même axe partout)
CHANNELS = {1: (8, [0, 2, 4, 6]), 2: (4, [0, 1, 2, 3]), 3: (4, [0, 1, 2, 3])}
FAILED = {1: [3, 4], 2: [1], 3: [3]}   # roulements cassés en fin d'essai


def extract() -> None:
    """IMS.zip -> 3 archives .rar -> dossiers de fichiers texte."""
    if not ZIP.exists():
        sys.exit(f"Fichier absent : {ZIP}. Téléchargez IMS.zip depuis data.nasa.gov (voir README).")
    RAW.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ZIP) as z:
        for name in z.namelist():
            target = (RAW / name).resolve()
            if not str(target).startswith(str(RAW.resolve())):  # archive mal formée : on refuse
                raise ValueError(f"chemin suspect dans l'archive : {name}")
        z.extractall(RAW)
    shutil.rmtree(RAW / "__MACOSX", ignore_errors=True)  # fichiers système Mac, inutiles
    for rar in sorted(r for r in RAW.rglob("*.rar") if not r.name.startswith("._")):
        out = rar.with_suffix("")
        if out.exists() and any(out.iterdir()):
            continue
        out.mkdir(exist_ok=True)
        print(f"  décompression de {rar.name}…", flush=True)
        # tar.exe de Windows (libarchive) sait lire les .rar ; sinon, installer 7-Zip
        subprocess.run(["tar", "-xf", str(rar), "-C", str(out)], check=True)


def test_folder(test: int) -> Path:
    names = {1: "1st_test", 2: "2nd_test", 3: "3rd_test"}
    # les fichiers de mesure s'appellent AAAA.MM.JJ.HH.MM.SS ; on prend le dossier qui en contient
    for d in sorted(RAW.rglob(f"*{names[test]}*")):
        if d.is_dir() and any(p.name.count(".") == 5 for p in d.iterdir() if p.is_file()):
            return d
        for sub in (d.rglob("*") if d.is_dir() else []):
            if sub.is_dir() and any(p.name.count(".") == 5 for p in sub.iterdir() if p.is_file()):
                return sub
    raise FileNotFoundError(f"dossier de l'essai {test} introuvable dans {RAW}")


def indicators(x: np.ndarray) -> dict:
    """Indicateurs classiques de l'analyse vibratoire, sur 1 seconde de signal."""
    x = x - x.mean()
    rms = float(np.sqrt(np.mean(x ** 2)))
    peak = float(np.max(np.abs(x)))
    kurt = float(np.mean(x ** 4) / (np.mean(x ** 2) ** 2)) if rms > 0 else 0.0
    return {"rms": rms, "peak": peak, "kurtosis": kurt, "crest": peak / rms if rms > 0 else 0.0}


def features(test: int) -> pd.DataFrame:
    folder = test_folder(test)
    n_cols, keep = CHANNELS[test]
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.name.count(".") == 5)
    rows = []
    for i, f in enumerate(files):
        data = pd.read_csv(f, sep=r"\s+", header=None).to_numpy(dtype=float)
        if data.ndim != 2 or data.shape[1] != n_cols:
            continue
        row = {"datetime": pd.to_datetime(f.name, format="%Y.%m.%d.%H.%M.%S")}
        for b, col in enumerate(keep, start=1):
            for k, v in indicators(data[:, col]).items():
                row[f"b{b}_{k}"] = v
        rows.append(row)
        if i % 500 == 0:
            print(f"  essai {test} : {i}/{len(files)} fichiers", flush=True)
    return pd.DataFrame(rows).set_index("datetime").sort_index()


def prepare(cleanup: bool) -> None:
    extract()
    for test in (1, 2, 3):
        out = DIR / f"features_test{test}.csv"
        if out.exists():
            print(f"essai {test} : déjà prêt ({out.name})")
            continue
        df = features(test)
        df.to_csv(out)
        print(f"essai {test} : {len(df)} mesures du {df.index[0]} au {df.index[-1]} -> {out.name}")
    if cleanup:
        shutil.rmtree(RAW, ignore_errors=True)
        print("Fichiers bruts supprimés (les CSV d'indicateurs suffisent pour la suite).")


# --- étape 2 : validation ---------------------------------------------------------------------
TRAIN_ROWS = 300          # ~2 jours de fonctionnement sain (1 mesure / 10 min) pour apprendre
LIMIT_FACTOR = None       # facteur « panne » sur le RMS ; choisi sur l'essai 1 (voir calibrate)


def load(test: int) -> pd.DataFrame:
    path = DIR / f"features_test{test}.csv"
    if not path.exists():
        sys.exit(f"{path.name} absent : lancez d'abord  python scripts/nasa_ims.py prepare")
    return pd.read_csv(path, index_col="datetime", parse_dates=True)


def detection(test: int) -> list[dict]:
    """La surveillance (même modèle que sur les pompes) voit-elle venir la casse, et accuse-t-elle
    le bon roulement ?"""
    from maintenai.anomaly.model import AnomalyDetector
    from maintenai.anomaly.monitor import find_alerts

    df = load(test)
    sensors = [c for c in df.columns if c.endswith(("_rms", "_kurtosis"))]
    det = AnomalyDetector(sensors=sensors).fit(df.iloc[:TRAIN_ROWS])
    alerts = find_alerts(det, df, skip=TRAIN_ROWS)
    end = df.index[-1]
    out = []
    for a in alerts:
        bearing = int(a["top_sensors"][0]["sensor"][1])
        out.append({"start": pd.Timestamp(a["start"]), "lead_days": (end - pd.Timestamp(a["start"])).total_seconds() / 86400,
                    "bearing": bearing, "occurrences": a["occurrences"], "severity": a["severity"]})
    return out


def forecast_run(test: int, bearing: int, factor: float, every_h: int = 6) -> pd.DataFrame:
    """Rejoue l'essai heure par heure et note, à chaque instant, la prévision de casse."""
    from maintenai.anomaly.forecast import Forecaster

    df = load(test)
    col = f"b{bearing}_rms"
    base = float(df[col].iloc[:TRAIN_ROWS].median())
    spread = float(df[col].iloc[:TRAIN_ROWS].std())
    fc = Forecaster({col: base}, {col: spread}, limits={col: (None, factor * base)}, window=72, min_buckets=12)
    end = df.index[-1]
    rows, last = [], None
    for ts, v in df[col].items():
        if fc.update(ts, {col: v}) and (last is None or (ts - last) >= pd.Timedelta(hours=every_h)):
            last = ts
            p = fc.predict(with_series=False)
            rows.append({"time": ts, "real_days": (end - ts).total_seconds() / 86400, "status": p["status"],
                         "eta": p.get("eta_days"), "low": p.get("eta_low_days"), "high": p.get("eta_high_days")})
    return pd.DataFrame(rows)


def crossing_days(test: int, bearing: int, factor: float) -> float | None:
    """Combien de jours avant la fin de l'essai le RMS (lissé sur 1 h) dépasse factor x normal."""
    df = load(test)
    col = f"b{bearing}_rms"
    base = float(df[col].iloc[:TRAIN_ROWS].median())
    smooth = df[col].rolling(6, min_periods=1).median()
    over = smooth[smooth > factor * base]
    if over.empty:
        return None
    return (df.index[-1] - over.index[0]).total_seconds() / 86400


def validate() -> None:
    lines = ["# Validation sur données réelles NASA / IMS (roulements usés jusqu'à la casse)\n"]
    print("\n1. DÉTECTION : l'IA voit-elle venir la casse ? accuse-t-elle le bon roulement ?")
    lines += ["## 1. Détection (même modèle que pour les pompes)\n",
              "| Essai | Roulement cassé | 1re alerte | Avance sur la casse | Roulement accusé | Autres alertes |",
              "|---|---|---|---|---|---|"]
    for test in (1, 2, 3):
        alerts = detection(test)
        failed = FAILED[test]
        good = [a for a in alerts if a["bearing"] in failed]
        other = len(alerts) - len(good)
        if good:
            a = good[0]
            print(f"   essai {test} : alerte {a['lead_days']:.1f} j avant la casse, roulement {a['bearing']} "
                  f"accusé (cassé : {failed}) · {other} autre(s) alerte(s)")
            lines.append(f"| {test} | {failed} | {a['start']:%d/%m %H:%M} | **{a['lead_days']:.1f} j** "
                         f"| {a['bearing']} ✅ | {other} |")
        else:
            print(f"   essai {test} : aucune alerte sur le bon roulement · {other} autre(s) alerte(s)")
            lines.append(f"| {test} | {failed} | – | – | ❌ | {other} |")
    out = ROOT / "results" / "nasa_detection_auto.md"  # le rapport commenté est nasa_validation.md
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nTableau brut : {out.relative_to(ROOT)} · analyse commentée : results/nasa_validation.md")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    pr = sub.add_parser("prepare", help="décompresse et calcule les indicateurs")
    pr.add_argument("--cleanup", action="store_true", help="supprime les fichiers bruts ensuite")
    sub.add_parser("validate", help="teste la détection et la prévision sur les vraies casses")
    args = p.parse_args()
    sys.path.insert(0, str(ROOT))
    if args.cmd == "prepare":
        prepare(args.cleanup)
    else:
        validate()


if __name__ == "__main__":
    main()
