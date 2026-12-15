"""Recherche dans les manuels constructeurs indexés (base vectorielle Qdrant, ou fichiers data/index en secours).

Rapide (une recherche par vecteurs, sans le modèle de chat) : sert à afficher « 📖 manuel, page N »
à côté de chaque diagnostic, et à donner des extraits au modèle local pour les questions libres.
Les manuels sont souvent en anglais : la requête est complétée par les termes anglais de la base
de connaissances (champ `en` des causes).
"""
import json
import threading

import numpy as np

from maintenai.config import INDEX_DIR, MANUALS_DIR

MIN_SCORE = 0.45   # en dessous, l'extrait n'a pas vraiment de rapport avec la question


class ManualSearch:
    def __init__(self, index_dir=INDEX_DIR, store="auto"):
        self.index_dir = index_dir
        self._store = store   # "auto" : base Qdrant partagée du processus ; None : fichiers seulement
        self._vectors = self._chunks = None
        self._stamp = None
        self.lock = threading.Lock()

    def _load(self) -> bool:
        vec = self.index_dir / "vectors.npy"
        if not vec.exists():
            return False
        stamp = vec.stat().st_mtime
        with self.lock:
            if self._stamp != stamp:
                v = np.load(vec)
                self._vectors = v / np.linalg.norm(v, axis=1, keepdims=True)
                self._chunks = json.loads((self.index_dir / "chunks.json").read_text(encoding="utf-8"))
                self._stamp = stamp
        return True

    def store(self):
        if self._store == "auto":
            from maintenai.assistant import vectorstore
            return vectorstore.get_store()
        return self._store

    def _qdrant(self) -> bool:
        from maintenai.assistant import vectorstore
        st = self.store()
        return st is not None and st.count(vectorstore.MANUALS) > 0

    def documents(self) -> list[str]:
        if self._qdrant():
            return sorted(self.store().sources())
        if not self._load():
            return []
        return sorted({c["source"] for c in self._chunks})

    def search(self, query: str, k: int = 3) -> list[dict]:
        """Extraits les plus proches ; liste vide si pas d'index ou modèle d'embeddings absent."""
        if not query.strip():
            return []
        use_qdrant = self._qdrant()
        if not use_qdrant and not self._load():
            return []
        try:
            from maintenai.assistant.ollama_client import embed
            q = np.asarray(embed([query])[0], dtype=np.float32)
        except Exception:  # Ollama arrêté ou modèle d'embeddings non installé
            return []
        if use_qdrant:
            from maintenai.assistant import vectorstore
            ranked = [(h["score"], h) for h in self.store().search(vectorstore.MANUALS, q, k=k * 4)]
        else:
            sims = self._vectors @ (q / np.linalg.norm(q))
            ranked = [(float(sims[i]), self._chunks[i]) for i in np.argsort(sims)[::-1][:k * 4]]
        out, seen = [], set()
        for score, c in ranked:
            if score < MIN_SCORE or len(out) >= k:
                break
            if (c["source"], c["page"]) in seen:
                continue
            seen.add((c["source"], c["page"]))
            out.append({"source": c["source"], "title": title(c["source"]), "page": c["page"],
                        "text": c["text"][:420], "score": round(score, 3)})
        return out


def title(filename: str) -> str:
    return filename.rsplit(".", 1)[0].replace("_", " ")


def manual_path(name: str):
    """Chemin d'un manuel servi par la passerelle (nom simple uniquement)."""
    path = (MANUALS_DIR / name).resolve()
    if path.parent != MANUALS_DIR.resolve() or path.suffix.lower() != ".pdf" or not path.exists():
        return None
    return path
