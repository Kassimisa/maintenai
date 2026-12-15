"""Cas réels : ce que des techniciens ont vraiment écrit et fait, pour chaque cause de la base.

Source : ordres de travail réels anonymisés (UWA NLP-TLP, engins miniers, Australie, ~700 000 lignes),
filtrés sur les pompes. Ce sont surtout des pompes hydrauliques et de carburant : on n'en tire PAS de
pourcentages pour la base, seulement des comptes et des exemples réels, affichés à côté du diagnostic.

    python scripts/build_real_cases.py      → maintenai/assistant/real_cases.json (petit fichier)
"""
import collections
import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WO = ROOT / "data" / "public_maintenance" / "pdl_excavator" / "pdl_excavator-main" / "data" / "wo-mobileequip-anon-600k.csv"
OUT = ROOT / "maintenai" / "assistant" / "real_cases.json"

# Mots des ordres de travail (anglais technicien) pour chaque cause de la base
PATTERNS = {   # volontairement strict : mieux vaut peu d'exemples justes que beaucoup de faux
    "garniture": r"\bshaft seals?\b|\bgland\b|\bpacking\b|\bmech\w* seals?\b",
    "tuyauterie": r"\bleak\w*\b.*\b(hoses?|lines?|fittings?|pipes?|flanges?)\b|\b(hoses?|lines?|fittings?|pipes?|flanges?)\b.*\bleak",
    "roulements": r"\bbearings?\b",
    "alignement": r"\balign\w*|\bcouplings?\b",
    "filtre": r"\bfilters?\b|\bstrainers?\b|\bblocked\b|\bclogged\b",
    "vanne": r"\bvalves?\b.*\b(stuck|sticking|seized|blocked|jammed)|\b(stuck|sticking|seized|blocked|jammed)\b.*\bvalves?\b",
    "surcharge": r"\boverload\w*|\bseized\b|\bjammed\b",
    "fixations": r"\bloose\b|\bbolts? (missing|loose|broken|sheared)|\bmount\w* (broken|cracked|loose)",
    "air": r"\bair ?lock\w*|\bcavitat\w*|\blo(st|ss of) prime\b|\bair in\b",
    "desequilibre": r"\bvibrat\w*|\bunbalanc\w*|\bimbalanc\w*",
    "alimentation": r"\bwiring\b|\bcables?\b|\belectrical\b|\bfuses?\b",
    "capteur": r"\bsensors?\b|\btransducers?\b|\bgauges?\b",
}
ACTIONS = {
    "remplacer": r"\breplace\w*|\bc/o\b|\bchange ?out\b|\bchangeout\b",
    "réparer": r"\brepair\w*|\bfix\w*|\breseal\w*|\brebuild\b|\boverhaul\w*",
    "contrôler": r"\bcheck\w*|\binspect\w*|\binvestigat\w*|\btest\w*",
    "resserrer / régler": r"\btighten\w*|\badjust\w*|\balign\w*|\bretorque\b",
    "nettoyer": r"\bclean\w*|\bflush\w*",
    "graisser": r"\bgrease\w*|\blubric\w*",
}


def main() -> None:
    if not WO.exists():
        raise SystemExit(f"Données absentes : {WO}")
    texts = []
    with WO.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            t = " ".join((r.get("ShortText") or "").lower().split())
            if re.search(r"\bpumps?\b", t):
                texts.append(t)
    out = {"source": "Ordres de travail réels anonymisés (UWA NLP-TLP, engins miniers, Australie)",
           "pump_orders": len(texts), "causes": {}}
    for cause, pat in PATTERNS.items():
        hits = [t for t in texts if re.search(pat, t)]
        if len(hits) < 5:
            continue
        acts = collections.Counter(a for t in hits for a, ap in ACTIONS.items() if re.search(ap, t))
        common = [t for t, _ in collections.Counter(hits).most_common(40) if 12 <= len(t) <= 60]
        out["causes"][cause] = {
            "count": len(hits),
            "actions": [{"action": a, "share": round(n / len(hits), 2)} for a, n in acts.most_common(3)],
            "examples": common[:3],
        }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(texts)} ordres de travail sur des pompes → {OUT.name}")
    for c, d in out["causes"].items():
        print(f"  {c:13} {d['count']:5}  {d['actions'][:2]}  {d['examples'][:2]}")


if __name__ == "__main__":
    main()
