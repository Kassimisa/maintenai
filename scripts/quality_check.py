"""Contrôle qualité complet de la partie « prédiction des pannes ».

    python scripts/quality_check.py           # tout (environ 2 à 4 minutes)
    python scripts/quality_check.py --quick   # sans le banc d'essai SKAB (~1 minute)

5 contrôles, chacun comparé à un objectif chiffré :
  1. Tests automatiques (pytest)            : le code fait ce qu'il doit faire
  2. Banc d'essai SKAB (vraies pannes)      : précision, rappel, pannes détectées, fausses alertes
  3. Pannes simulées (5 types x 3 essais)   : détectée ? en combien de temps ? bon capteur accusé ?
  4. Endurance machine saine (3 h)          : fausses alertes par heure
  5. Vitesse temps réel                     : temps de calcul par mesure
  6. Prévision de panne (usure sur 20 j)    : combien de jours à l'avance ? erreur ? fourchette ?
  7. Régimes de marche et arrêts            : fausses alertes ? pannes vues à charge réduite ?

Les parties 3 à 7 utilisent le détecteur réellement employé par la passerelle (make_detector :
un « normal » par régime de marche, arrêts reconnus).

Résultat affiché à l'écran et enregistré dans results/quality_report.md.
Code de sortie 0 si tout est conforme, 1 sinon.
"""
import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from maintenai.anomaly.model import AnomalyDetector  # noqa: E402
from maintenai.anomaly.monitor import StreamMonitor, find_alerts, make_detector  # noqa: E402
from maintenai.config import RESULTS_DIR, SENSOR_LABELS  # noqa: E402
from maintenai.simulator.pump import FAULTS, PumpSimulator  # noqa: E402

# Capteurs qu'on s'attend à voir accusés pour chaque panne simulée
EXPECTED = {
    "vanne": {"Volume Flow RateRMS", "Pressure", "Current"},
    "desequilibre": {"Accelerometer1RMS", "Accelerometer2RMS", "Current"},
    "cavitation": {"Volume Flow RateRMS", "Pressure", "Accelerometer1RMS", "Accelerometer2RMS"},
    "surchauffe": {"Temperature", "Thermocouple"},
    "capteur": {"Pressure"},
}
LEARN_S, FAULT_AT, FAULT_LEN, TEST_S, GRACE_S = 600, 900, 300, 1500, 120

checks: list[tuple[str, str, str, bool]] = []  # (contrôle, mesure, objectif, conforme)
details: list[str] = []


def check(name: str, value: str, target: str, ok: bool) -> None:
    checks.append((name, value, target, ok))
    print(f"  {'✅' if ok else '❌'} {name:<38} {value:<16} objectif {target}")


def simulate(seed: int, seconds: int, fault: str | None = None) -> pd.DataFrame:
    sim = PumpSimulator(seed=seed)
    if fault:
        sim.add_fault(fault, FAULT_AT, FAULT_LEN)
    rows = [sim.step() for _ in range(seconds)]
    return pd.DataFrame(rows, index=pd.date_range("2026-01-01", periods=seconds, freq="s"))


# --- 1. tests automatiques -------------------------------------------------------------------
def unit_tests() -> None:
    print("\n1. Tests automatiques (pytest)")
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                         cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    last = (out.stdout.strip().splitlines() or ["(aucune sortie)"])[-1]
    check("Tests automatiques", last.split(" in ")[0], "tous réussis", out.returncode == 0)
    if out.returncode:
        details.append("### Échecs pytest\n```\n" + out.stdout[-3000:] + "\n```")


# --- 2. banc d'essai SKAB --------------------------------------------------------------------
def skab() -> None:
    print("\n2. Banc d'essai SKAB (34 expériences, vraies pannes étiquetées)")
    try:
        from maintenai.anomaly.train import run
        res = run("per-file")["overall"]
    except Exception as e:  # données absentes
        check("Données SKAB", "absentes", "python scripts/download_skab.py", False)
        details.append(f"SKAB non évalué : {e}")
        return
    check("Précision (alertes justifiées)", f"{res['precision']:.2f}", "≥ 0.78", res["precision"] >= 0.78)
    check("Rappel (temps de panne couvert)", f"{res['recall']:.2f}", "≥ 0.75", res["recall"] >= 0.75)
    check("F1 (équilibre des deux)", f"{res['f1']:.2f}", "≥ 0.78", res["f1"] >= 0.78)
    check("Pannes détectées", f"{res['events_detected']:.0%}", "≥ 90 %", res["events_detected"] >= 0.90)
    check("Délai médian de détection", f"{res['median_delay_s']:.0f} s", "≤ 60 s", res["median_delay_s"] <= 60)
    check("Fausses alertes par heure", f"{res['false_alerts_per_hour']:.2f}", "≤ 1.5", res["false_alerts_per_hour"] <= 1.5)


# --- 3. pannes simulées ----------------------------------------------------------------------
def simulated_faults(seeds=(11, 22, 33)) -> None:
    print(f"\n3. Pannes soudaines simulées ({len(EXPECTED)} types x {len(seeds)} essais)")
    rows, delays = [], []
    for fault in EXPECTED:  # les usures lentes sont testées en partie 6
        for seed in seeds:
            df = simulate(seed, LEARN_S + TEST_S, fault)
            det = make_detector(df.iloc[:LEARN_S])
            alerts = find_alerts(det, df, skip=LEARN_S)
            t0 = df.index[0]
            sec = lambda ts: int((pd.Timestamp(ts) - t0).total_seconds())  # noqa: E731
            hit = [a for a in alerts if sec(a["end"]) >= FAULT_AT and sec(a["start"]) <= FAULT_AT + FAULT_LEN + GRACE_S]
            false = [a for a in alerts if a not in hit]
            top = hit[0]["top_sensors"][0]["sensor"] if hit else None
            delay = max(0, sec(hit[0]["start"]) - FAULT_AT) if hit else None
            if delay is not None:
                delays.append(delay)
            rows.append({"panne": fault, "essai": seed, "détectée": bool(hit),
                         "délai (s)": delay, "capteur accusé": SENSOR_LABELS.get(top, "–"),
                         "bon capteur": top in EXPECTED[fault], "fausses alertes": len(false)})
    t = pd.DataFrame(rows)
    for fault, g in t.groupby("panne", sort=False):
        print(f"    {fault:<13} détectée {g['détectée'].sum()}/{len(g)} · délai moyen "
              f"{g['délai (s)'].mean():.0f} s · capteur accusé : {g['capteur accusé'].mode()[0]}")
    n = len(t)
    check("Pannes simulées détectées", f"{t['détectée'].sum()}/{n}", f"{n}/{n}", t["détectée"].all())
    check("Bon capteur accusé", f"{t['bon capteur'].sum()}/{n}", "≥ 90 %", t["bon capteur"].mean() >= 0.9)
    med = float(np.median(delays)) if delays else float("inf")
    check("Délai médian (panne progressive)", f"{med:.0f} s", "≤ 60 s", med <= 60)
    check("Fausses alertes hors panne", str(int(t["fausses alertes"].sum())), "0", t["fausses alertes"].sum() == 0)
    md = ["| " + " | ".join(t.columns) + " |", "|" + "---|" * len(t.columns)]
    cell = lambda v: ("oui" if v else "non") if isinstance(v, (bool, np.bool_)) \
        else "–" if v is None or (isinstance(v, float) and np.isnan(v)) else str(v)  # noqa: E731
    md += ["| " + " | ".join(cell(v) for v in r) + " |" for r in t.itertuples(index=False)]
    details.append("### Pannes simulées\n\n" + "\n".join(md))


# --- 4. endurance ----------------------------------------------------------------------------
def endurance(hours: float = 3.0, seeds=(5, 6)) -> None:
    print(f"\n4. Endurance : machine saine pendant {hours:g} h ({len(seeds)} machines)")
    n_alerts = 0
    for seed in seeds:
        df = simulate(seed, LEARN_S + int(hours * 3600))
        det = make_detector(df.iloc[:LEARN_S])
        n_alerts += len(find_alerts(det, df, skip=LEARN_S))
    rate = n_alerts / (hours * len(seeds))
    check("Fausses alertes par heure (saine)", f"{rate:.2f}", "≤ 0.5", rate <= 0.5)


# --- 6. prévision de panne -----------------------------------------------------------------
def forecast_wear(seeds=(1, 2, 3), step=120) -> None:
    from maintenai.anomaly.forecast import Forecaster

    print(f"\n6. Prévision de panne (usure lente sur 20 jours, {len(seeds)} essais par usure)")
    per_day = 86400 // step
    warn_days, errors, inside, healthy_false = [], [], [], 0
    rows = []
    for kind in ("roulement", "encrassement", None):
        for seed in seeds:
            sim = PumpSimulator(seed=seed)
            if kind:
                sim.add_fault(kind, 2 * per_day, 20 * per_day)
            fail_i = 22 * per_day
            t0 = pd.Timestamp("2026-01-01")
            learn = pd.DataFrame([sim.step() for _ in range(400)])
            fc = Forecaster(learn.mean().to_dict(), learn.std().to_dict())
            for i, r in enumerate(learn.to_dict("records")):
                fc.update(t0 + pd.Timedelta(seconds=i * step), r)
            first = None
            for i in range(400, fail_i):
                if fc.update(t0 + pd.Timedelta(seconds=i * step), sim.step()) and len(fc.buckets) % 24 == 0:
                    p = fc.predict(with_series=False)
                    left = (fail_i - i) / per_day
                    if p["status"] not in ("degradation", "limite"):
                        continue
                    if not kind:
                        healthy_false += 1
                        continue
                    first = first or left
                    if left <= 10:
                        errors.append(abs(p["eta_days"] - left))
                        hi = p["eta_high_days"] if p["eta_high_days"] is not None else np.inf
                        inside.append(p["eta_low_days"] - 0.5 <= left <= hi + 0.5)  # ± créneau d'1 j
                        rows.append(f"| {kind} | {seed} | {left:.0f} j | {p['eta_days']:.1f} j "
                                    f"| {p['eta_low_days']:.1f} – {p['eta_high_days'] or '∞'} |")
            if kind:
                warn_days.append(first or 0)
                print(f"    {kind:<13} essai {seed} : panne annoncée {first or 0:.0f} j à l'avance")
    check("Panne annoncée à l'avance (minimum)", f"{min(warn_days):.0f} jours", "≥ 7 jours", min(warn_days) >= 7)
    med = float(np.median(errors)) if errors else float("inf")
    check("Erreur médiane (10 derniers jours)", f"{med:.1f} jour", "≤ 1.5 jour", med <= 1.5)
    share = float(np.mean(inside)) if inside else 0.0
    check("Vraie date dans la fourchette", f"{share:.0%}", "≥ 70 %", share >= 0.7)
    check("Fausse prévision (machines saines)", str(healthy_false), "0", healthy_false == 0)
    details.append("### Prévision de panne (10 derniers jours avant la panne)\n\n"
                   "| Usure | Essai | Réalité | Prévision | Fourchette |\n|---|---|---|---|---|\n" + "\n".join(rows))


def wear_alerts(seeds=(1, 2, 3), step=120) -> None:
    """Une usure lente = un seul problème : le technicien doit recevoir UNE alerte, pas dix."""
    per_day = 86400 // step
    counts = []
    for kind in ("roulement", "encrassement"):
        for seed in seeds:
            sim = PumpSimulator(seed=seed)
            sim.add_fault(kind, 2 * per_day, 20 * per_day)
            n = 22 * per_day
            df = pd.DataFrame([sim.step() for _ in range(n)],
                              index=pd.date_range("2026-01-01", periods=n, freq=f"{step}s"))
            det = make_detector(df.iloc[:400])
            counts.append(len(find_alerts(det, df, skip=400)))
    check("Alertes par usure (une seule attendue)", f"max {max(counts)}", "≤ 2", max(counts) <= 2)


# --- 7. régimes de marche et arrêts ----------------------------------------------------------
CYCLE = "1:40min,0.6:30min,0:20min"  # 40 min à 100 %, 30 min à 60 %, 20 min d'arrêt
MODE_CASES = [  # (moment, minutes après le début du cycle, pannes)
    ("charge 100 %", 25, ("vanne", "desequilibre", "cavitation", "surchauffe")),
    ("charge 60 %", 50, ("vanne", "desequilibre", "surchauffe")),
    ("juste après redémarrage", 3, ("vanne", "desequilibre")),
]


def simulate_modes(seed: int, hours: float, fault: str | None = None, at: int = 0, length: int = 600):
    from maintenai.simulator.send import load_at, parse_modes

    cycle = parse_modes(CYCLE)
    sim = PumpSimulator(seed=seed)
    if fault:
        sim.add_fault(fault, at, length)
    n = int(hours * 3600)
    rows = []
    for i in range(n):
        sim.set_load(load_at(cycle, i))
        rows.append(sim.step())
    return pd.DataFrame(rows, index=pd.date_range("2026-01-01", periods=n, freq="s"))


def operating_modes(learn_h: float = 6.0) -> None:
    print(f"\n7. Régimes de marche et arrêts (cycle {CYCLE}, apprentissage {learn_h:g} h)")
    learn = int(learn_h * 3600)
    n_false, hours = 0, 0.0
    for seed in (41, 42):
        df = simulate_modes(seed, learn_h + 6)
        det = make_detector(df.iloc[:learn])
        n_false += len(find_alerts(det, df, skip=learn))
        hours += 6
    rate = n_false / hours
    print(f"    régimes appris : {', '.join(m['name'] for m in det.trained_info['modes'])} + arrêt")
    check("Fausses alertes/h (charge variable, arrêts)", f"{rate:.2f}", "≤ 0.5", rate <= 0.5)
    rows, hit_n, good_n, n = [], 0, 0, 0
    for where, minute, faults in MODE_CASES:
        for k, fault in enumerate(faults):
            at = learn + (k % 2) * 90 * 60 + minute * 60
            df = simulate_modes(50 + k, learn_h + 3.2, fault, at)
            det = make_detector(df.iloc[:learn])
            alerts = find_alerts(det, df, skip=learn)
            t = lambda ts: int((pd.Timestamp(ts) - df.index[0]).total_seconds())  # noqa: E731
            hit = [a for a in alerts if t(a["end"]) >= at and t(a["start"]) <= at + 600 + GRACE_S]
            top = hit[0]["top_sensors"][0]["sensor"] if hit else None
            n += 1
            hit_n += bool(hit)
            good_n += top in EXPECTED[fault]
            rows.append(f"| {where} | {fault} | {'oui' if hit else 'NON'} | "
                        f"{max(0, t(hit[0]['start']) - at) if hit else '–'} | {SENSOR_LABELS.get(top, '–')} |")
            print(f"    {where:<24} {fault:<13} {'détectée' if hit else 'MANQUÉE'}"
                  + (f" en {max(0, t(hit[0]['start']) - at)} s · {SENSOR_LABELS.get(top, top)}" if hit else ""))
    check("Pannes détectées (charge variable)", f"{hit_n}/{n}", f"{n}/{n}", hit_n == n)
    check("Bon capteur accusé (charge variable)", f"{good_n}/{n}", "≥ 90 %", good_n >= 0.9 * n)
    # une panne en cours quand la machine s'arrête : l'alerte doit rester ouverte, pas « se réparer »
    at = learn + 35 * 60
    df = simulate_modes(60, learn_h + 1.5, "desequilibre", at, 40 * 60)  # couvre l'arrêt (70-90 min)
    det = make_detector(df.iloc[:learn])
    alerts = find_alerts(det, df, skip=learn)
    check("Alerte maintenue pendant un arrêt", f"{len(alerts)} alerte(s)", "1 seule", len(alerts) == 1)
    details.append("### Régimes de marche (cycle " + CYCLE + ")\n\n| Moment | Panne | Détectée | Délai (s) "
                   "| Capteur accusé |\n|---|---|---|---|---|\n" + "\n".join(rows))


# --- 5. vitesse ------------------------------------------------------------------------------
def speed(n: int = 300) -> None:
    print("\n5. Vitesse en temps réel")
    df = simulate(7, LEARN_S + n)
    mon = StreamMonitor(make_detector(df.iloc[:LEARN_S]))
    t0 = time.perf_counter()
    for ts, row in df.iloc[LEARN_S:].iterrows():
        mon.update(ts, row.to_dict())
    ms = 1000 * (time.perf_counter() - t0) / n
    check("Calcul par mesure (1 machine)", f"{ms:.1f} ms", "≤ 100 ms", ms <= 100)
    check("Machines suivies par la passerelle", f"≈ {int(1000 / ms)}", "≥ 10 (1 mesure/s)", 1000 / ms >= 10)


def report(started: float) -> bool:
    ok = sum(c[3] for c in checks)
    verdict = "CONFORME" if ok == len(checks) else "À AMÉLIORER"
    print(f"\n{'=' * 70}\nRésultat : {ok}/{len(checks)} contrôles conformes → {verdict}"
          f"  ({time.time() - started:.0f} s)\n{'=' * 70}")
    md = [f"# Rapport qualité MaintenAI\n\n{datetime.now():%d/%m/%Y %H:%M} · "
          f"**{ok}/{len(checks)} contrôles conformes → {verdict}**\n",
          "| | Contrôle | Mesure | Objectif |", "|---|---|---|---|"]
    md += [f"| {'✅' if c[3] else '❌'} | {c[0]} | {c[1]} | {c[2]} |" for c in checks]
    path = RESULTS_DIR / "quality_report.md"
    path.write_text("\n".join(md + [""] + details) + "\n", encoding="utf-8")
    print(f"Rapport détaillé : {path.relative_to(ROOT)}")
    return ok == len(checks)


def main() -> None:
    p = argparse.ArgumentParser(description="Contrôle qualité de la détection de pannes.")
    p.add_argument("--quick", action="store_true", help="sans le banc d'essai SKAB")
    args = p.parse_args()
    started = time.time()
    print("Contrôle qualité MaintenAI · détection des pannes")
    unit_tests()
    if not args.quick:
        skab()
    simulated_faults()
    endurance()
    speed()
    forecast_wear()
    wear_alerts()
    operating_modes()
    sys.exit(0 if report(started) else 1)


if __name__ == "__main__":
    main()
