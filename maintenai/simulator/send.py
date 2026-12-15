"""Simulateur d'envoi : une machine virtuelle envoie une mesure par seconde à la passerelle.

Deux sources de données :
- synthetic : pompe simulée, on choisit les pannes et leur moment ;
- skab      : rejoue une vraie expérience du banc SKAB (avec ses vraies pannes).

Exemples :
    # 1) lancer la passerelle dans un premier terminal :
    python -m maintenai.gateway
    # 2) dans un second terminal, envoyer des mesures (x20 plus vite que le temps réel) :
    python -m maintenai.simulator.send --machine pompe-01 --speed 20 \\
        --fault vanne@500:120 --fault desequilibre@800:90
    python -m maintenai.simulator.send --machine banc-skab --source skab --group valve1 --number 0

    # 3) usure lente sur plusieurs jours (une mesure toutes les 2 min de temps simulé) :
    python -m maintenai.simulator.send --machine pompe-02 --speed 0 --step 120 \\
        --duration 25j --fault roulement@2j:20j

    # 4) pompe à charge variable avec arrêts (régimes en boucle charge:durée, 0 = arrêt) :
    python -m maintenai.simulator.send --machine pompe-03 --speed 20 \\
        --modes 1:20min,0.6:15min,0:10min --fault desequilibre@2h:10min

La clé d'appareil est lue dans data/device_key.txt (écrit par la passerelle) ou --key.
Format d'une panne : type@début:durée, en secondes ou avec unité (90, 15min, 6h, 20j)
Pannes soudaines : vanne, desequilibre, cavitation, surchauffe, capteur
Usures lentes (prévision de panne) : roulement, encrassement (panne à la fin de la durée)
"""
import argparse
import os
import re
import sys
import time
from datetime import datetime, timedelta

import requests

from maintenai.config import DATA_DIR
from maintenai.simulator.pump import FAULTS, WEAR, PumpSimulator


def read_device_key() -> str | None:
    """Clé écrite par la passerelle quand elle tourne sur le même ordinateur."""
    try:
        return (DATA_DIR / "device_key.txt").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


UNITS = {"j": 86400, "d": 86400, "h": 3600, "min": 60, "s": 1, "": 1}


def parse_time(text: str) -> int:
    """'90' ou '90s' = 90 s ; '15min' ; '6h' ; '20j' (jours) -> secondes."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(j|d|h|min|s)?\s*", str(text))
    if not m:
        raise argparse.ArgumentTypeError(f"durée invalide {text!r} (ex. 90, 15min, 6h, 20j)")
    return int(float(m.group(1)) * UNITS[m.group(2) or ""])


def parse_fault(text: str) -> tuple[str, int, int]:
    try:
        kind, rest = text.split("@")
        start, duration = rest.split(":")
        return kind, parse_time(start), parse_time(duration)
    except (ValueError, argparse.ArgumentTypeError):
        raise argparse.ArgumentTypeError(f"format attendu type@début:durée, reçu {text!r}")


def fmt_time(seconds: float) -> str:
    if seconds >= 86400:
        return f"{seconds / 86400:.1f} j"
    if seconds >= 3600:
        return f"{seconds / 3600:.1f} h"
    return f"{seconds:.0f} s"


def parse_modes(text: str) -> list[tuple[float, int]]:
    """'1:20min,0.6:10min,0:5min' -> cycle de régimes (charge, durée en s) répété en boucle."""
    try:
        out = [(float(load), parse_time(dur)) for load, dur in (p.split(":") for p in text.split(","))]
    except (ValueError, argparse.ArgumentTypeError):
        raise argparse.ArgumentTypeError(f"format attendu charge:durée,… (ex. 1:20min,0.6:10min,0:5min), reçu {text!r}")
    if not out or any(d <= 0 for _, d in out):
        raise argparse.ArgumentTypeError("chaque régime doit avoir une durée > 0")
    return out


def load_at(modes: list[tuple[float, int]] | None, elapsed: float) -> float:
    if not modes:
        return 1.0
    pos = elapsed % sum(d for _, d in modes)
    for load, dur in modes:
        if pos < dur:
            return load
        pos -= dur
    return modes[-1][0]


def mode_name(load: float) -> str:
    return "ARRÊT" if load < 0.2 else "nominal" if load >= 0.95 else f"charge {load:.0%}"


def synthetic_stream(args):
    """Une mesure toutes les `step` secondes de temps simulé (1 par défaut)."""
    sim = PumpSimulator(seed=args.seed, dt=args.step)
    for kind, start, duration in args.fault:  # secondes -> nombre de mesures
        sim.add_fault(kind, start // args.step, max(1, duration // args.step), args.intensity)
    t0 = datetime.now().replace(microsecond=0)
    for i in range(max(1, args.duration // args.step)):
        if sim.failed():
            print(f"💥 {t0 + timedelta(seconds=i * args.step):%d/%m %H:%M}  PANNE : la machine s'arrête "
                  f"(usure arrivée à son terme).")
            return
        load = load_at(args.modes, i * args.step)
        if load != sim.load or i == 0 and args.modes:
            print(f"⚙️  {t0 + timedelta(seconds=i * args.step):%H:%M:%S}  régime : {mode_name(load)}")
        sim.set_load(load)
        active = sim.active_faults()
        yield t0 + timedelta(seconds=i * args.step), sim.step(), ", ".join(active) or None


def skab_stream(args):
    from maintenai.anomaly.data import list_experiments, load_file
    from maintenai.config import SENSORS

    df = load_file(list_experiments()[args.group][args.number])
    shift = datetime.now().replace(microsecond=0) - df.index[0].to_pydatetime()
    for ts, row in df.iterrows():
        label = "panne réelle (étiquette SKAB)" if row.get("anomaly", 0) == 1 else None
        yield ts.to_pydatetime() + shift, {s: float(row[s]) for s in SENSORS}, label


SHORT = {  # en-têtes courts pour l'affichage en colonnes
    "Accelerometer1RMS": "Vib1(g)", "Accelerometer2RMS": "Vib2(g)", "Current": "Courant(A)",
    "Pressure": "Pression", "Temperature": "T°moteur", "Thermocouple": "T°fluide",
    "Voltage": "Tension(V)", "Volume Flow RateRMS": "Débit(L/min)",
}


def print_faults(args) -> None:
    for kind, start, duration in args.fault:
        if kind in WEAR:
            print(f"  usure prévue : {kind} à partir de {fmt_time(start)}, PANNE à {fmt_time(start + duration)} "
                  f"· {FAULTS[kind]}")
        else:
            print(f"  panne prévue : {kind} à t={fmt_time(start)} pendant {fmt_time(duration)} · {FAULTS[kind]}")


def save_csv(stream, path: str):
    """Recopie le flux dans un CSV (même format que celui attendu par monitor train/check)."""
    import csv

    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = None
        for ts, values, truth in stream:
            if writer is None:
                writer = csv.writer(fh)
                writer.writerow(["datetime", *values, "panne_simulee"])
            writer.writerow([ts.isoformat(), *values.values(), truth or ""])
            yield ts, values, truth
    print(f"Mesures enregistrées dans {path}")


def show_only(stream, args) -> None:
    """Affiche les mesures telles qu'elles seraient envoyées, sans passerelle."""
    print(f"Machine virtuelle « {args.machine} » · affichage seul, rien n'est envoyé "
          f"(vitesse x{args.speed or '∞'}, Ctrl+C pour arrêter)")
    print_faults(args)
    header = None
    try:
        for i, (ts, values, truth) in enumerate(stream):
            tick = time.perf_counter()
            if header is None or i % 30 == 0:  # en-tête répété toutes les 30 lignes
                header = f"{'t':>5}  {'heure':8}  " + "  ".join(f"{SHORT.get(k, k):>12}" for k in values)
                print("\n" + header + "  machine")
            row = "  ".join(f"{v:>12.3f}" for v in values.values())
            print(f"{i:>5}  {ts:%H:%M:%S}  {row}  {'🔧 ' + truth if truth else 'normal'}")
            if args.speed:
                time.sleep(max(0.0, 1 / args.speed - (time.perf_counter() - tick)))
    except KeyboardInterrupt:
        print("\nAffichage interrompu.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="adresse de la passerelle")
    parser.add_argument("--machine", default="pompe-01")
    parser.add_argument("--source", choices=["synthetic", "skab"], default="synthetic")
    parser.add_argument("--duration", type=parse_time, default=1200,
                        help="temps simulé (synthetic) : 1200, 30min, 6h, 25j…")
    parser.add_argument("--step", type=int, default=1,
                        help="secondes de temps simulé entre deux mesures (ex. 120 pour simuler des jours vite)")
    parser.add_argument("--modes", type=parse_modes, default=None,
                        help="régimes de marche en boucle charge:durée, ex. 1:20min,0.6:10min,0:5min (0 = arrêt)")
    parser.add_argument("--fault", type=parse_fault, action="append", default=[],
                        help="panne à injecter : type@début:durée, ex. vanne@500:120 ou roulement@2j:20j")
    parser.add_argument("--intensity", type=float, default=1.0, help="gravité des pannes (0-1+)")
    parser.add_argument("--group", default="valve1", choices=["valve1", "valve2", "other"])
    parser.add_argument("--number", type=int, default=0)
    parser.add_argument("--speed", type=float, default=1.0, help="x1 = temps réel, 0 = le plus vite possible")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--key", help="clé d'appareil (défaut : data/device_key.txt écrit par la passerelle)")
    parser.add_argument("--dry-run", action="store_true",
                        help="n'envoie rien : affiche chaque mesure à l'écran (sans passerelle)")
    parser.add_argument("--out", help="enregistre aussi les mesures dans ce fichier CSV")
    args = parser.parse_args()
    for kind, *_ in args.fault:
        if kind not in FAULTS:
            parser.error(f"panne inconnue {kind!r}. Choix : {', '.join(FAULTS)}")

    stream = synthetic_stream(args) if args.source == "synthetic" else skab_stream(args)
    if args.out:
        stream = save_csv(stream, args.out)
    if args.dry_run:
        return show_only(stream, args)

    endpoint = f"{args.url}/api/machines/{args.machine}/readings"
    print(f"Machine virtuelle « {args.machine} » → {endpoint}  (vitesse x{args.speed or '∞'})")
    print_faults(args)

    session = requests.Session()
    key = args.key or os.getenv("MAINTENAI_DEVICE_KEY") or read_device_key()
    if not key:
        sys.exit("Clé d'appareil introuvable. Lancez d'abord la passerelle sur cet ordinateur "
                 "(elle crée data/device_key.txt) ou passez --key <clé affichée par la passerelle>.")
    session.headers["X-Device-Key"] = key
    last_state, last_truth, t_first, last_day = None, None, None, None
    wear = [(start + duration) for kind, start, duration in args.fault if kind in WEAR]
    failure_s = min(wear) if wear else None  # instant réel de la panne (secondes simulées)
    try:
        for i, (ts, values, truth) in enumerate(stream):
            tick = time.perf_counter()
            t_first = t_first or ts
            elapsed = (ts - t_first).total_seconds()
            clock = f"t={fmt_time(elapsed):>8}"
            reply = None
            for attempt in range(3):  # réseau d'usine : on retente avant d'abandonner
                try:
                    reply = session.post(endpoint, json={"timestamp": ts.isoformat(), "values": values},
                                         timeout=15)
                    break
                except requests.ConnectionError:
                    sys.exit(f"Passerelle injoignable sur {args.url}. Lancez d'abord : python -m maintenai.gateway")
                except requests.Timeout:
                    print(f"{clock}  ⏳ passerelle lente, nouvel essai ({attempt + 1}/3)")
            if reply is None:
                sys.exit("La passerelle ne répond plus.")
            status = reply.json()
            if reply.status_code != 200:
                sys.exit(f"Refusé par la passerelle : {status.get('error')}")

            if truth != last_truth:  # ce qui se passe « vraiment » dans la machine
                print(f"{clock}  🔧 machine : {truth or 'fonctionnement normal'}")
                last_truth = truth
            state = status.get("state")
            if state != last_state or status.get("event"):
                if state == "alerte" and status.get("event") == "start":
                    causes = ", ".join(f"{s['label']} {s['share']:.0%}"
                                       for s in status["alert_info"]["top_sensors"])
                    print(f"{clock}  ⚠️  ALERTE IA · {causes}")
                elif status.get("event") == "end":
                    print(f"{clock}  ✅ fin d'alerte IA")
                elif state in ("apprentissage", "entraîné"):
                    print(f"{clock}  ℹ️  passerelle : {state} {status.get('progress', '')}")
                elif state in ("arrêt", "stabilisation"):
                    print(f"{clock}  ⏸️  passerelle : {status.get('mode') or state}")
                elif state == "normal" and last_state in (None, "entraîné"):
                    print(f"{clock}  ℹ️  passerelle : surveillance active")
                elif state == "attention" and last_state == "normal":
                    print(f"{clock}  🟠 attention IA : comportement inhabituel (santé {status.get('health')} %)")
                last_state = state
            fc = status.get("forecast")
            if fc and fc.get("eta_days") is not None and int(elapsed // 86400) != last_day:
                last_day = int(elapsed // 86400)  # une ligne par jour simulé : IA contre réalité
                real = f" · réalité : {fmt_time(failure_s - elapsed)}" if failure_s and failure_s > elapsed else ""
                print(f"{clock}  📉 prévision IA : panne dans {fmt_time(fc['eta_days'] * 86400)} "
                      f"({fc['label']}){real}")
            if args.speed:
                time.sleep(max(0.0, 1 / args.speed - (time.perf_counter() - tick)))
    except KeyboardInterrupt:
        print("\nEnvoi interrompu.")
        return
    print(f"Terminé : {i + 1} mesures envoyées.")


if __name__ == "__main__":
    main()
