"""Évalue le diagnostic guidé avec des techniciens simulés.

Pour chaque cause de la base, un technicien virtuel décrit les symptômes principaux de cette
cause, puis répond aux questions comme sur une vraie machine en panne de cette cause
(« oui » avec la probabilité donnée par la base, parfois « je ne sais pas » ou une erreur).
Il dit « réparé » seulement si l'assistant propose la bonne cause.

On mesure aussi la compréhension de descriptions écrites comme sur le terrain (fautes,
abréviations, négations).

Usage :
    python scripts/assistant_eval.py
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from maintenai.assistant.diagnose import Diagnosis, find_symptoms  # noqa: E402
from maintenai.assistant.kb import CAUSES, QUESTIONS, SYMPTOMS  # noqa: E402

PHRASES = [
    ("la pompe vibre beaucoup depuis ce matin", {"vibration"}),
    ("ya un bruit bizare comme du gravier", {"bruit"}),
    ("le debit a baisser, presque plus d'eau qui sort", {"debit"}),
    ("le moteur chofe trop", {"surchauffe"}),
    ("sa fuit au niveau de l'arbre", {"fuite"}),
    ("le disjoncteur saute tout le temps", {"courant"}),
    ("la pompe ne demarre pas, le moteur ronfle", {"demarrage", "bruit"}),
    ("la pression est basse et le débit faible", {"pression", "debit"}),
    ("vibrasion et bruit fort", {"vibration", "bruit"}),
    ("pas de fuite mais elle vibre", {"vibration"}),
    ("le capteur affiche une valeur bizarre", {"mesure"}),
    ("odeur de brûlé sur le moteur", {"surchauffe"}),
    ("La pompe tremble et fait du bruit", {"vibration", "bruit"}),
    ("il y a une flaque sous la pompe", {"fuite"}),
    ("le relais thermique a déclenché", {"courant"}),
    ("elle n'aspire plus rien", {"debit"}),
    ("grincement au niveau du palier", {"bruit"}),
    ("temperature moteur tres haute", {"surchauffe"}),
    ("la pompe est désamorcée", {"debit"}),
    ("manometre indique une pression anormale", {"pression"}),
]


def simulate(cause: str, rng: random.Random, noise: float = 0.1, n_symptoms: int = 2) -> dict:
    sym = sorted(CAUSES[cause]["symptoms"].items(), key=lambda kv: -kv[1])
    told = [s for s, p in sym[:n_symptoms] if rng.random() < p or s == sym[0][0]]
    text = " et ".join(SYMPTOMS[s]["label"].lower() for s in told)
    d = Diagnosis()
    msgs = d.start(text)
    proposals, first = 0, None
    for _ in range(40):
        if d.stage in ("done", "escalate"):
            break
        if d.stage == "proposal":
            proposals += 1
            first = first or d.proposed
            msgs = d.reply("oui c'est réparé" if d.proposed == cause else "non toujours pas")
            continue
        q = QUESTIONS[d.question]
        y = q["yes"].get(cause, q["other"])
        r = rng.random()
        if r < noise / 2:
            ans = "je sais pas"
        elif r < noise:
            ans = "non" if rng.random() < y else "oui"  # erreur du technicien
        else:
            ans = "oui" if rng.random() < y else "non"
        msgs = d.reply(ans)
    return {"cause": cause, "first_ok": first == cause, "fixed": d.stage == "done",
            "proposals": proposals, "questions": len(d.answers), "msgs": msgs}


def evaluate(trials: int = 40, seed: int = 0, noise: float = 0.1) -> dict:
    rng = random.Random(seed)
    runs = [simulate(c, rng, noise) for c in CAUSES for _ in range(trials)]
    per_cause = {}
    for c in CAUSES:
        rs = [r for r in runs if r["cause"] == c]
        per_cause[c] = {"first": sum(r["first_ok"] for r in rs) / len(rs),
                        "fixed": sum(r["fixed"] for r in rs) / len(rs),
                        "questions": sum(r["questions"] for r in rs) / len(rs)}
    n = len(runs)
    parse_ok = sum(set(find_symptoms(p)) == exp for p, exp in PHRASES)
    return {
        "runs": n,
        "first_ok": sum(r["first_ok"] for r in runs) / n,
        "fixed": sum(r["fixed"] for r in runs) / n,
        "fixed_2": sum(r["fixed"] and r["proposals"] <= 2 for r in runs) / n,
        "questions": sum(r["questions"] for r in runs) / n,
        "per_cause": per_cause,
        "parse": (parse_ok, len(PHRASES)),
        "parse_fail": [(p, sorted(find_symptoms(p)), sorted(e)) for p, e in PHRASES if set(find_symptoms(p)) != e],
    }


if __name__ == "__main__":
    res = evaluate()
    print(f"Diagnostics simulés : {res['runs']} ({len(CAUSES)} causes × 40, 10 % de réponses incertaines ou fausses)")
    print(f"  Bonne cause proposée en premier : {res['first_ok']:.0%}")
    print(f"  Réparé en 2 propositions au plus : {res['fixed_2']:.0%}")
    print(f"  Réparé au final                 : {res['fixed']:.0%}")
    print(f"  Questions posées en moyenne     : {res['questions']:.1f}")
    print("\n  Par cause (1re proposition juste · réparé · questions) :")
    for c, v in res["per_cause"].items():
        print(f"    {CAUSES[c]['label'][:55]:55s} {v['first']:5.0%} {v['fixed']:5.0%} {v['questions']:5.1f}")
    ok, n = res["parse"]
    print(f"\nDescriptions comprises : {ok}/{n}")
    for p, got, exp in res["parse_fail"]:
        print(f"  ✗ « {p} » → {got} (attendu {exp})")
