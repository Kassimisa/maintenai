"""Base vectorielle locale de MaintenAI : Qdrant en mode embarqué.

- Aucun serveur à installer, rien ne sort de l'ordinateur : la base est un dossier (data/qdrant).
- Collections :
    « manuels »     extraits des manuels constructeurs (source, page, texte, empreinte du fichier) ;
    « historique »  ordres de travail importés depuis la GMAO d'une usine (voir history.py).
- Ajout et suppression document par document (pas besoin de tout ré-indexer).
- Un seul processus peut ouvrir la base : la passerelle la garde ouverte et indexe elle-même
  les manuels ajoutés (tableau de bord, Réglages > Documentation technique).
"""
import atexit
import os
import threading
from pathlib import Path
import uuid

from maintenai.config import DATA_DIR

QDRANT_DIR = Path(os.getenv("MAINTENAI_QDRANT_DIR") or DATA_DIR / "qdrant")   # variable : base séparée (tests, démo)
DIM = 768                      # nomic-embed-text
MANUALS = "manuels"
HISTORY = "historique"

try:
    from qdrant_client import QdrantClient, models
    AVAILABLE = True
except ImportError:            # paquet absent : la recherche retombe sur les fichiers data/index
    AVAILABLE = False


class StoreLocked(RuntimeError):
    """La base est déjà ouverte par un autre programme (en général la passerelle)."""


def point_id(*parts) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "/".join(str(p) for p in parts)))


class Store:
    def __init__(self, path=QDRANT_DIR):
        if not AVAILABLE:
            raise RuntimeError("qdrant-client n'est pas installé : pip install qdrant-client")
        self.path = path
        self.lock = threading.RLock()
        path.mkdir(parents=True, exist_ok=True)
        try:
            self.client = QdrantClient(path=str(path))
        except (RuntimeError, BlockingIOError, OSError) as exc:
            raise StoreLocked("La base vectorielle est déjà utilisée par la passerelle. Ajoutez les manuels "
                              "depuis le tableau de bord (Réglages), ou arrêtez la passerelle.") from exc

    def close(self) -> None:
        with self.lock:
            self.client.close()

    def ensure(self, collection: str) -> None:
        with self.lock:
            if not self.client.collection_exists(collection):
                self.client.create_collection(collection, vectors_config=models.VectorParams(
                    size=DIM, distance=models.Distance.COSINE))

    def count(self, collection: str) -> int:
        with self.lock:
            if not self.client.collection_exists(collection):
                return 0
            return self.client.count(collection).count

    def add(self, collection: str, vectors, payloads: list[dict], ids: list[str]) -> None:
        self.ensure(collection)
        points = [models.PointStruct(id=i, vector=[float(x) for x in v], payload=p)
                  for i, v, p in zip(ids, vectors, payloads)]
        with self.lock:
            for k in range(0, len(points), 256):
                self.client.upsert(collection, points=points[k:k + 256])

    def delete_where(self, collection: str, key: str, value) -> None:
        with self.lock:
            if self.client.collection_exists(collection):
                self.client.delete(collection, points_selector=models.FilterSelector(filter=models.Filter(
                    must=[models.FieldCondition(key=key, match=models.MatchValue(value=value))])))

    def search(self, collection: str, vector, k: int = 5, where: dict | None = None) -> list[dict]:
        with self.lock:
            if not self.client.collection_exists(collection):
                return []
            flt = None
            if where:
                flt = models.Filter(must=[models.FieldCondition(key=key, match=models.MatchValue(value=val))
                                          for key, val in where.items()])
            hits = self.client.query_points(collection, query=[float(x) for x in vector], limit=k,
                                            query_filter=flt, with_payload=True).points
        return [{"score": float(h.score), **(h.payload or {})} for h in hits]

    def payloads(self, collection: str, fields: list[str] | None = None):
        """Toutes les charges utiles (pour lister les documents ou exporter)."""
        with self.lock:
            if not self.client.collection_exists(collection):
                return
            offset = None
            while True:
                points, offset = self.client.scroll(collection, limit=512, offset=offset,
                                                    with_payload=fields or True, with_vectors=False)
                for p in points:
                    yield p.payload or {}
                if offset is None:
                    break

    def sources(self, collection: str = MANUALS) -> dict[str, dict]:
        """{fichier: {"chunks": n, "hash": empreinte, "pages": nb de pages}}."""
        out: dict[str, dict] = {}
        for p in self.payloads(collection, ["source", "hash", "page"]):
            d = out.setdefault(p.get("source"), {"chunks": 0, "hash": p.get("hash"), "pages": 0})
            d["chunks"] += 1
            d["pages"] = max(d["pages"], p.get("page") or 0)
        return out


_STORE = None
_STORE_LOCK = threading.Lock()


def get_store() -> "Store | None":
    """Base partagée du processus (None si Qdrant est absent ou déjà ouvert ailleurs)."""
    global _STORE
    with _STORE_LOCK:
        if _STORE is None and AVAILABLE:
            try:
                _STORE = Store()
                atexit.register(_STORE.close)
            except StoreLocked:
                return None
        return _STORE
