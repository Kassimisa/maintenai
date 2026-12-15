"""Modèle de langage local (Ollama) pour le diagnostic guidé.

Rôle limité, volontairement : le diagnostic lui-même suit la base de connaissances (kb.py).
Le modèle sert à
- comprendre une description que les mots-clés n'ont pas reconnue (classify) ;
- répondre aux questions libres du technicien pendant le diagnostic (answer), en s'appuyant
  sur les manuels indexés s'il y en a.
Tout tourne sur l'ordinateur de la passerelle : aucune donnée ne sort de l'usine.
"""
import json
import time

import requests

from maintenai.assistant.kb import CAUSES, QUESTIONS, SYMPTOMS
from maintenai.config import CHAT_MODEL, OLLAMA_URL

SYSTEM = """Tu es l'assistant de maintenance de MaintenAI, dans une conversation de chat avec un technicien
sur le terrain (pompe centrifuge entraînée par un moteur électrique). Parle comme un collègue expérimenté :
en français simple, chaleureux et direct, en vouvoyant le technicien, 2 à 4 phrases courtes, sans titres ni listes. Si le technicien pose une
question, réponds concrètement (quoi regarder, avec quel outil). S'il donne une information (« j'ai déjà changé le
filtre »), dis ce qu'elle change pour le diagnostic. La consignation est obligatoire pour toucher, démonter ou tourner
une pièce à la main ; une écoute, une mesure de température ou de vibration se fait machine en marche, à distance des
pièces tournantes. N'invente jamais de valeur constructeur (couple de serrage, jeu, quantité de graisse) : renvoie à
la notice. Si tu ne sais pas, dis-le. Ne pose pas de nouvelle question : l'assistant enchaîne lui-même."""


class LocalLLM:
    def __init__(self, url: str = OLLAMA_URL, model: str = CHAT_MODEL, timeout: float = 180):
        self.url, self.model, self.timeout = url.rstrip("/"), model, timeout
        self._checked, self._ok = 0.0, False
        self.manuals = None

    def available(self) -> bool:
        if time.monotonic() - self._checked > 60:
            self._checked = time.monotonic()
            try:
                tags = requests.get(f"{self.url}/api/tags", timeout=2).json()
                self._ok = any(m.get("name", "").split(":latest")[0] == self.model.split(":latest")[0]
                               for m in tags.get("models", []))
            except (requests.RequestException, ValueError):
                self._ok = False
        return self._ok

    def _chat(self, messages: list[dict], max_tokens: int = 300, fmt=None) -> str | None:
        if not self.available():
            return None
        payload = {"model": self.model, "messages": messages, "stream": False, "think": False,
                   "keep_alive": "30m", "options": {"temperature": 0.2, "num_predict": max_tokens}}
        if fmt:
            payload["format"] = fmt
        try:
            r = requests.post(f"{self.url}/api/chat", json=payload, timeout=self.timeout)
            r.raise_for_status()
            return r.json()["message"]["content"].strip()
        except (requests.RequestException, KeyError, ValueError):
            return None

    def classify(self, text: str) -> list[str]:
        """Symptômes décrits dans un texte libre (liste vide si le modèle ne répond pas)."""
        options = "\n".join(f"- {k} : {v['label']}" for k, v in SYMPTOMS.items())
        schema = {"type": "object", "properties": {"symptoms": {"type": "array", "items": {
            "type": "string", "enum": list(SYMPTOMS)}}}, "required": ["symptoms"]}
        out = self._chat([{"role": "system", "content": "Classe la description d'un technicien de maintenance "
                                                         f"parmi ces symptômes :\n{options}\nRéponds en JSON."},
                          {"role": "user", "content": text}], max_tokens=60, fmt=schema)
        try:
            return [s for s in json.loads(out or "{}").get("symptoms", []) if s in SYMPTOMS]
        except (ValueError, AttributeError):
            return []

    def warm(self) -> None:
        """Charge le modèle en mémoire à l'avance : la première question ne paie pas 20 s de chargement."""
        if self.available():
            try:
                requests.post(f"{self.url}/api/generate", json={"model": self.model, "keep_alive": "30m"},
                              timeout=self.timeout)
            except requests.RequestException:
                pass

    def _manuals(self, query: str) -> list[dict]:
        """Extraits de manuels (si l'index existe et que le modèle d'embeddings est installé)."""
        return self.manuals.search(query, k=3) if self.manuals is not None else []

    def answer(self, text: str, diag) -> str | None:
        return self.answer_with_refs(text, diag)[0]

    def answer_with_refs(self, text: str, diag) -> tuple[str | None, list[dict]]:
        """Réponse à une question libre + pages de manuels fournies au modèle (affichées en lien)."""
        context = [f"Machine : {diag.machine.get('name') or diag.machine.get('machine') or 'pompe centrifuge'}"]
        if diag.symptoms:
            context.append("Symptômes : " + ", ".join(SYMPTOMS[s]["label"] for s in diag.symptoms))
        context.append("Causes les plus probables : " + ", ".join(
            f"{h['label']} ({round(100 * h['p'])} %)" for h in diag.hypotheses(3)))
        if diag.question:
            context.append("Question en cours posée au technicien : " + QUESTIONS[diag.question]["text"])
        if diag.proposed:
            context.append("Procédure proposée : " + " ".join(CAUSES[diag.proposed]["steps"]))
        top = diag.hypotheses(1)[0]["cause"] if diag.symptoms else None
        if getattr(diag, "similar_cases", None):
            context.append("Cas passés dans l'historique de maintenance de l'usine :\n" + "\n".join(
                f"- {c.get('date') or '?'} · {c.get('machine') or '?'} : {c.get('problem')} → {c.get('action') or c.get('cause')}"
                for c in diag.similar_cases))
        hits = self._manuals(text + (". " + CAUSES[top]["en"] if top else ""))
        if hits:
            context.append("Extraits des manuels du constructeur (en anglais ; appuie-toi dessus, réponds en "
                           "français) :\n" + "\n\n".join(f"[{h['title']}, p. {h['page']}]\n{h['text']}" for h in hits))
        reply = self._chat([{"role": "system", "content": SYSTEM},
                            {"role": "user", "content": "\n".join(context) + f"\n\nMessage du technicien : {text}"}], max_tokens=200)
        return reply, (hits if reply else [])
