"""Base vectorielle (Qdrant local), indexation incrémentale et bibliothèque de manuels.

Dossiers temporaires et vecteurs factices : pas besoin d'Ollama, les vraies données ne sont pas touchées.
"""
import hashlib

import numpy as np
import pytest

from maintenai.assistant import ingest, vectorstore
from maintenai.assistant.library import Library, safe_name

pytestmark = pytest.mark.skipif(not vectorstore.AVAILABLE, reason="qdrant-client non installé")


def fake_embed(texts):
    out = []
    for t in texts:
        seed = int(hashlib.md5(t.encode()).hexdigest()[:8], 16)
        v = np.random.default_rng(seed).normal(size=vectorstore.DIM)
        out.append((v / np.linalg.norm(v)).tolist())
    return out


@pytest.fixture
def store(tmp_path):
    s = vectorstore.Store(tmp_path / "qdrant")
    yield s
    s.close()


@pytest.fixture
def manuals(tmp_path, monkeypatch):
    d = tmp_path / "manuals"
    d.mkdir()
    monkeypatch.setattr(ingest, "embed", fake_embed)
    monkeypatch.setattr(ingest, "read_pdf", lambda p: [
        {"source": p.name, "page": i + 1, "text": f"{p.read_bytes().decode()} extrait {i}"} for i in range(3)])
    return d


def test_add_search_delete(store):
    vecs = fake_embed(["roulement", "garniture"])
    store.add("manuels", vecs, [{"source": "a.pdf", "page": 1, "text": "roulement"},
                                {"source": "b.pdf", "page": 2, "text": "garniture"}], ["1" * 32, "2" * 32])
    hit = store.search("manuels", vecs[1], k=1)[0]
    assert hit["source"] == "b.pdf" and hit["score"] > 0.99
    assert store.search("manuels", vecs[1], k=5, where={"source": "a.pdf"})[0]["source"] == "a.pdf"
    store.delete_where("manuels", "source", "a.pdf")
    assert store.count("manuels") == 1 and list(store.sources()) == ["b.pdf"]


def test_sync_is_incremental(store, manuals):
    (manuals / "pompe.pdf").write_bytes(b"%PDF pompe v1")
    (manuals / "moteur.pdf").write_bytes(b"%PDF moteur")
    r = ingest.sync(store, manuals, progress=lambda m: None)
    assert sorted(r["added"]) == ["moteur.pdf", "pompe.pdf"] and r["chunks"] == 6
    r = ingest.sync(store, manuals, progress=lambda m: None)        # rien de nouveau
    assert r["added"] == [] and r["chunks"] == 6
    (manuals / "pompe.pdf").write_bytes(b"%PDF pompe v2")           # manuel mis à jour
    r = ingest.sync(store, manuals, progress=lambda m: None)
    assert r["added"] == ["pompe.pdf"] and r["chunks"] == 6
    assert all("v2" in p["text"] for p in store.payloads("manuels") if p["source"] == "pompe.pdf")
    (manuals / "moteur.pdf").unlink()                               # manuel retiré
    r = ingest.sync(store, manuals, progress=lambda m: None)
    assert r["removed"] == ["moteur.pdf"] and r["chunks"] == 3


def test_old_numpy_index_is_migrated_without_new_embeddings(store, manuals, tmp_path, monkeypatch):
    import json
    (manuals / "pompe.pdf").write_bytes(b"%PDF pompe")
    index = tmp_path / "index"
    index.mkdir()
    np.save(index / "vectors.npy", np.asarray(fake_embed(["x", "y"]), dtype=np.float32))
    (index / "chunks.json").write_text(json.dumps([{"source": "pompe.pdf", "page": 1, "text": "x"},
                                                   {"source": "pompe.pdf", "page": 2, "text": "y"}]), encoding="utf-8")
    monkeypatch.setattr(ingest, "embed", lambda texts: pytest.fail("ne doit pas recalculer"))
    assert ingest.migrate_numpy(store, index, manuals, progress=lambda m: None) == 2
    assert ingest.sync(store, manuals, progress=lambda m: None)["added"] == []


def test_library_rejects_bad_files_and_names(tmp_path):
    lib = Library(tmp_path)
    with pytest.raises(ValueError):
        lib.add("manuel.pdf", b"pas un pdf")
    assert safe_name("../../windows/évil manuel.PDF") == "vil_manuel.pdf"
    with pytest.raises(KeyError):
        lib.remove("absent.pdf")


def test_library_remove_keeps_a_copy(tmp_path, monkeypatch):
    lib = Library(tmp_path)
    monkeypatch.setattr(lib, "sync", lambda: None)
    lib.add("Grundfos CR.pdf", b"%PDF-1.4 test")
    assert (tmp_path / "Grundfos_CR.pdf").exists()
    lib.remove("Grundfos_CR.pdf")
    assert not (tmp_path / "Grundfos_CR.pdf").exists()
    assert len(list((tmp_path / "_retires").glob("*Grundfos_CR.pdf"))) == 1


# --- Historique GMAO ---

from maintenai.assistant import history as hist  # noqa: E402


def test_columns_recognised_in_french_and_english():
    rows, cols = hist.read_rows("export.csv", "Date;Équipement;Description;Cause;Travaux réalisés\n"
                                "2026-01-05;P-101;Fuite à l'arbre;Garniture usée;Remplacement garniture\n".encode("cp1252"))
    assert cols == {"date": "Date", "machine": "Équipement", "problem": "Description", "cause": "Cause",
                    "action": "Travaux réalisés"}
    assert rows[0]["machine"] == "P-101"
    rows, cols = hist.read_rows("sap.csv", b"ActStartDate,AssetID,ShortText\n2016-02-01,EX-12,replace pump bearing\n")
    assert set(cols) == {"date", "machine", "problem"}


def test_template_is_readable_and_classified():
    data = (__import__("pathlib").Path(__file__).parents[1] / "docs" / "modele_export_GMAO.csv").read_bytes()
    rows, cols = hist.read_rows("modele_export_GMAO.csv", data)
    assert len(rows) == 3 and set(cols) >= {"date", "machine", "problem", "cause", "action", "duration"}
    assert [hist.classify(r["cause"], r["problem"], r["action"]) for r in rows] == ["roulements", "garniture", "alimentation"]


def test_import_similar_cases_and_prior_boost(store):
    h = hist.History(embed=fake_embed)
    csv_data = ("date;machine;probleme;cause;action\n"
                "2026-01-05;P-101;Vibrations palier;Roulement usé;Remplacement roulement\n"
                "2026-02-10;P-101;Vibrations palier;Roulement usé;Remplacement roulement\n"
                "2026-03-01;P-102;Fuite arbre;Garniture;Remplacement garniture\n").encode("utf-8")
    r = h.import_file("gmao.csv", csv_data, store=store)
    assert r["rows"] == 3 and r["mapped"] == 3
    assert h.cause_counts("P-101", store=store) == {"roulements": 2}
    q = hist.text_of({"problem": "Vibrations palier", "cause": "Roulement usé", "action": "Remplacement roulement"})
    found = h.similar(q, machine="P-101", store=store)
    assert found and found[0]["machine"] == "P-101" and found[0]["kb_cause"] == "roulements"
    assert h.files(store=store)[0]["rows"] == 3
    h.import_file("gmao.csv", csv_data, store=store)          # ré-import : pas de doublons
    assert store.count("historique") == 3


def test_diagnosis_uses_factory_history():
    from maintenai.assistant.diagnose import Diagnosis

    class Factory:
        def cause_counts(self, machine):
            return {"fixations": 6} if machine == "P-101" else {}

        def similar(self, text, machine=None, k=3, cause=None):
            return [{"date": "2026-01-05", "machine": "P-101", "problem": "vibrations", "action": "resserrer le socle"}]

    plain, known = Diagnosis(machine={"machine": "P-101"}), Diagnosis(machine={"machine": "P-101"}, factory=Factory())
    plain.start("la pompe vibre"); known.start("la pompe vibre")
    assert known.posterior()["fixations"] > plain.posterior()["fixations"]
    d = Diagnosis(machine={"machine": "P-101"}, factory=Factory())
    d.start("ça fuit au niveau de l'arbre de la pompe")
    prop = [m for m in d.messages if m.get("kind") == "proposal"][-1]
    assert prop["similar"][0]["action"] == "resserrer le socle"
