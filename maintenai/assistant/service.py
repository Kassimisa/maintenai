"""Diagnostics guidés côté passerelle : une conversation par technicien, enregistrée à la fin."""
import threading
import time

from maintenai.assistant.diagnose import Diagnosis
from maintenai.assistant.llm import LocalLLM
from maintenai.assistant.manuals import ManualSearch

SESSION_TTL_S = 12 * 3600
MAX_SESSIONS = 200


class AssistantService:
    def __init__(self, gateway, llm: LocalLLM | None = None, use_llm: bool = True):
        self.gw = gateway
        self.llm = llm if llm is not None else (LocalLLM() if use_llm else None)
        self.manuals = ManualSearch()
        if self.llm is not None:
            self.llm.manuals = self.manuals
            threading.Thread(target=self.llm.warm, daemon=True, name="chargement-ia").start()
        self.sessions: dict[str, Diagnosis] = {}
        self.lock = threading.Lock()

    def status(self) -> dict:
        ok = bool(self.llm and self.llm.available())
        return {"llm": ok, "model": self.llm.model if self.llm else None, "manuals": self.manuals.documents()}

    def _llm(self):
        return self.llm if self.llm and self.llm.available() else None

    def _get(self, sid: str, user: dict) -> Diagnosis:
        with self.lock:
            d = self.sessions.get(sid)
        if d is None:
            raise KeyError("diagnostic introuvable ou expiré")
        if d.user.get("id") != user["id"] and user["role"] != "admin":
            raise PermissionError("ce diagnostic appartient à un autre technicien")
        return d

    def start(self, user: dict, machine_id: str | None, alert_id: int | None, text: str = "") -> dict:
        machine, alert, history = {}, None, []
        if machine_id:
            m = self.gw.machine(machine_id)
            if m is None:
                raise KeyError("machine inconnue")
            machine = m.summary(with_alerts=True)
            if alert_id is not None:
                alert = next((a for a in machine.get("alerts", []) if a.get("id") == int(alert_id)), None)
            elif machine.get("open_alert"):
                alert = machine["open_alert"]
            history = list(reversed(self.gw.storage.interventions(machine_id, 20)))
            machine = {"machine": machine["machine"], "name": machine.get("name")}
        d = Diagnosis(machine=machine, alert=alert, history=history, llm=self._llm(), user=user, manuals=self.manuals,
                      factory=getattr(self.gw, "history", None))
        d.lock = threading.Lock()
        d.saved = None
        with d.lock:
            d.start(str(text or "")[:2000])
            self._save_if_over(d)
        with self.lock:
            now = time.time()
            for sid in [s for s, x in self.sessions.items() if now - x.started > SESSION_TTL_S]:
                del self.sessions[sid]
            if len(self.sessions) >= MAX_SESSIONS:
                del self.sessions[min(self.sessions, key=lambda s: self.sessions[s].started)]
            self.sessions[d.id] = d
        return self._state(d)

    def reply(self, user: dict, sid: str, text: str) -> dict:
        d = self._get(sid, user)
        with d.lock:
            d.llm = self._llm()
            d.reply(text)
            self._save_if_over(d)
            return self._state(d)

    def close(self, user: dict, sid: str) -> dict:
        d = self._get(sid, user)
        with d.lock:
            d.close()
            self._save_if_over(d)
            return self._state(d)

    def _save_if_over(self, d: Diagnosis) -> None:
        if d.stage in ("done", "escalate") and d.saved is None:
            rec = self.gw.storage.add_intervention(d.record())
            d.saved = rec["id"]
            what = rec["cause_label"] if rec["resolved"] else "non résolu"
            self.gw.storage.log(d.user.get("username"), "intervention", f"{rec.get('machine') or '-'} : {what}")

    def _state(self, d: Diagnosis) -> dict:
        return {**d.state(), "intervention": d.saved, "llm": d.llm is not None}
