"""Historique de maintenance d'une usine (export GMAO : SAP PM, Maximo, CARL, Excel maison…).

L'administrateur importe un fichier CSV ou Excel depuis le tableau de bord. MaintenAI :
  1. reconnaît les colonnes (date, machine, problème, cause, action, durée), en français ou en anglais ;
  2. rattache chaque ordre de travail à une cause de la base de connaissances (mots-clés FR + EN) ;
  3. l'enregistre dans la base vectorielle (collection « historique ») ;
  4. pendant un diagnostic, retrouve les cas passés les plus proches (« Cas similaires dans votre historique »)
     et donne plus de poids aux causes qui reviennent souvent sur la machine.

Modèle de fichier à demander à une usine : docs/modele_export_GMAO.csv
"""
import csv
import hashlib
import io
import re
import threading
import time
import unicodedata
from pathlib import Path

from maintenai.assistant import vectorstore
from maintenai.config import DATA_DIR

HISTORY_DIR = DATA_DIR / "historique"
MAX_ROWS = 50_000
MAX_BYTES = 60 * 1024 * 1024

COLUMNS = {   # noms de colonnes reconnus (sans accents, minuscules)
    "date": ["date", "date debut", "date de debut", "date creation", "date de creation", "date ot", "date intervention",
             "created", "created on", "start date", "actstartdate", "bscstartdate", "reported date", "date signalement"],
    "machine": ["machine", "equipement", "equipment", "asset", "actif", "asset id", "assetid", "funcloc",
                "functional location", "poste technique", "code equipement", "tag", "repere"],
    "problem": ["probleme", "symptome", "description", "libelle", "texte", "short text", "shorttext", "texte court",
                "description du probleme", "constat", "defaut", "anomalie", "work description", "problem", "symptom"],
    "cause": ["cause", "cause racine", "origine", "root cause", "cause code", "failure cause", "code cause"],
    "action": ["action", "actions", "travaux", "travaux realises", "remede", "remedy", "solution", "intervention",
               "action corrective", "work done", "corrective action", "compte rendu"],
    "duration": ["duree", "duree h", "duree (h)", "duree heures", "temps (h)", "heures", "temps passe", "actual", "hours", "duration", "labor hours"],
}

# Rattachement à une cause de la base : du plus précis au plus général (français + anglais technicien)
CAUSE_PATTERNS = [
    ("bobinage", r"bobinage|rebobin|isolement|court.?circuit|winding|rewind|insulation"),
    ("garniture", r"garniture|presse.?etoupe|tresse|joint d.?arbre|etancheite arbre|shaft seal|mech\w* seal|gland|packing"),
    ("roulements", r"roulement|palier|bearing"),
    ("cavitation", r"cavitat|npsh"),
    ("alignement", r"align|accouplement|coupling"),
    ("desequilibre", r"desequilibr|balourd|equilibrag|unbalanc|imbalanc"),
    ("filtre", r"filtre|crepine|colmat|bouche|filter|strainer|clogg|blocked"),
    ("vanne", r"vanne|clapet|valve"),
    ("air", r"desamorc|reamorc|amorcage|air dans|poche d.?air|purge|lost prime|air ?lock"),
    ("roue", r"\broue\b|impulseur|impeller"),
    ("fixations", r"desserr|boulon|fixation|socle|loose|bolts? (missing|loose|broken)|mounts? (broken|cracked)"),
    ("ventilation", r"ventilat|refroidiss|capot moteur|motor fan|cooling fan"),
    ("capteur", r"capteur|sonde|transmetteur|sensor|transducer|gauge"),
    ("surcharge", r"surcharge|surintensite|grippe|bloque|overload|seized|jammed"),
    ("alimentation", r"\bphase|fusible|contacteur|disjonct|cable|electri|variateur|fuse|wiring|vfd|breaker"),
    ("tuyauterie", r"bride|raccord|tuyau|flexible|canalisation|hose|pipe|flange|fitting"),
]


def norm(text) -> str:
    text = unicodedata.normalize("NFKD", str(text or "").lower())
    return re.sub(r"\s+", " ", "".join(c for c in text if not unicodedata.combining(c))).strip()


def classify(*texts: str) -> str | None:
    """Cause de la base correspondant à un ordre de travail (la colonne « cause » d'abord)."""
    for text in texts:
        t = norm(text)
        if not t:
            continue
        for cause, pat in CAUSE_PATTERNS:
            if re.search(pat, t):
                return cause
    return None


def map_columns(header: list[str]) -> dict[str, int]:
    names = [re.sub(r"[_\s]+", " ", norm(h)).strip() for h in header]
    found = {}
    for field, options in COLUMNS.items():
        for i, n in enumerate(names):
            if n in options and i not in found.values():
                found[field] = i
                break
    if "problem" not in found:   # dernier recours : une colonne qui contient « description » ou « texte »
        for i, n in enumerate(names):
            if i not in found.values() and re.search(r"descr|texte|text|libelle|probl", n):
                found["problem"] = i
                break
    return found


def read_rows(filename: str, data: bytes) -> tuple[list[dict], dict]:
    """Lit un export CSV ou Excel ; renvoie (lignes normalisées, colonnes reconnues)."""
    if filename.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        rows = [["" if v is None else v for v in r] for r in wb.active.iter_rows(values_only=True)]
    else:
        text = None
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        sample = text[:5000]
        delim = max([";", ",", "\t", "|"], key=sample.count)
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    rows = [r for r in rows if any(str(c).strip() for c in r)]
    if len(rows) < 2:
        raise ValueError("fichier vide (il faut une ligne d'en-tête et au moins une ligne de données)")
    cols = map_columns([str(c) for c in rows[0]])
    if "problem" not in cols:
        raise ValueError("colonne « problème / description » introuvable. Colonnes reconnues : "
                         + ", ".join(sorted({o for opts in COLUMNS.values() for o in opts[:2]})))
    out = []
    for r in rows[1:MAX_ROWS + 1]:
        get = lambda f: str(r[cols[f]]).strip() if f in cols and cols[f] < len(r) else ""
        row = {f: get(f) for f in COLUMNS}
        if row["problem"] or row["action"]:
            row["date"] = row["date"][:19]
            out.append(row)
    return out, {f: str(rows[0][i]) for f, i in cols.items()}


def text_of(row: dict) -> str:
    return " | ".join(p for p in (row.get("problem"), row.get("cause") and "cause : " + row["cause"],
                                  row.get("action") and "action : " + row["action"]) if p)


class History:
    """Import et recherche dans l'historique de maintenance (collection « historique »)."""

    def __init__(self, folder: Path = HISTORY_DIR, embed=None):
        self.dir = folder
        self._embed = embed
        self.lock = threading.Lock()
        self.state = {"running": False, "current": None, "errors": [], "last": None}
        self._stats_cache: tuple[float, dict] | None = None

    def embed(self, texts):
        if self._embed is None:
            from maintenai.assistant.ollama_client import embed
            return embed(texts)
        return self._embed(texts)

    def store(self):
        return vectorstore.get_store()

    # --- import -----------------------------------------------------------------------------
    def import_file(self, filename: str, data: bytes, store=None, progress=None) -> dict:
        """Import synchrone (utilisé par le thread d'arrière-plan et par les tests)."""
        store = store or self.store()
        if store is None:
            raise RuntimeError("base vectorielle indisponible")
        progress = progress or (lambda m: None)
        rows, cols = read_rows(filename, data)
        digest = hashlib.sha1(data).hexdigest()[:12]
        source = Path(filename).name
        store.delete_where(vectorstore.HISTORY, "file", source)
        done = 0
        for k in range(0, len(rows), 64):
            part = rows[k:k + 64]
            vectors = self.embed([text_of(r) for r in part])
            payloads = [{**r, "file": source, "kb_cause": classify(r["cause"], r["problem"], r["action"])} for r in part]
            store.add(vectorstore.HISTORY, vectors, payloads,
                      [vectorstore.point_id("historique", digest, k + i) for i in range(len(part))])
            done += len(part)
            progress(f"{source} : {done}/{len(rows)} ordres de travail")
        self._stats_cache = None
        mapped = sum(1 for r in rows if classify(r["cause"], r["problem"], r["action"]))
        return {"file": source, "rows": len(rows), "columns": cols, "mapped": mapped}

    def start_import(self, filename: str, data: bytes) -> dict:
        if len(data) > MAX_BYTES:
            raise ValueError("fichier trop gros (60 Mo au plus)")
        if not filename.lower().endswith((".csv", ".txt", ".xlsx", ".xlsm")):
            raise ValueError("format attendu : CSV ou Excel (.xlsx)")
        rows, cols = read_rows(filename, data)      # vérifie le fichier tout de suite (erreur claire)
        with self.lock:
            if self.state["running"]:
                raise ValueError("un import est déjà en cours")
            self.state.update(running=True, errors=[], current="préparation…")
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / Path(filename).name).write_bytes(data)    # copie de l'export importé

        def run():
            try:
                result = self.import_file(filename, data, progress=self._progress)
                with self.lock:
                    self.state["last"] = {"at": time.time(), **result}
            except Exception as exc:
                with self.lock:
                    self.state["errors"] = [str(exc)]
            with self.lock:
                self.state.update(running=False, current=None)

        threading.Thread(target=run, daemon=True, name="import-historique").start()
        return {"file": Path(filename).name, "rows": len(rows), "columns": cols}

    def _progress(self, text: str) -> None:
        with self.lock:
            self.state["current"] = text

    def remove(self, filename: str) -> dict:
        store = self.store()
        if store is None:
            raise RuntimeError("base vectorielle indisponible")
        store.delete_where(vectorstore.HISTORY, "file", Path(filename).name)
        self._stats_cache = None
        return {"removed": Path(filename).name}

    # --- consultation -------------------------------------------------------------------------
    def files(self, store=None) -> list[dict]:
        store = store or self.store()
        out: dict[str, dict] = {}
        if store is not None:
            for p in store.payloads(vectorstore.HISTORY, ["file", "machine", "date", "kb_cause"]):
                d = out.setdefault(p.get("file"), {"file": p.get("file"), "rows": 0, "machines": set(), "mapped": 0,
                                                   "first": None, "last": None})
                d["rows"] += 1
                d["mapped"] += bool(p.get("kb_cause"))
                if p.get("machine"):
                    d["machines"].add(p["machine"])
                if p.get("date"):
                    d["first"] = min(filter(None, [d["first"], p["date"]]))
                    d["last"] = max(filter(None, [d["last"], p["date"]]))
        return [{**d, "machines": len(d["machines"])} for d in out.values()]

    def status(self) -> dict:
        with self.lock:
            return dict(self.state)

    def similar(self, text: str, machine: str | None = None, k: int = 3, store=None,
                min_score: float = 0.55, cause: str | None = None) -> list[dict]:
        """Cas passés les plus proches ; ceux de la même machine d'abord.

        Si `cause` est donnée (cause proposée par le diagnostic) : les cas rattachés à cette cause passent
        devant, ceux rattachés à une autre cause sont écartés, les cas non rattachés doivent être très proches."""
        store = store or self.store()
        if store is None or not text.strip() or not store.count(vectorstore.HISTORY):
            return []
        try:
            q = self.embed([text])[0]
        except Exception:
            return []
        def keep(h):
            if h["score"] < min_score:
                return False
            if cause and h.get("kb_cause") and h["kb_cause"] != cause:
                return False
            return not cause or h.get("kb_cause") == cause or h["score"] >= min_score + 0.1

        def rank(found):
            return sorted((h for h in found if keep(h)),
                          key=lambda h: (cause is not None and h.get("kb_cause") == cause, h["score"]), reverse=True)

        hits = rank(store.search(vectorstore.HISTORY, q, k=k * 5, where={"machine": machine})) if machine else []
        seen = {(h.get("problem"), h.get("date"), h.get("machine")) for h in hits}
        for h in rank(store.search(vectorstore.HISTORY, q, k=k * 10)):
            if len(hits) >= k:
                break
            if (h.get("problem"), h.get("date"), h.get("machine")) not in seen:
                hits.append(h)
                seen.add((h.get("problem"), h.get("date"), h.get("machine")))
        return [{"date": h.get("date"), "machine": h.get("machine"), "problem": h.get("problem"),
                 "cause": h.get("cause"), "action": h.get("action"), "kb_cause": h.get("kb_cause"),
                 "file": h.get("file"), "score": round(h["score"], 3)} for h in hits[:k]]

    def cause_counts(self, machine: str | None, store=None) -> dict[str, int]:
        """Nombre de fois où chaque cause de la base apparaît dans l'historique de cette machine."""
        if not machine:
            return {}
        store = store or self.store()
        if store is None:
            return {}
        now = time.time()
        if self._stats_cache is None or now - self._stats_cache[0] > 300:
            stats: dict[str, dict[str, int]] = {}
            for p in store.payloads(vectorstore.HISTORY, ["machine", "kb_cause"]):
                if p.get("machine") and p.get("kb_cause"):
                    m = stats.setdefault(p["machine"], {})
                    m[p["kb_cause"]] = m.get(p["kb_cause"], 0) + 1
            self._stats_cache = (now, stats)
        return dict(self._stats_cache[1].get(machine, {}))
