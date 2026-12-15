"""Diagnostic guidé : l'assistant comprend la description du technicien, lui pose une question
à la fois et le conduit jusqu'à la cause et à la réparation.

Principe (fiable et rapide, sans dépendre d'un grand modèle) :
1. Les symptômes viennent de la description (mots-clés tolérants aux fautes d'orthographe)
   et, si la machine est en alerte, des capteurs en cause détectés par MaintenAI.
2. Chaque cause de la base (kb.py) reçoit une probabilité (règle de Bayes).
3. L'assistant pose la question qui départage le mieux les causes restantes
   (plus grand gain d'information) et met à jour les probabilités après chaque réponse.
4. Quand une cause domine, il donne la procédure de réparation et les consignes de sécurité,
   puis demande si le problème est résolu. Sinon, il écarte cette cause et continue.
5. Les interventions clôturées sont enregistrées ; la prochaine fois sur la même machine,
   une cause déjà rencontrée est un peu favorisée.

Le modèle de langage local (Ollama) est facultatif : il sert seulement à comprendre une
description inhabituelle et à répondre aux questions libres du technicien.

Usage en terminal :
    python -m maintenai.assistant.diagnose
"""
import math
import re
import time
import unicodedata
import uuid
from difflib import SequenceMatcher

from maintenai.assistant import manual_kb, talk
from maintenai.assistant.kb import CAUSES, QUESTIONS, SENSOR_SYMPTOM, SYMPTOMS

_REAL_CASES = None


def real_cases(cause: str) -> dict | None:
    """Ordres de travail réels liés à cette cause (fichier créé par scripts/build_real_cases.py)."""
    global _REAL_CASES
    if _REAL_CASES is None:
        import json
        from pathlib import Path
        path = Path(__file__).with_name("real_cases.json")
        _REAL_CASES = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    d = _REAL_CASES.get("causes", {}).get(cause)
    if not d:
        return None
    return {"count": d["count"], "examples": d["examples"][:2], "total": _REAL_CASES.get("pump_orders"),
            "source": _REAL_CASES.get("source")}

ABSENT = 0.03          # probabilité d'un symptôme décrit qui n'est pas lié à la cause
ELIMINATED = 0.01      # cause vérifiée et non confirmée (« pas réparé »)
HISTORY_BOOST = 1.6    # cause déjà rencontrée et réparée sur cette machine
CONFIDENT = 0.7        # probabilité pour proposer une cause…
MARGIN = 3.0          # …si elle est au moins 3 fois plus probable que la suivante
MAX_ROUND = 6          # questions au plus avant de proposer la meilleure cause
MAX_QUESTIONS = 14     # au-delà : passer la main au responsable
MIN_GAIN = 0.02        # gain d'information minimum pour poser une question (en bits)
SAFETY_PENALTY = 0.04  # préférer les vérifications qui ne demandent pas de consigner


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text).lower().replace("’", "'"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", text).strip()


def _negated(t: str, start: int) -> bool:
    """Le mot trouvé en `start` est-il nié (« pas de bruit de gravier », « sans fuite ») ?"""
    window = t[max(0, start - 28):start]
    window = re.split(r"[,.;!?]| mais | et | car | but | and ", window)[-1]
    return bool(re.search(r"\b(pas|aucun|aucune|sans|ni|jamais|plus de|no|not|without|nil)\b", window))


def find_symptoms(text: str) -> list[str]:
    """Symptômes cités dans un texte libre (accents, fautes de frappe et négations gérés)."""
    t = " " + normalize(text) + " "
    words = re.findall(r"[a-z']+", t)
    found = []
    for sym, d in SYMPTOMS.items():
        hit = literal = False
        for kw in d["words"]:
            for m in re.finditer(re.escape(kw), t):
                literal = True
                if not _negated(t, m.start()):
                    hit = True
                    break
            if not hit and not literal and " " not in kw.strip() and len(kw) >= 6:  # faute : « vibrasion »
                hit = any(len(w) >= 5 and SequenceMatcher(None, w[:len(kw) + 2], kw).ratio() >= 0.84
                          and w[0] == kw[0] for w in words)
            if hit:
                break
        if hit:
            found.append(sym)
    return found


def find_facts(text: str) -> dict[str, str]:
    """Réponses déjà données dans un texte libre : {question: "yes" | "no"}."""
    t = " " + normalize(text) + " "
    out = {}
    for q, d in QUESTIONS.items():
        for kw in d.get("detect", []):
            m = re.search(re.escape(kw), t)
            if m:
                out[q] = "no" if _negated(t, m.start()) else "yes"
                break
    return out


def parse_answer(text: str) -> str | None:
    """« oui » / « non » / « je ne sais pas » dans une réponse libre."""
    t = normalize(text).strip(" .!")
    if not t:
        return None
    if t in {"?", "jsp", "nsp", "idk"} or re.search(
            r"sai[st]? pas|ne sai|aucune idee|peut[- ]etre|pas sur|pas certain|je vois pas|pas pu|"
            r"peux pas|impossible|pas verifi|pas possible|je ne peux|on ne peut|difficile a dire", t):
        return "unknown"
    if re.search(r"^(non|nan|no|nope|pas du tout|pas vraiment|negatif|jamais|aucun|aucune|rien)\b", t) or \
            re.search(r"\b(non|pas du tout|negatif)\b", t):
        return "no"
    if re.search(r"^(oui|ouais|ouai|wi|yes|yep|ok|okay|exact|exactement|affirmatif|effectivement|bien sur|"
                 r"tout a fait|absolument|correct|si|vrai|en effet|d'accord|c'est ca|c'est le cas|voila)\b", t) or \
            re.search(r"\b(oui|ouais|effectivement|exactement)\b", t):
        return "yes"
    return None


def parse_fixed(text: str) -> str | None:
    """Réponse à « le problème est-il résolu ? »."""
    t = normalize(text)
    if re.search(r"pas (encore )?(repar|resolu|regle)|toujours|persiste|encore|revient|pareil|rien change|"
                 r"ne marche pas|marche pas|fonctionne pas", t):
        return "no"
    if re.search(r"repar|resolu|regle|ca marche|marche bien|fonctionne|c'est bon|tout est bon|nickel", t):
        return "yes"
    return parse_answer(text)


def _entropy(p: list[float]) -> float:
    return -sum(x * math.log2(x) for x in p if x > 0)


class Diagnosis:
    """Une conversation de diagnostic avec un technicien."""

    def __init__(self, machine: dict | None = None, alert: dict | None = None,
                 history: list[dict] | None = None, llm=None, user: dict | None = None, manuals=None,
                 factory=None):
        self.id = uuid.uuid4().hex[:12]
        self.machine, self.alert, self.llm, self.manuals = machine or {}, alert, llm, manuals
        self.factory = factory          # historique GMAO de l'usine (history.History), facultatif
        self.similar_cases: list[dict] = []
        self.user = user or {}
        self.started = time.time()
        self.symptoms: dict[str, str] = {}          # symptôme -> origine (technicien / capteurs)
        self.answers: dict[str, str] = {}           # question -> yes / no / unknown
        self.eliminated: list[str] = []
        self.stage = "describe"                     # describe, question, proposal, done, escalate
        self.question: str | None = None
        self.proposed: str | None = None
        self.since_proposal = 0
        self.messages: list[dict] = []
        self.resolved: bool | None = None
        self.prior = {c: 1.0 for c in CAUSES}
        self.history_hits: list[dict] = []
        for past in history or []:
            if past.get("resolved") and past.get("cause") in self.prior:
                self.prior[past["cause"]] *= HISTORY_BOOST
                self.history_hits.append(past)
        self.factory_counts = {}
        if factory is not None:
            try:
                self.factory_counts = factory.cause_counts(self.machine.get("machine"))
            except Exception:
                self.factory_counts = {}
            for c, n in self.factory_counts.items():   # cause fréquente sur cette machine dans la GMAO
                if c in self.prior and n >= 2:
                    self.prior[c] *= 1 + 0.05 * min(n, 10)
        if alert:
            if alert.get("frozen"):
                self.symptoms["mesure"] = "capteurs"
            for s in alert.get("top_sensors") or []:
                sym = SENSOR_SYMPTOM.get(s.get("sensor"))
                if sym and s.get("share", 0) >= 0.15 and not alert.get("frozen"):
                    self.symptoms.setdefault(sym, "capteurs")

    # --- probabilités ---------------------------------------------------------------------
    def posterior(self, answers: dict | None = None) -> dict[str, float]:
        answers = self.answers if answers is None else answers
        logp = {}
        for c, d in CAUSES.items():
            lp = math.log(self.prior[c])
            for s in self.symptoms:
                lp += math.log(d["symptoms"].get(s, ABSENT))
            for q, a in answers.items():
                y = QUESTIONS[q]["yes"].get(c, QUESTIONS[q]["other"])
                if a == "yes":
                    lp += math.log(y)
                elif a == "no":
                    lp += math.log(1 - y)
            if c in self.eliminated:
                lp += math.log(ELIMINATED)
            logp[c] = lp
        top = max(logp.values())
        w = {c: math.exp(v - top) for c, v in logp.items()}
        total = sum(w.values())
        return {c: v / total for c, v in sorted(w.items(), key=lambda kv: -kv[1])}

    def hypotheses(self, n: int = 5) -> list[dict]:
        return [{"cause": c, "label": CAUSES[c]["label"], "p": round(p, 3)}
                for c, p in list(self.posterior().items())[:n]]

    def best_question(self) -> str | None:
        post = self.posterior()
        h0 = _entropy(list(post.values()))
        best, best_score = None, MIN_GAIN
        for q, d in QUESTIONS.items():
            if q in self.answers:
                continue
            p_yes = sum(p * d["yes"].get(c, d["other"]) for c, p in post.items())
            h = 0.0
            for a, pa in (("yes", p_yes), ("no", 1 - p_yes)):
                if pa > 1e-9:
                    h += pa * _entropy(list(self.posterior({**self.answers, q: a}).values()))
            score = h0 - h - (SAFETY_PENALTY if d.get("safety") else 0)
            if score > best_score:
                best, best_score = q, score
        return best

    # --- conversation ---------------------------------------------------------------------
    def _say(self, text: str, kind: str = "info", **extra) -> dict:
        msg = {"role": "assistant", "kind": kind, "text": text, "at": time.time(), **extra}
        self.messages.append(msg)
        return msg

    def start(self, text: str = "") -> list[dict]:
        out = []
        name = self.machine.get("name") or self.machine.get("machine")
        first = (self.user.get("name") or "").split()
        intro = f"Bonjour{' ' + first[0] if first else ''}, je vais vous aider à trouver la cause du problème"
        intro += f" sur **{name}**." if name else "."
        if self.alert:
            sensors = ", ".join(f"{s['label']} {round(100 * s['share'])} %" for s in
                                (self.alert.get("top_sensors") or [])[:3])
            if self.alert.get("frozen"):
                intro += " MaintenAI signale un **capteur figé** : sa valeur ne varie plus."
            elif sensors:
                intro += f" MaintenAI a détecté une alerte ; capteurs en cause : {sensors}."
        for past in self.history_hits[-2:]:
            when = time.strftime("%d/%m/%Y", time.localtime(past.get("closed_at") or 0))
            intro += f" Sur cette machine, la cause « {CAUSES[past['cause']]['label']} » a déjà été réparée le {when}."
        out.append(self._say(intro))
        lead = ""
        if text.strip():
            self.messages.append({"role": "technicien", "text": text, "at": time.time()})
            for s in find_symptoms(text):
                self.symptoms[s] = "technicien"
            lead = self._facts(text)
            if not self.symptoms:
                social = talk.social(normalize(text), "describe", self.user.get("name"))
                if social:   # « bonjour » : le message d'accueil a déjà salué
                    social = re.sub(r"^Bonjour[^!]*! ", "", social)
                    return out + [self._ask_symptoms(social)]
                if self.llm:
                    for s in self.llm.classify(text):
                        self.symptoms[s] = "technicien"
        return out + self._next(lead)

    def _facts(self, text: str, skip: str | None = None) -> str:
        """Retient ce que le technicien a déjà dit (« bruit de gravier ») pour ne pas le redemander."""
        new = {q: a for q, a in find_facts(text).items() if q not in self.answers and q != skip}
        if not new:
            return ""
        self.answers.update(new)
        facts = ", ".join(QUESTIONS[q]["fact"] + ("" if a == "yes" else " : non") for q, a in new.items())
        return f"Je note : {facts}."

    def reply(self, text: str) -> list[dict]:
        text = str(text or "").strip()[:2000]
        if not text:
            return []
        self.messages.append({"role": "technicien", "text": text, "at": time.time()})
        t = normalize(text)
        if self.stage in ("done", "escalate"):
            social = talk.social(t, self.stage)
            return [self._say(social or "Ce diagnostic est terminé. Ouvrez un nouveau diagnostic pour un autre problème.")]
        if self.stage == "describe":
            found = find_symptoms(text)
            facts = self._facts(text)
            if not found:
                social = talk.social(t, "describe", self.user.get("name"))
                if social:
                    return [self._ask_symptoms(social)]
                if self.llm:
                    found = self.llm.classify(text)
            for s in found:
                self.symptoms[s] = "technicien"
            if not found:
                return [self._ask_symptoms("Je n'ai pas bien compris ce qui se passe. Pouvez-vous le dire autrement "
                                           "(bruit, fuite, débit faible, chaleur, déclenchement…) ou choisir ci-dessous ?")]
            return self._next(facts)
        if self.stage == "proposal":
            done = ["Oui, c'est réparé", "Non, pas réparé"]
            if talk.only_social(t):   # « ok merci » n'est pas « c'est réparé »
                return [self._say(talk.social(t, "proposal") or "Parfait. Faites ces opérations, puis dites-moi "
                                  "si le problème est résolu.", "info", choices=done)]
            a = parse_fixed(text) or talk.soft_answer(t)
            if a == "yes":
                return self._finish(True)
            if a == "no":
                self.eliminated.append(self.proposed)
                self.since_proposal = 0
                return self._next(f"D'accord, j'écarte « {CAUSES[self.proposed]['label'].lower()} ». Cherchons encore.")
            social = talk.social(t, "proposal")
            if social:
                return [self._say(social, "info", choices=done)]
            return self._free(text, lambda: [self._say("Le problème est-il résolu après ces opérations ?", "info",
                                                        choices=done)])
        # stage == "question"
        current = self.question
        a = parse_answer(text) or talk.soft_answer(t)
        new = [s for s in find_symptoms(text) if s not in self.symptoms]
        for s in new:
            self.symptoms[s] = "technicien"
        if a:
            before = self.posterior()
            self.answers[current] = a
            self.since_proposal += 1
            facts = self._facts(text, skip=current)
            moved = talk.shift(before, self.posterior()) if a != "unknown" else ""
            return self._next(talk.join(talk.ack(len(self.answers), a), moved, facts))
        facts = self._facts(text, skip=current)
        if new or facts:
            labels = ", ".join(SYMPTOMS[s]["label"].lower() for s in new)
            return self._next(talk.join(f"Noté : {labels}." if new else "", facts))
        social = talk.social(t, "question")
        if social:
            return [self._question_msg(current, social)]
        return self._free(text, lambda: [self._question_msg(current)])

    def _free(self, text: str, then) -> list[dict]:
        """Message que les règles ne comprennent pas : le modèle local répond (avec les pages de manuels),
        sinon l'aide de la question en cours. `then()` reprend ensuite le fil du diagnostic."""
        if self.llm:
            if hasattr(self.llm, "answer_with_refs"):
                answer, refs = self.llm.answer_with_refs(text, self)
            else:
                answer, refs = self.llm.answer(text, self), []
            if answer:
                return [self._say(answer, "llm", refs=refs)] + then()
        if self.stage == "question":
            hint = QUESTIONS[self.question]["help"]
            out = [self._say("Je ne suis pas sûr d'avoir compris. 💡 " + hint +
                             " Répondez ensuite par oui, non ou je ne sais pas.")]
        else:
            out = [self._say("Dites-moi si le problème est résolu : oui ou non.")]
        return out + then()

    def _ask_symptoms(self, text: str) -> dict:
        self.stage = "describe"
        return self._say(text, "describe", choices=[d["label"] for d in SYMPTOMS.values()])

    def _question_msg(self, q: str, lead: str = "") -> dict:
        d = QUESTIONS[q]
        step = len(self.answers) + 1
        intro = talk.next_intro(step)
        text = intro + (d["text"][0].lower() + d["text"][1:] if intro else d["text"])
        if d.get("safety"):
            text = "⚠️ Machine consignée uniquement. " + text
        if lead:
            text = lead + "\n\n" + text
        return self._say(text, "question", choices=["Oui", "Non", "Je ne sais pas"], help=d["help"], step=step,
                         q=d["text"])

    def _next(self, lead: str = "") -> list[dict]:
        if not self.symptoms:
            return [self._ask_symptoms(talk.join(lead, "Décrivez le problème : que constatez-vous sur la machine ? "
                                                 "(bruit, vibration, fuite, débit faible, chaleur, déclenchement…)"))]
        post = self.posterior()
        (c1, p1), (_, p2) = list(post.items())[:2]
        first = self.stage == "describe"
        if first:
            labels = ", ".join(SYMPTOMS[s]["label"].lower() for s in self.symptoms)
            lead = talk.join(f"Compris : {labels}.", lead)
            self.stage = "question"
        q = self.best_question()
        confident = p1 >= CONFIDENT and p1 >= MARGIN * p2
        if first and not confident and q is not None:
            lead = talk.join(lead, "Je vais vous poser quelques questions, une à la fois.")
        if len(self.answers) >= MAX_QUESTIONS or (q is None and p1 < 0.2):
            return self._escalate(lead)
        if (confident or q is None or self.since_proposal >= MAX_ROUND) and c1 not in self.eliminated:
            return [self._propose(c1, p1, lead)]
        if q is None:
            return self._escalate(lead)
        self.stage, self.question = "question", q
        return [self._question_msg(q, lead)]

    def _why(self, cause: str) -> str:
        reasons = [SYMPTOMS[s]["label"].lower() + (" (capteurs)" if src == "capteurs" else "")
                   for s, src in self.symptoms.items() if CAUSES[cause]["symptoms"].get(s, 0) >= 0.4]
        for q, a in self.answers.items():
            y = QUESTIONS[q]["yes"].get(cause, QUESTIONS[q]["other"])
            if a == "yes" and y >= 0.6:
                reasons.append(f"vous avez répondu oui à « {QUESTIONS[q]['text']} »")
        return "; ".join(reasons[:4])

    def _propose(self, cause: str, p: float, lead: str = "") -> dict:
        self.stage, self.proposed, self.question = "proposal", cause, None
        d = CAUSES[cause]
        sure = "très probable" if p >= 0.8 else "probable" if p >= 0.5 else "possible"
        text = f"Cause {sure} : **{d['label']}** ({round(100 * p)} %)."
        why = self._why(cause)
        if why:
            text += f"\nPourquoi : {why}."
        if lead:
            text = lead + "\n\n" + text
        maker = manual_kb.sources(cause, self.symptoms)[:2]
        refs = []
        if self.manuals:
            words = " ".join(SYMPTOMS[s]["label"] for s in self.symptoms)
            pages = {(m["source"], m["page"]) for m in maker}
            refs = [r for r in self.manuals.search(f"{d['en']}. Fault finding: cause and remedy. {words}", k=3)
                    if (r["source"], r["page"]) not in pages][:1]
        self.similar_cases = []
        if self.factory is not None:
            said = " ".join(m["text"] for m in self.messages if m.get("role") == "technicien")
            try:
                self.similar_cases = self.factory.similar(f"{said} {d['label']} {d['en']}".strip(),
                                                          machine=self.machine.get("machine"), k=3, cause=cause)
            except Exception:
                self.similar_cases = []
        n_hist = self.factory_counts.get(cause, 0)
        return self._say(text, "proposal", cause=cause, p=round(p, 3), steps=d["steps"], safety=d["safety"],
                         maker=maker, refs=refs, cases=real_cases(cause), similar=self.similar_cases,
                         factory_count=n_hist,
                         minutes=d["minutes"], choices=["Oui, c'est réparé", "Non, pas réparé"],
                         ask="Faites ces opérations, puis dites-moi si le problème est résolu.")

    def _finish(self, resolved: bool) -> list[dict]:
        self.stage, self.resolved = "done", resolved
        text = (f"Parfait, intervention enregistrée : **{CAUSES[self.proposed]['label']}**. "
                "Si une pièce a été changée, pensez à cliquer sur « Réapprendre » pour la machine.")
        return [self._say(text, "done")]

    def _escalate(self, lead: str = "") -> list[dict]:
        self.stage, self.resolved = "escalate", False
        top = ", ".join(f"{h['label']} ({round(100 * h['p'])} %)" for h in self.hypotheses(3))
        return [self._say(talk.join(lead, "Je n'arrive pas à conclure avec certitude.") + " Faites appel au responsable maintenance "
                          f"ou au constructeur, avec ce résumé. Pistes restantes : {top}.", "escalate")]

    def close(self) -> None:
        if self.stage not in ("done", "escalate"):
            self.stage, self.resolved = "escalate", False
            self._say("Diagnostic interrompu par le technicien.", "escalate")

    # --- export ---------------------------------------------------------------------------
    def state(self) -> dict:
        last = next((m for m in reversed(self.messages) if m["role"] == "assistant"), {})
        return {
            "id": self.id, "machine": self.machine.get("machine"), "machine_name": self.machine.get("name") or
            self.machine.get("machine"), "alert": (self.alert or {}).get("id"), "stage": self.stage,
            "symptoms": [{"id": s, "label": SYMPTOMS[s]["label"], "from": src} for s, src in self.symptoms.items()],
            "hypotheses": self.hypotheses(), "messages": self.messages,
            "choices": last.get("choices") if self.stage not in ("done", "escalate") else [],
            "questions": len(self.answers), "resolved": self.resolved,
        }

    def record(self) -> dict:
        """Résumé à enregistrer comme intervention."""
        cause = self.proposed if self.stage == "done" else None
        return {
            "machine": self.machine.get("machine"), "alert": (self.alert or {}).get("id"),
            "user": self.user.get("username"), "user_name": self.user.get("name"),
            "started_at": self.started, "closed_at": time.time(), "resolved": bool(self.resolved),
            "cause": cause, "cause_label": CAUSES[cause]["label"] if cause else None,
            "symptoms": [SYMPTOMS[s]["label"] for s in self.symptoms],
            "checks": [{"question": QUESTIONS[q]["text"], "answer": a} for q, a in self.answers.items()],
            "eliminated": [CAUSES[c]["label"] for c in self.eliminated],
            "hypotheses": self.hypotheses(3),
            "transcript": [{"role": m["role"], "text": m["text"]} for m in self.messages],
        }


def main() -> None:
    from maintenai.assistant.llm import LocalLLM
    llm = LocalLLM()
    if not llm.available():
        llm = None
        print("(modèle local indisponible : diagnostic sans questions libres)")
    d = Diagnosis(llm=llm)
    show = lambda msgs: [print("\nAssistant :", m["text"].replace("**", ""),
                               *(["\n  - " + "\n  - ".join(m["steps"]), "\n  Sécurité :", m["safety"]]
                                 if m.get("steps") else []),
                               *([f"\n  [{' / '.join(m['choices'])}]"] if m.get("choices") else []))
                         for m in msgs]
    show(d.start(input("Décrivez le problème : ")))
    while d.stage not in ("done", "escalate"):
        try:
            show(d.reply(input("\nVous : ")))
        except (EOFError, KeyboardInterrupt):
            break


if __name__ == "__main__":
    main()
