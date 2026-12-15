"""Indexe les manuels PDF de data/manuals/ dans la base vectorielle (Qdrant local).

Chaque page est découpée en morceaux ; on garde le fichier, la page et une empreinte du fichier,
pour citer la source et ne ré-indexer que les manuels nouveaux ou modifiés.

Usage (passerelle arrêtée ; sinon ajoutez les manuels depuis le tableau de bord) :
    python -m maintenai.assistant.ingest            synchronise data/manuals → base
    python -m maintenai.assistant.ingest --rebuild  ré-indexe tout
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

import numpy as np
from pypdf import PdfReader

from maintenai.assistant import vectorstore
from maintenai.assistant.ollama_client import embed
from maintenai.config import INDEX_DIR, MANUALS_DIR


def chunk_text(text: str, max_chars: int = 1000, overlap: int = 150) -> list[str]:
    """Découpe un texte en morceaux qui se chevauchent légèrement."""
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    chunks, start = [], 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        chunks.append(text[start:end])
        if end == len(text):
            break
        start = end - overlap
    return chunks


def read_pdf(path: Path) -> list[dict]:
    chunks = []
    for page_no, page in enumerate(PdfReader(str(path)).pages, start=1):
        for piece in chunk_text(page.extract_text() or ""):
            chunks.append({"source": path.name, "page": page_no, "text": piece})
    return chunks


def file_hash(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()[:16]


def embed_all(texts: list[str], batch: int = 32) -> list[list[float]]:
    vectors = []
    for i in range(0, len(texts), batch):
        vectors.extend(embed(texts[i:i + batch]))
    return vectors


def index_pdf(store, path: Path, progress=print) -> int:
    """(Ré)indexe un manuel ; renvoie le nombre d'extraits."""
    chunks = read_pdf(path)
    if not chunks:
        raise ValueError(f"{path.name} : aucun texte (PDF scanné ? il faudrait un OCR)")
    digest = file_hash(path)
    progress(f"{path.name} : {len(chunks)} extraits, calcul des vecteurs…")
    vectors = embed_all([c["text"] for c in chunks])
    store.delete_where(vectorstore.MANUALS, "source", path.name)
    store.add(vectorstore.MANUALS, vectors,
              [{**c, "hash": digest} for c in chunks],
              [vectorstore.point_id(path.name, digest, i) for i in range(len(chunks))])
    return len(chunks)


def migrate_numpy(store, index_dir: Path = INDEX_DIR, manuals_dir: Path = MANUALS_DIR, progress=print) -> int:
    """Reprend l'ancien index (fichiers numpy) sans recalculer les vecteurs."""
    vec, meta = index_dir / "vectors.npy", index_dir / "chunks.json"
    if store.count(vectorstore.MANUALS) or not (vec.exists() and meta.exists()):
        return 0
    vectors = np.load(vec)
    chunks = json.loads(meta.read_text(encoding="utf-8"))
    hashes = {p.name: file_hash(p) for p in manuals_dir.glob("*.pdf")}
    keep = [i for i, c in enumerate(chunks) if c["source"] in hashes]
    if not keep:
        return 0
    counters: dict[str, int] = {}
    ids = []
    for i in keep:
        src = chunks[i]["source"]
        ids.append(vectorstore.point_id(src, hashes[src], counters.setdefault(src, 0)))
        counters[src] += 1
    store.add(vectorstore.MANUALS, vectors[keep],
              [{**chunks[i], "hash": hashes[chunks[i]["source"]]} for i in keep], ids)
    progress(f"Ancien index repris : {len(keep)} extraits")
    return len(keep)


def sync(store, manuals_dir: Path = MANUALS_DIR, rebuild: bool = False, progress=print) -> dict:
    """Indexe les manuels nouveaux ou modifiés, retire ceux qui ont disparu du dossier."""
    if not rebuild:
        migrate_numpy(store, manuals_dir=manuals_dir, progress=progress)
    known = {} if rebuild else store.sources()
    pdfs = {p.name: p for p in sorted(manuals_dir.glob("*.pdf"))}
    added, removed, errors = [], [], []
    for name, path in pdfs.items():
        if known.get(name, {}).get("hash") == file_hash(path):
            continue
        try:
            index_pdf(store, path, progress)
            added.append(name)
        except Exception as exc:  # un PDF illisible ne bloque pas les autres
            errors.append(f"{name} : {exc}")
            progress(f"⚠ {name} : {exc}")
    for name in set(store.sources()) - set(pdfs):
        store.delete_where(vectorstore.MANUALS, "source", name)
        removed.append(name)
    return {"added": added, "removed": removed, "errors": errors, "chunks": store.count(vectorstore.MANUALS)}


def build_index(manuals_dir: Path = MANUALS_DIR, index_dir: Path = INDEX_DIR) -> int:
    """Index de secours en fichiers numpy (utilisé seulement si Qdrant n'est pas installé)."""
    pdfs = sorted(manuals_dir.glob("*.pdf"))
    if not pdfs:
        raise FileNotFoundError(f"Aucun PDF dans {manuals_dir}. Ajoutez des manuels techniques.")
    chunks = [c for pdf in pdfs for c in read_pdf(pdf)]
    if not chunks:
        raise ValueError("Aucun texte extrait (PDF scannés ? Il faut alors un OCR).")
    vectors = embed_all([c["text"] for c in chunks])
    index_dir.mkdir(parents=True, exist_ok=True)
    np.save(index_dir / "vectors.npy", np.asarray(vectors, dtype=np.float32))
    (index_dir / "chunks.json").write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
    return len(chunks)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rebuild", action="store_true", help="ré-indexer tous les manuels")
    args = ap.parse_args()
    if not vectorstore.AVAILABLE:
        n = build_index()
        print(f"Qdrant absent : index de secours créé ({n} extraits dans {INDEX_DIR})")
        return
    try:
        store = vectorstore.Store()
    except vectorstore.StoreLocked as exc:
        raise SystemExit(str(exc))
    r = sync(store, rebuild=args.rebuild)
    store.close()
    print(f"Base vectorielle : {r['chunks']} extraits · ajoutés : {len(r['added'])} · retirés : {len(r['removed'])}"
          + (f" · erreurs : {len(r['errors'])}" if r["errors"] else ""))


if __name__ == "__main__":
    main()
