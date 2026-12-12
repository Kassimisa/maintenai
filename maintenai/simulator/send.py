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

Format d'une panne : type@début:durée (en secondes depuis le démarrage), ex. surchauffe@600:200
Types : vanne, desequilibre, cavitation, surchauffe, capteur
"""
import argparse
import sys
import time
from datetime import datetime, timedelta

import requests

from maintenai.simulator.pump import FAULTS, PumpSimulator


def parse_fault(text: str) -> tuple[str, int, int]:
    try:
        kind, rest = text.split("@")
        start, duration = rest.split(":")
        return kind, int(start), int(duration)
    except ValueError:
        raise argparse.ArgumentTypeError(f"format attendu type@début:durée, reçu {text!r}")


def synthetic_stream(args):
    sim = PumpSimulator(seed=args.seed)
    for kind, start, duration in args.fault:
        sim.add_fault(kind, start, duration, args.intensity)
    t0 = datetime.now().replace(microsecond=0)
    for i in range(args.duration):
        active = sim.active_faults()
        yield t0 + timedelta(seconds=i), sim.step(), ", ".join(active) or None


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
        print(f"  panne prévue : {kind} à t={start}s pendant {duration}s · {FAULTS[kind]}")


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
    parser.add_argument("--duration", type=int, default=1200, help="secondes simulées (synthetic)")
    parser.add_argument("--fault", type=parse_fault, action="append", default=[],
                        help="panne à injecter : type@début:durée (répétable)")
    parser.add_argument("--intensity", type=float, default=1.0, help="gravité des pannes (0-1+)")
    parser.add_argument("--group", default="valve1", choices=["valve1", "valve2", "other"])
    parser.add_argument("--number", type=int, default=0)
    parser.add_argument("--speed", type=float, default=1.0, help="x1 = temps réel, 0 = le plus vite possible")
    parser.add_argument("--seed", type=int, default=None)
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
    last_state, last_truth = None, None
    try:
        for i, (ts, values, truth) in enumerate(stream):
            tick = time.perf_counter()
            reply = None
            for attempt in range(3):  # réseau d'usine : on retente avant d'abandonner
                try:
                    reply = session.post(endpoint, json={"timestamp": ts.isoformat(), "values": values},
                                         timeout=15)
                    break
                except requests.ConnectionError:
                    sys.exit(f"Passerelle injoignable sur {args.url}. Lancez d'abord : python -m maintenai.gateway")
                except requests.Timeout:
                    print(f"t={i:5d}s  ⏳ passerelle lente, nouvel essai ({attempt + 1}/3)")
            if reply is None:
                sys.exit("La passerelle ne répond plus.")
            status = reply.json()
            if reply.status_code != 200:
                sys.exit(f"Refusé par la passerelle : {status.get('error')}")

            if truth != last_truth:  # ce qui se passe « vraiment » dans la machine
                print(f"t={i:5d}s  🔧 machine : {truth or 'fonctionnement normal'}")
                last_truth = truth
            state = status.get("state")
            if state != last_state or status.get("event"):
                if state == "alerte" and status.get("event") == "start":
                    causes = ", ".join(f"{s['label']} {s['share']:.0%}"
                                       for s in status["alert_info"]["top_sensors"])
                    print(f"t={i:5d}s  ⚠️  ALERTE IA · {causes}")
                elif status.get("event") == "end":
                    print(f"t={i:5d}s  ✅ fin d'alerte IA")
                elif state in ("apprentissage", "entraîné"):
                    print(f"t={i:5d}s  ℹ️  passerelle : {state} {status.get('progress', '')}")
                elif state == "normal" and last_state in (None, "entraîné"):
                    print(f"t={i:5d}s  ℹ️  passerelle : surveillance active")
                elif state == "attention" and last_state == "normal":
                    print(f"t={i:5d}s  🟠 attention IA : comportement inhabituel (santé {status.get('health')} %)")
                last_state = state
            if args.speed:
                time.sleep(max(0.0, 1 / args.speed - (time.perf_counter() - tick)))
    except KeyboardInterrupt:
        print("\nEnvoi interrompu.")
        return
    print(f"Terminé : {i + 1} mesures envoyées.")


if __name__ == "__main__":
    main()
