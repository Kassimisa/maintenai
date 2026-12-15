"""Exploite les données publiques de maintenance téléchargées dans data/public_maintenance/.

1. Inventaire des jeux de données (taille, licence, contenu).
2. Compréhension des comptes rendus réels : les symptômes reconnus par l'assistant sont comparés
   aux modes de défaillance ISO 14224 notés par des experts (jeu FMC-MWO2KG). Le vocabulaire a été
   enrichi en regardant seulement la partie « train » ; le score honnête est celui de dev + test.
3. Ce qui casse vraiment sur les pompes : 700 000 ordres de travail réels (engins miniers, UWA)
   filtrés sur « pump » et classés par symptôme et par action.
4. Connaissance experte capteurs ↔ modes de défaillance (FailureSensorIQ, IBM) pour la pompe,
   le moteur électrique, le compresseur et le ventilateur : base pour étendre l'assistant.

Usage :
    python scripts/public_data_report.py            # écrit results/public_data_report.md
    python scripts/public_data_report.py --llm      # + test du modèle local sur les comptes rendus (lent)
"""
import argparse
import collections
import csv
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from maintenai.assistant.diagnose import find_symptoms  # noqa: E402
from maintenai.assistant.kb import SYMPTOMS  # noqa: E402

DATA = ROOT / "data" / "public_maintenance"
OUT = ROOT / "results" / "public_data_report.md"
FMC = DATA / "llm-fmc" / "llm-fmc-main" / "input_data" / "raw"
WO = DATA / "pdl_excavator" / "pdl_excavator-main" / "data"
FSIQ = DATA / "assetopsbench" / "data" / "failuresensoriq_standard" / "all.jsonl"

# Mode de défaillance ISO 14224 -> symptôme de l'assistant (les autres modes n'ont pas d'équivalent)
ISO_TO_SYMPTOM = {
    "Leaking": "fuite", "Overheating": "surchauffe", "Vibration": "vibration", "Noise": "bruit",
    "Abnormal instrument reading": "mesure", "Low output": "debit", "Failure to start on demand": "demarrage",
    "Electrical": "courant",
}

ACTIONS = {
    "remplacer": r"\b(replace|repl|change|changed|changeout|c/o|swap|new)\b",
    "réparer / ressouder": r"\b(repair|rep|weld|reweld|rebuild|fix|fixed)\b",
    "contrôler / diagnostiquer": r"\b(check|chk|inspect|investigate|test|diagnose|fault find)\b",
    "resserrer / régler": r"\b(tighten|retighten|adjust|reset|realign|align)\b",
    "étanchéité (joint, flexible)": r"\b(reseal|seal|o-ring|oring|gasket|hose)\b",
    "nettoyer / déboucher": r"\b(clean|flush|unblock|clear)\b",
}

DATASETS = [
    ("FMC-MWO2KG (llm-fmc)", "llm-fmc", "~600 comptes rendus réels annotés par des experts en 22 modes de défaillance ISO 14224",
     "aucune licence indiquée : usage interne (évaluation) seulement"),
    ("MaintIE", "maintie", "1 076 ordres de travail annotés finement (objets, états, activités, relations) + 7 000 annotés automatiquement",
     "MIT"),
    ("MaintNorm", "maintnorm", "corpus de normalisation du langage des techniciens (abréviations, fautes)", "MIT"),
    ("Ordres de travail engins miniers (UWA PDL)", "pdl_excavator", "≈ 700 000 ordres de travail réels anonymisés + 5 485 sur pelles",
     "CC0 / CC-BY-4.0"),
    ("Ontologie ISO 14224", "14224ontologies_public", "vocabulaire des équipements et modes de défaillance ISO 14224, exemple d'AMDEC",
     "MIT"),
    ("AMDEC hybride (FMEA)", "Paper_Archive_Hybrid_RAG_FMEA", "tableaux AMDEC utilisés pour une recherche par graphe + RAG", "MIT"),
    ("MTBF depuis ordres de travail", "mtbf_from_mwo_export", "méthode de calcul de fiabilité (MTBF) à partir d'un export de GMAO",
     "Apache-2.0"),
    ("Code MWO2KG / Echidna", "mwo2kg-and-echidna", "graphe de connaissances construit depuis des ordres de travail", "Apache-2.0"),
    ("Carnet de maintenance aviation (Zenodo, issu de MaintNet)", "zenodo_aviation_logbook",
     "≈ 6 000 interventions : problème, action, pièce", "CC-BY-4.0"),
    ("AssetOpsBench (IBM)", "assetopsbench", "2 667 questions d'experts capteurs ↔ modes de défaillance (FailureSensorIQ) + scénarios "
     "d'agents de maintenance (pompe hydraulique, compresseur…)", "Apache-2.0"),
]


def fmt(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def size_mb(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1e6 if path.exists() else 0.0


def read_fmc(split: str) -> list[tuple[str, str]]:
    rows = []
    for line in (FMC / f"{split}.txt").read_text(encoding="utf-8").splitlines():
        if "," in line:
            text, label = line.rsplit(",", 1)
            rows.append((text.strip(), label.strip()))
    return rows


def fmc_scores(rows) -> dict:
    per = collections.defaultdict(lambda: [0, 0])
    predicted = correct_pred = 0
    for text, label in rows:
        found = find_symptoms(text)
        if label in ISO_TO_SYMPTOM:
            per[label][1] += 1
            per[label][0] += ISO_TO_SYMPTOM[label] in found
            if found:
                predicted += 1
                correct_pred += ISO_TO_SYMPTOM[label] in found
    hit, tot = sum(v[0] for v in per.values()), sum(v[1] for v in per.values())
    return {"per": dict(per), "recall": hit / tot if tot else 0, "n": tot,
            "precision": correct_pred / predicted if predicted else 0, "answered": predicted}


def llm_scores(rows, limit: int = 60) -> dict | None:
    from maintenai.assistant.llm import LocalLLM
    llm = LocalLLM()
    if not llm.available():
        return None
    sample = [(t, l) for t, l in rows if l in ISO_TO_SYMPTOM][:limit]
    hit, t0 = 0, time.time()
    for text, label in sample:
        hit += ISO_TO_SYMPTOM[label] in llm.classify(text)
    return {"recall": hit / len(sample), "n": len(sample), "s_per_item": (time.time() - t0) / len(sample)}


def pump_work_orders() -> dict:
    texts = []
    big = WO / "wo-mobileequip-anon-600k.csv"
    if big.exists():
        with big.open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                texts.append(((r.get("ShortText") or "") + " | " + (r.get("FuncLocDesc") or "")).lower())
    small = WO / "Excavator_2015_Raw_ForPDL.csv"
    if small.exists():
        with small.open(encoding="utf-8", errors="replace") as f:
            for r in csv.DictReader(f):
                texts.append((r.get("OriginalShorttext") or "").lower())
    pumps = [t for t in texts if re.search(r"\bpumps?\b", t)]
    sym = collections.Counter()
    for t in pumps:
        for s in set(find_symptoms(t.split(" | ")[0])):
            sym[s] += 1
    act = collections.Counter()
    for t in pumps:
        for name, rx in ACTIONS.items():
            if re.search(rx, t.split(" | ")[0]):
                act[name] += 1
    words = collections.Counter(w for t in pumps for w in re.findall(r"[a-z]{4,}", t.split(" | ")[0])
                                if w not in {"pump", "pumps", "replace", "with", "from", "check", "repair"})
    return {"total": len(texts), "pumps": len(pumps), "symptoms": sym, "actions": act, "words": words.most_common(25)}


def fsiq_knowledge() -> dict:
    rows = [json.loads(line) for line in FSIQ.read_text(encoding="utf-8").splitlines() if line.strip()]
    out = {}
    for asset in ("pump", "electric motor", "compressor", "fan"):
        modes, sensors = collections.Counter(), collections.Counter()
        n = 0
        for r in rows:
            if r.get("asset_name") != asset:
                continue
            n += 1
            m = re.search(r"failure event (.+?) occurs", r["question"])
            if m:
                modes[m.group(1).strip()] += 1
            for opt, ok in zip(r.get("options", []), r.get("correct", [])):
                if ok and r.get("relevancy", "").startswith("relevant_sensors"):
                    sensors[opt] += 1
        out[asset] = {"questions": n, "modes": [m for m, _ in modes.most_common(12)],
                      "sensors": [s for s, _ in sensors.most_common(10)]}
    return {"total": len(rows), "assets": out}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true", help="évalue aussi le modèle local (≈ 5–10 s par compte rendu)")
    args = ap.parse_args()
    lines = ["# Données publiques de maintenance : inventaire et premiers résultats", "",
             f"Généré le {time.strftime('%d/%m/%Y')} par `scripts/public_data_report.py`. Données dans "
             "`data/public_maintenance/` (non publiées sur GitHub ; chacune garde sa licence).", "",
             "## 1. Inventaire", "", "| Jeu de données | Contenu | Licence | Taille |", "|---|---|---|---|"]
    for name, folder, what, lic in DATASETS:
        lines.append(f"| {name} | {what} | {lic} | {size_mb(DATA / folder):.1f} Mo |")

    train = fmc_scores(read_fmc("train"))
    held = fmc_scores(read_fmc("dev") + read_fmc("test"))
    lines += ["", "## 2. L'assistant comprend-il de vrais comptes rendus de techniciens ?", "",
              "Comptes rendus réels (anglais, très abrégés : « spaying slurry », « wont reset »), modes de défaillance "
              "notés par des experts. On ne garde que les 8 modes qui correspondent à un symptôme de l'assistant.", "",
              "| Partie | Comptes rendus | Symptôme juste trouvé (rappel) | Justesse quand il répond (précision) |",
              "|---|---|---|---|",
              f"| train (a servi à enrichir le vocabulaire) | {train['n']} | {train['recall']:.0%} | {train['precision']:.0%} |",
              f"| **dev + test (jamais vus)** | **{held['n']}** | **{held['recall']:.0%}** | **{held['precision']:.0%}** |", "",
              "Par mode (dev + test) : " + ", ".join(f"{k} {v[0]}/{v[1]}" for k, v in sorted(held["per"].items())) + "."]
    if args.llm:
        res = llm_scores(read_fmc("dev") + read_fmc("test"))
        if res:
            lines += ["", f"Modèle local seul (`classify`) sur {res['n']} comptes rendus jamais vus : rappel "
                          f"**{res['recall']:.0%}**, {res['s_per_item']:.1f} s par compte rendu."]

    wo = pump_work_orders()
    lines += ["", "## 3. Ce qui arrive vraiment aux pompes (ordres de travail réels)", "",
              f"{fmt(wo['total'])} ordres de travail réels (engins miniers, Australie) ; **{fmt(wo['pumps'])}** concernent une pompe.",
              "", "| Symptôme reconnu dans le texte | Ordres de travail | Part |", "|---|---|---|"]
    tot = sum(wo["symptoms"].values()) or 1
    for s, n in wo["symptoms"].most_common():
        lines.append(f"| {SYMPTOMS[s]['label']} | {fmt(n)} | {n / tot:.0%} |")
    lines += ["", "| Action réalisée | Ordres de travail |", "|---|---|"]
    for a, n in wo["actions"].most_common():
        lines.append(f"| {a} | {fmt(n)} |")
    lines += ["", "Mots les plus fréquents : " + ", ".join(f"{w} ({n})" for w, n in wo["words"]) + ".", "",
              "⚠️ Ce sont surtout des **pompes hydrauliques d'engins**, pas des pompes centrifuges d'usine : "
              "utile pour le vocabulaire et l'ordre de grandeur, pas pour fixer les probabilités de MaintenAI."]

    fs = fsiq_knowledge()
    lines += ["", "## 4. Connaissance experte capteurs ↔ modes de défaillance (FailureSensorIQ)", "",
              f"{fs['total']} questions d'experts. Pour les machines proches de vos clients :", ""]
    for asset, d in fs["assets"].items():
        lines += [f"**{asset}** ({d['questions']} questions)",
                  f"- modes de défaillance : {', '.join(d['modes'])}",
                  f"- capteurs les plus utiles : {', '.join(d['sensors'])}", ""]
    lines += ["Usage prévu : point de départ pour ajouter le **moteur électrique**, le **compresseur** et le "
              "**ventilateur** à la base de connaissances, et pour tester les connaissances du modèle local."]
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
