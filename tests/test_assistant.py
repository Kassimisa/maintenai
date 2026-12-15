"""Assistant de diagnostic guidé : base de connaissances, compréhension, conversation."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from maintenai.assistant.diagnose import Diagnosis, find_facts, find_symptoms, parse_answer, parse_fixed
from maintenai.assistant.kb import CAUSES, check


def test_knowledge_base_is_consistent():
    assert check() == []


def test_field_descriptions_are_understood():
    from assistant_eval import PHRASES
    for phrase, expected in PHRASES:
        assert set(find_symptoms(phrase)) == expected, phrase


def test_negations_and_facts():
    assert find_symptoms("pas de fuite mais elle vibre") == ["vibration"]
    assert find_facts("pas de bruit de gravier") == {"q_gravier": "no"}
    assert find_facts("la pompe vibre et fait un bruit de gravier") == {"q_gravier": "yes"}


@pytest.mark.parametrize("text,expected", [
    ("oui", "yes"), ("Ouais c'est ça", "yes"), ("effectivement", "yes"), ("non", "no"),
    ("non pas du tout", "no"), ("je sais pas", "unknown"), ("jsp", "unknown"),
    ("je ne peux pas vérifier", "unknown"), ("la vanne est où ?", None),
])
def test_answers_are_parsed(text, expected):
    assert parse_answer(text) == expected


def test_repair_answers_are_parsed():
    assert parse_fixed("c'est réparé") == "yes"
    assert parse_fixed("ça marche maintenant") == "yes"
    assert parse_fixed("non toujours pareil") == "no"
    assert parse_fixed("ça ne marche pas") == "no"


def test_alert_sensors_start_the_diagnosis_and_reach_the_valve():
    alert = {"id": 7, "top_sensors": [{"sensor": "Volume Flow RateRMS", "label": "Débit (L/min)", "share": 0.88}]}
    d = Diagnosis(machine={"machine": "pompe-P103"}, alert=alert)
    msgs = d.start("")
    assert d.symptoms == {"debit": "capteurs"}
    assert msgs[-1]["kind"] == "question" and d.question == "q_vanne"
    d.reply("oui la vanne de refoulement est à moitié fermée")
    assert d.stage == "proposal" and d.proposed == "vanne"
    assert d.messages[-1]["steps"] and d.messages[-1]["safety"]
    d.reply("oui c'est réparé")
    rec = d.record()
    assert d.stage == "done" and rec["resolved"] and rec["cause"] == "vanne" and rec["alert"] == 7


def test_wrong_cause_is_eliminated_and_search_continues():
    d = Diagnosis()
    d.start("la pompe vibre")
    for _ in range(20):
        if d.stage == "proposal":
            break
        d.reply("non")
    first = d.proposed
    d.reply("non, pas réparé")
    assert first in d.eliminated
    assert d.stage in ("question", "proposal", "escalate") and d.proposed != first or d.stage != "proposal"


def test_frozen_sensor_alert_points_to_the_sensor():
    d = Diagnosis(alert={"id": 1, "frozen": ["Pressure"], "top_sensors": []})
    d.start("")
    assert d.symptoms == {"mesure": "capteurs"}
    assert d.hypotheses(1)[0]["cause"] == "capteur"


def test_unknown_description_asks_for_symptoms():
    d = Diagnosis()
    msgs = d.start("problème sur la machine")
    assert d.stage == "describe" and msgs[-1]["choices"]
    d.reply("Fuite")
    assert "fuite" in d.symptoms and d.stage in ("question", "proposal")


class FakeLLM:
    def classify(self, text):
        return ["bruit"]

    def answer(self, text, diag):
        return "La cavitation, ce sont des bulles de vapeur qui implosent dans la pompe."


def test_free_question_is_answered_before_the_question_is_asked_again():
    d = Diagnosis(llm=FakeLLM())
    d.start("la pompe vibre")
    q = d.question
    assert d.stage == "question"
    d.reply("c'est quoi la cavitation ?")
    kinds = [m.get("kind") for m in d.messages[-2:]]
    assert kinds == ["llm", "question"] and d.question == q


def test_history_favours_a_cause_already_repaired_on_this_machine():
    plain = Diagnosis()
    plain.start("la pompe vibre")
    past = [{"resolved": True, "cause": "fixations", "closed_at": 0}]
    known = Diagnosis(history=past)
    known.start("la pompe vibre")
    assert known.posterior()["fixations"] > plain.posterior()["fixations"]


def test_simulated_technicians_reach_the_right_cause():
    from assistant_eval import evaluate
    res = evaluate(trials=12, seed=1)
    assert res["first_ok"] >= 0.7
    assert res["fixed"] >= 0.88
    assert res["questions"] <= 6
    assert len(res["per_cause"]) == len(CAUSES)


def test_gateway_records_interventions(tmp_path):
    from maintenai.gateway import Gateway
    from maintenai.storage import Storage
    gw = Gateway(storage=Storage(tmp_path / "db.sqlite"), llm=False)
    user = {"id": 1, "username": "tech", "name": "Tech", "role": "technicien"}
    other = {"id": 2, "username": "autre", "name": "Autre", "role": "technicien"}
    st = gw.assistant.start(user, None, None, "ça fuit au niveau de l'arbre")
    with pytest.raises(PermissionError):
        gw.assistant.reply(other, st["id"], "oui")
    for _ in range(10):
        if st["stage"] == "proposal":
            break
        st = gw.assistant.reply(user, st["id"], "oui")
    st = gw.assistant.reply(user, st["id"], "c'est réparé")
    assert st["stage"] == "done" and st["intervention"]
    saved = gw.storage.interventions()
    assert len(saved) == 1 and saved[0]["resolved"] and saved[0]["cause"] == "garniture"
    assert saved[0]["user"] == "tech" and saved[0]["transcript"]


def test_english_work_order_language_is_understood():
    assert find_symptoms("pump leaking at mech seal") == ["fuite"]
    assert find_symptoms("motor tripping on overload") == ["courant"]
    assert find_symptoms("wont start") == ["demarrage"]
    assert find_symptoms("no leak, excessive vibration") == ["vibration"]
    assert find_symptoms("le debit a baisser, presque plus d'eau qui sort") == ["debit"]


# --- Connaissance réelle : tableaux constructeurs et ordres de travail réels ---

def test_knowledge_matches_manufacturer_fault_tables():
    from maintenai.assistant import manual_kb
    a = manual_kb.alignment()
    assert a["missing"] == [], f"liens constructeur absents de kb.py : {a['missing']}"
    assert len(a["aligned"]) >= 60
    assert a["unconfirmed_causes"] == ["capteur"]   # seule cause sans ligne constructeur (normal)


def test_manufacturer_entries_point_to_known_causes_and_pages():
    from maintenai.assistant import manual_kb
    from maintenai.assistant.kb import CAUSES
    for fault, _, _, _, cause in manual_kb.ENTRIES:
        assert fault in manual_kb.FAULTS
        assert cause is None or cause in CAUSES


def test_proposal_cites_manufacturer_and_real_cases():
    from maintenai.assistant.diagnose import Diagnosis
    d = Diagnosis()
    d.start("ça fuit au niveau de l'arbre de la pompe")
    prop = [m for m in d.messages if m.get("kind") == "proposal"][-1]
    assert prop["cause"] == "garniture"
    assert prop["maker"] and all("leak" in m["fault"].lower() for m in prop["maker"])
    assert prop["cases"] is None or prop["cases"]["count"] > 0


# --- Conversation naturelle ---

def test_greeting_and_who_are_you_get_natural_replies():
    d = Diagnosis(user={"name": "Sara Kassimi"})
    d.start("bonjour")
    assert d.stage == "describe" and "Qu'est-ce qui ne va pas" in d.messages[-1]["text"]
    d.reply("qui es-tu ?")
    assert "assistant de diagnostic" in d.messages[-1]["text"]
    d.reply("la pompe vibre")
    assert d.stage in ("question", "proposal")


def test_ok_thanks_is_not_taken_as_repaired():
    d = Diagnosis()
    d.start("ça fuit au niveau de l'arbre de la pompe")
    assert d.stage == "proposal"
    for t in ("ok merci", "d'accord je vais vérifier", "merci"):
        d.reply(t)
        assert d.stage == "proposal" and d.resolved is None


def test_soft_answers_and_reasoning_are_explained():
    d = Diagnosis()
    d.start("la pompe vibre et fait du bruit")
    assert d.stage == "question"
    d.reply("plutôt non")
    assert list(d.answers.values())[-1] == "no"
    d2 = Diagnosis()
    d2.start("la pompe vibre et fait du bruit")
    q = d2.question
    d2.reply("oui un peu")
    assert d2.answers[q] == "yes"
    assert d2.messages[-1]["text"].split()[0] in {"D'accord.", "Merci,", "Très", "Je", "Entendu.", "Bien"}


def test_one_message_per_turn():
    d = Diagnosis()
    d.start("la pompe vibre")
    n = len(d.messages)
    d.reply("non")
    assert len(d.messages) == n + 2   # message du technicien + une seule réponse
