"""Bibliothèque de documentation technique (manuels constructeurs) gérée par la passerelle.

- Au démarrage : reprend l'index existant et indexe les PDF déposés dans data/manuals/.
- Depuis le tableau de bord (administrateur) : ajouter un PDF, retirer un manuel.
L'indexation tourne en arrière-plan ; l'assistant continue de répondre pendant ce temps.
"""
import re
import shutil
import threading
import time
from pathlib import Path

from maintenai.assistant import vectorstore
from maintenai.assistant.manuals import title
from maintenai.config import MANUALS_DIR

MAX_PDF_BYTES = 80 * 1024 * 1024
RETIRED = "_retires"


def safe_name(name: str) -> str:
    """Nom de fichier sûr : lettres, chiffres, - _ . ; extension .pdf."""
    stem = Path(str(name or "")).name.rsplit(".", 1)[0]
    stem = re.sub(r"[^\w.-]+", "_", stem, flags=re.ASCII).strip("._")[:100]
    if not stem:
        raise ValueError("nom de fichier invalide")
    return stem + ".pdf"


class Library:
    def __init__(self, manuals_dir: Path = MANUALS_DIR):
        self.dir = manuals_dir
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.pending = False
        self.state = {"running": False, "current": None, "log": [], "last": None, "errors": []}

    # --- état ------------------------------------------------------------------------------
    def _log(self, text: str) -> None:
        with self.lock:
            self.state["current"] = text
            self.state["log"] = (self.state["log"] + [f"{time.strftime('%H:%M:%S')} {text}"])[-20:]

    def documents(self) -> list[dict]:
        store = vectorstore.get_store()
        indexed = store.sources() if store else {}
        out = []
        for path in sorted(self.dir.glob("*.pdf")):
            info = indexed.get(path.name, {})
            out.append({"source": path.name, "title": title(path.name), "size": path.stat().st_size,
                        "chunks": info.get("chunks", 0), "pages": info.get("pages", 0),
                        "indexed": bool(info.get("chunks"))})
        return out

    def status(self) -> dict:
        with self.lock:
            st = dict(self.state)
        st["vector_db"] = "Qdrant (local)" if vectorstore.get_store() else "fichiers (secours)"
        return st

    # --- indexation ------------------------------------------------------------------------
    def sync(self) -> None:
        """Lance une synchronisation en arrière-plan (une seule à la fois)."""
        with self.lock:
            if self.state["running"]:
                self.pending = True
                return
            self.state.update(running=True, errors=[])
        self.thread = threading.Thread(target=self._run, daemon=True, name="indexation-manuels")
        self.thread.start()

    def _run(self) -> None:
        from maintenai.assistant import ingest
        while True:
            try:
                store = vectorstore.get_store()
                if store is None:
                    self._log("Base vectorielle indisponible : recherche sur l'index de secours.")
                    result = {"added": [], "removed": [], "errors": []}
                else:
                    result = ingest.sync(store, self.dir, progress=self._log)
                with self.lock:
                    self.state["last"] = {"at": time.time(), **result}
                    self.state["errors"] = result["errors"]
            except Exception as exc:  # Ollama arrêté, PDF illisible… : on le signale, sans planter
                self._log(f"Erreur d'indexation : {exc}")
                with self.lock:
                    self.state["errors"] = [str(exc)]
            with self.lock:
                if not self.pending:
                    self.state.update(running=False, current=None)
                    return
                self.pending = False

    # --- actions administrateur -----------------------------------------------------------------
    def add(self, filename: str, data: bytes) -> dict:
        if len(data) > MAX_PDF_BYTES:
            raise ValueError("fichier trop gros (80 Mo au plus)")
        if not data.startswith(b"%PDF"):
            raise ValueError("ce fichier n'est pas un PDF")
        name = safe_name(filename)
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / (name + ".part")
        tmp.write_bytes(data)
        tmp.replace(self.dir / name)
        self.sync()
        return {"source": name}

    def remove(self, name: str) -> dict:
        path = self.dir / safe_name(name)
        if not path.exists():
            raise KeyError("manuel introuvable")
        retired = self.dir / RETIRED
        retired.mkdir(exist_ok=True)
        shutil.move(str(path), str(retired / f"{time.strftime('%Y%m%d-%H%M%S')}_{path.name}"))
        self.sync()
        return {"removed": path.name, "kept_in": f"data/manuals/{RETIRED}/"}
