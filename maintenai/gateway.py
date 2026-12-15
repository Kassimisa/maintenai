"""Passerelle MaintenAI : reçoit les mesures des machines, les surveille et sert le tableau de bord.

Joue le rôle du serveur installé à l'usine. Chaque machine envoie une mesure par seconde
(HTTP POST, JSON, avec la clé d'appareil). Si la machine n'a pas encore de modèle, la
passerelle apprend d'abord son fonctionnement normal (tous ses régimes de marche), puis la
surveille. Tout est enregistré dans une base SQLite (data/maintenai.db).

Lancement :
    python -m maintenai.gateway                    # tableau de bord : http://127.0.0.1:8000
    python -m maintenai.gateway --learn 3600 --sensitivity equilibre

Au premier lancement, le tableau de bord demande de créer le compte administrateur.

États d'une machine :
    apprentissage -> normal / attention (pré-alerte) / alerte, arrêt, stabilisation
    (changement de régime en cours) ; hors ligne si plus de mesures.

API (JSON ; toutes les routes sauf /, readings et auth demandent d'être connecté) :
    GET  /api/auth/me                       compte connecté (401 sinon ; setup_needed si aucun compte)
    POST /api/auth/setup                    crée le 1er administrateur (depuis la passerelle elle-même)
    POST /api/auth/login | /api/auth/logout | /api/auth/password
    GET  /api/machines                      résumé du parc
    GET  /api/machines/<id>                 résumé + alertes + réglages
    GET  /api/machines/<id>/history?n=300   dernières mesures (ou ?from=…&to=… depuis la base)
    POST /api/machines/<id>/readings        {"timestamp": "...", "values": {...}}  en-tête X-Device-Key
    POST /api/machines/<id>/alerts/<n>/ack  acquitte une alerte (au nom du compte connecté)
    POST /api/machines/<id>/retrain         réapprend le normal après réparation          [admin]
    POST /api/machines/<id>/settings        nom, emplacement, sensibilité, limites…      [admin]
    GET  /api/report?days=30                rapport de maintenance du parc
    GET|POST /api/settings/notifications, POST …/test                                  [admin]
    GET  /api/settings/device-key, POST …/rotate                                       [admin]
    GET|POST /api/users, POST /api/users/<id>/delete, GET /api/audit                     [admin]
    GET  /api/assistant/status              modèle de langage local disponible ?
    POST /api/assistant/start               {"machine", "alert", "text"} : nouveau diagnostic guidé
    POST /api/assistant/<id>/reply          {"text"} : réponse du technicien
    POST /api/assistant/<id>/close          arrête le diagnostic (enregistré comme non résolu)
    GET  /api/interventions?machine=…       diagnostics clôturés
    GET  /api/manuals                       manuels de la bibliothèque et état de l'indexation
    GET  /api/manuals/<fichier.pdf>         manuel constructeur indexé (lien « page N »)
    POST /api/manuals/upload                ajouter un manuel (admin ; PDF brut, en-tête X-Filename)
    POST /api/manuals/<fichier.pdf>/remove  retirer un manuel (admin ; gardé dans data/manuals/_retires)
    GET  /api/history                       historiques de maintenance importés (GMAO)
    POST /api/history/upload                importer un export GMAO (admin ; CSV ou Excel, en-tête X-Filename)
    POST /api/history/remove                retirer un historique importé (admin ; {"file": …})
"""
import argparse
import ipaddress
import json
import re
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, parse_qs, urlparse

import pandas as pd

from maintenai import notify
from maintenai.anomaly.forecast import Forecaster, resolve_limits
from maintenai.anomaly.forecast import describe as describe_forecast
from maintenai.anomaly.model import SENSITIVITY
from maintenai.assistant.history import History
from maintenai.assistant.library import Library
from maintenai.assistant.manuals import manual_path
from maintenai.assistant.service import AssistantService
from maintenai.anomaly.monitor import (StreamMonitor, describe_alert, load_machine, model_path,
                                       same_problem, train_machine)
from maintenai.auth import AuthError, Accounts
from maintenai.config import CRITICAL_LIMITS, DATA_DIR, RESULTS_DIR, ROOT, SENSOR_LABELS
from maintenai.storage import Storage

LEGACY_ALERTS_DIR = RESULTS_DIR / "alerts"      # anciennes versions : fichiers JSON
LEGACY_FORECAST_DIR = RESULTS_DIR / "forecast"
DEVICE_KEY_FILE = DATA_DIR / "device_key.txt"   # lu par le simulateur sur le même ordinateur
DASHBOARD = Path(__file__).parent / "dashboard" / "index.html"
ATTENTION_RATIO = 0.75   # pré-alerte : au-delà de tout ce qui a été vu en marche normale
OFFLINE_AFTER_S = 10     # plus de mesure depuis 10 s -> machine hors ligne (affichage)
OFFLINE_NOTIFY_S = 120   # … depuis 2 min -> notification
HISTORY_SIZE = 900       # 15 minutes d'historique en mémoire par machine
COOKIE = "maintenai_session"
LEARN_MIN, LEARN_MAX = 120, 7 * 86400

MACHINE = r"([\w.-]+)"
ROUTES = {
    "summary": re.compile(rf"^/api/machines/{MACHINE}$"),
    "history": re.compile(rf"^/api/machines/{MACHINE}/history$"),
    "readings": re.compile(rf"^/api/machines/{MACHINE}/readings$"),
    "ack": re.compile(rf"^/api/machines/{MACHINE}/alerts/(\d+)/ack$"),
    "retrain": re.compile(rf"^/api/machines/{MACHINE}/retrain$"),
    "msettings": re.compile(rf"^/api/machines/{MACHINE}/settings$"),
    "user_delete": re.compile(r"^/api/users/(\d+)/delete$"),
    "manual": re.compile(r"^/api/manuals/([\w.-]+\.pdf)$"),
    "manual_remove": re.compile(r"^/api/manuals/([\w.-]+\.pdf)/remove$"),
    "assist_reply": re.compile(r"^/api/assistant/([0-9a-f]{12})/reply$"),
    "assist_close": re.compile(r"^/api/assistant/([0-9a-f]{12})/close$"),
}


def clean_text(value, n: int = 60) -> str:
    return re.sub(r"[^\w .,'()/#-]", "", str(value or ""), flags=re.UNICODE).strip()[:n]


class Machine:
    """État d'une machine côté passerelle : apprentissage, puis surveillance."""

    def __init__(self, gw: "Gateway", machine_id: str):
        self.gw, self.id, self.store = gw, machine_id, gw.storage
        self.settings = {"name": "", "location": "", "sensitivity": gw.sensitivity, "learn": gw.learn,
                         "limits": {}, **self.store.machine_settings(machine_id)}
        self.forecaster: Forecaster | None = None
        self.forecast: dict | None = None
        self.lock = threading.RLock()
        self.buffer: list[tuple[pd.Timestamp, dict]] = []
        self.monitor: StreamMonitor | None = None
        self.history: deque = deque(maxlen=HISTORY_SIZE)
        self.alerts: list[dict] = self._load_alerts()
        self.count = 0
        self.last_seen: float | None = None
        self.offline_notified = False
        self.last: dict = {"state": "apprentissage", "progress": f"0/{self.learn}"}
        if not gw.retrain and model_path(machine_id).exists():
            try:
                self.monitor = StreamMonitor(load_machine(machine_id))
            except Exception as exc:  # modèle d'une version trop ancienne : on réapprend
                print(f"[{machine_id}] modèle illisible ({exc}) : réapprentissage", flush=True)
            else:
                self._start_forecast(self.monitor.detector, keep_history=True)
                self.last = {"state": "normal"}

    @property
    def learn(self) -> int:
        return int(self.settings.get("learn") or self.gw.learn)

    # --- réception d'une mesure ----------------------------------------------------------
    def receive(self, timestamp, values: dict) -> dict:
        with self.lock:
            self.count += 1
            self.last_seen = time.time()
            self.offline_notified = False
            ts = pd.Timestamp(timestamp)
            if self.monitor is None:
                status = self._learning(ts, values)
                self._remember(ts, values, status)
                return status
            out = self.monitor.update(ts, values)
            detector = self.monitor.detector
            judged = out.get("judged", True)
            if out.get("stopped"):
                state = "arrêt"
            elif not judged:
                state = "stabilisation"
            elif out["alert"]:
                state = "alerte"
            elif out["score"] > ATTENTION_RATIO * detector.threshold:
                state = "attention"
            else:
                state = "normal"
            if out["event"]:
                self._on_event(out)
            elif self.monitor.active and self.alerts and self.alerts[-1]["end"] is None:
                cur, act = self.alerts[-1], self.monitor.active
                if act["severity"] >= cur["severity"]:  # une alerte rouverte garde son pic
                    cur["severity"] = act["severity"]
                    cur["top_sensors"] = act.get("top_sensors", [])
                new_frozen = set(act.get("frozen", [])) - set(cur.get("frozen", []))
                cur["frozen"] = sorted(set(cur.get("frozen", [])) | new_frozen)
                if new_frozen:
                    self.store.save_alert(self.id, cur)
                    self._notify_frozen(cur)
            if out.get("stopped"):
                health = None
            elif judged:
                health = round(detector.health(out["score"]), 1)
            else:
                health = self.last.get("health")
            status = {**out, "state": state, "health": health}
            # prévision : régime de référence, températures stabilisées (comparaisons justes)
            if self.forecaster and judged and out.get("variant", "full") == "full" \
                    and out.get("mode_label") in (None, 0):
                if self.forecaster.update(ts, values):
                    self._refresh_forecast()  # une fois par créneau horaire clôturé
            if self.forecast and self.forecast["status"] in ("degradation", "limite"):
                status["forecast"] = {k: self.forecast[k] for k in ("status", "label", "eta_days")}
            self._remember(ts, values, status)
            self.last = status
            return status

    # --- prévision de panne --------------------------------------------------------------
    def _limits(self) -> dict:
        table = dict(CRITICAL_LIMITS)
        for s, (low, high) in (self.settings.get("limits") or {}).items():
            table[s] = (low, high)
        return table

    def _start_forecast(self, detector, keep_history: bool, learning: list | None = None) -> None:
        if not getattr(detector, "sensor_mean", None):  # modèle enregistré avant la prévision
            self.forecaster, self.forecast = None, {"status": "indisponible"}
            return
        self.forecaster = Forecaster(detector.sensor_mean, detector.sensor_std, limits=self._limits(),
                                     bucket_s=self.gw.bucket_s)
        if keep_history:
            data = self.store.forecast(self.id)
            legacy = LEGACY_FORECAST_DIR / f"{self.id}.json"
            if data is None and legacy.exists():
                try:
                    data = json.loads(legacy.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    data = None
            if data:
                self.forecaster.load_dict(data)
        for t, v in learning or []:  # les mesures d'apprentissage commencent l'historique
            self.forecaster.update(t, v)
        self._refresh_forecast(save=False)

    def _refresh_forecast(self, save: bool = True) -> None:
        before = (self.forecast or {}).get("status")
        self.forecast = self.forecaster.predict()
        if save:
            self.store.save_forecast(self.id, self.forecaster.to_dict())
        if self.forecast["status"] in ("degradation", "limite") and before != self.forecast["status"]:
            text = describe_forecast(self.forecast)
            print(f"[{self.id}] 📉 {text}", flush=True)
            self.gw.notifier.notify("forecast", self.id, f"{self.title} : prévision de panne", text,
                                    {k: v for k, v in self.forecast.items() if k not in ("series", "projection")})

    def _learning(self, ts: pd.Timestamp, values: dict) -> dict:
        self.buffer.append((ts, values))
        if len(self.buffer) < self.learn:
            self.last = {"state": "apprentissage", "progress": f"{len(self.buffer)}/{self.learn}"}
            return self.last
        df = pd.DataFrame([v for _, v in self.buffer], index=[t for t, _ in self.buffer])
        try:
            detector = train_machine(self.id, df, self.settings["sensitivity"], sensors=list(df.columns))
        except ValueError as exc:  # ex. machine presque toujours à l'arrêt : on continue d'apprendre
            print(f"[{self.id}] apprentissage prolongé : {exc}", flush=True)
            self.settings["learn"] = min(self.learn * 2, LEARN_MAX)
            self.last = {"state": "apprentissage", "progress": f"{len(self.buffer)}/{self.learn}",
                         "message": str(exc)}
            return self.last
        self.monitor = StreamMonitor(detector)
        self.monitor.prime(df)  # historique pour les fenêtres glissantes et le régime en cours
        self._start_forecast(detector, keep_history=False, learning=self.buffer)
        self.buffer.clear()
        modes = ", ".join(m["name"] for m in detector.trained_info.get("modes", [])) or "un régime"
        print(f"[{self.id}] ✅ apprentissage terminé sur {len(df)} mesures, {len(detector.sensors)} "
              f"capteurs · régimes : {modes} · surveillance active", flush=True)
        self.store.log(None, "apprentissage", f"{self.id} : {len(df)} mesures, régimes : {modes}")
        self.last = {"state": "entraîné", "progress": f"{len(df)}/{len(df)}"}
        return self.last

    def _remember(self, ts, values: dict, status: dict) -> None:
        point = {"time": ts.isoformat(), "values": values, "state": status["state"],
                 "score": status.get("score"), "threshold": status.get("threshold"),
                 "health": status.get("health"), "mode": status.get("mode")}
        self.history.append(point)
        self.store.add_reading(self.id, point["time"], values, point["score"], point["health"], point["state"])

    @property
    def title(self) -> str:
        return self.settings.get("name") or self.id

    # --- alertes -------------------------------------------------------------------------
    def _on_event(self, out: dict) -> None:
        info = out["alert_info"]
        prev = self.alerts[-1] if self.alerts else None
        gap = (pd.Timestamp(info["start"]) - pd.Timestamp(prev["end"])).total_seconds() \
            if prev and prev.get("end") else None
        if out["event"] == "start" and prev and same_problem(prev, info.get("top_sensors", []), gap):
            # même problème revenu peu après : on rouvre l'alerte (elle garde son acquittement)
            prev["end"] = None
            prev["occurrences"] = prev.get("occurrences", 1) + 1
            self.store.save_alert(self.id, prev)
            print(f"[{self.id}] ⚠️  {out['time']}  le problème réapparaît "
                  f"({prev['occurrences']}e fois) : alerte n°{prev['id']} rouverte", flush=True)
            self.gw.notifier.notify("reopen", self.id, f"{self.title} : le problème réapparaît",
                                    f"Le problème réapparaît ({prev['occurrences']}e fois, aggravation probable).\n"
                                    + describe_alert(prev), prev)
        elif out["event"] == "start":
            alert = {"start": info["start"], "end": None, "severity": info["severity"],
                     "top_sensors": info.get("top_sensors", []), "frozen": info.get("frozen", []),
                     "ack_by": None, "ack_at": None, "occurrences": 1, "mode": out.get("mode")}
            self.alerts.append(self.store.save_alert(self.id, alert))
            causes = ", ".join(f"{s['label']} {s['share']:.0%}" for s in info.get("top_sensors", []))
            print(f"[{self.id}] ⚠️  {out['time']}  ALERTE · capteurs en cause : {causes}", flush=True)
            if alert["frozen"]:
                self._notify_frozen(alert)
            else:
                self.gw.notifier.notify("alert", self.id, f"{self.title} : anomalie détectée",
                                        describe_alert({**alert, "end": "en cours", "duration_s": 0}), alert)
        elif self.alerts and self.alerts[-1]["end"] is None:
            last = self.alerts[-1]
            last.update(end=info["end"], severity=max(info["severity"], last["severity"]))
            last["duration_s"] = int((pd.Timestamp(last["end"]) - pd.Timestamp(last["start"])).total_seconds())
            self.store.save_alert(self.id, last)
            print(f"[{self.id}] ✅ {out['time']}  retour à la normale "
                  f"(gravité max x{info['severity']})", flush=True)
        del self.alerts[:-200]

    def _notify_frozen(self, alert: dict) -> None:
        names = ", ".join(SENSOR_LABELS.get(s, s) for s in alert.get("frozen", []))
        self.gw.notifier.notify("frozen", self.id, f"{self.title} : capteur figé ({names})",
                                f"Le capteur {names} ne varie plus : vérifier le capteur et son câblage "
                                "avant la machine. La surveillance de ce capteur n'est plus fiable.", alert)

    def acknowledge(self, alert_id: int, user: dict) -> dict:
        with self.lock:
            alert = next((a for a in self.alerts if a["id"] == alert_id), None)
            if alert is None:
                raise KeyError("alerte inconnue")
            alert.update(ack_by=user["name"], ack_at=datetime.now().isoformat(timespec="seconds"),
                         ack_user=user["username"])
            self.store.save_alert(self.id, alert)
            self.store.log(user["username"], "acquittement", f"{self.id} : alerte n°{alert_id}")
            return alert

    def retrain(self, user: dict | None = None) -> None:
        """Après une réparation : réapprend le nouveau fonctionnement normal."""
        with self.lock:
            self.monitor = None
            self.buffer.clear()
            if self.alerts:  # après réparation, une nouvelle alerte n'est plus « le même problème »
                last = self.alerts[-1]
                if last["end"] is None:
                    last["end"] = datetime.now().isoformat(timespec="seconds")
                last["repaired"] = True
                self.store.save_alert(self.id, last)
            # après réparation, l'ancienne tendance ne veut plus rien dire
            self.forecaster, self.forecast = None, None
            self.store.save_forecast(self.id, None)
            self.last = {"state": "apprentissage", "progress": f"0/{self.learn}"}
            self.store.log(user["username"] if user else None, "réapprentissage", self.id)
            print(f"[{self.id}] 🔄 réapprentissage demandé", flush=True)

    def update_settings(self, data: dict, user: dict) -> dict:
        with self.lock:
            new = dict(self.settings)
            if "name" in data:
                new["name"] = clean_text(data["name"])
            if "location" in data:
                new["location"] = clean_text(data["location"])
            if "learn" in data:
                learn = int(data["learn"])
                if not LEARN_MIN <= learn <= LEARN_MAX:
                    raise ValueError(f"Apprentissage : entre {LEARN_MIN} et {LEARN_MAX} mesures.")
                new["learn"] = learn
            if "sensitivity" in data:
                if data["sensitivity"] not in SENSITIVITY:
                    raise ValueError("Sensibilité : sensible, equilibre ou precis.")
                new["sensitivity"] = data["sensitivity"]
            if "limits" in data:
                limits = {}
                for s, pair in (data["limits"] or {}).items():
                    if s not in SENSOR_LABELS and s not in self._sensors():
                        raise ValueError(f"Capteur inconnu : {s}")
                    low, high = (None if v in (None, "") else float(v) for v in pair)
                    if low is not None and high is not None and low >= high:
                        raise ValueError(f"{SENSOR_LABELS.get(s, s)} : limite basse ≥ limite haute.")
                    limits[s] = [low, high]
                new["limits"] = limits
            self.settings = new
            self.store.set_machine_settings(self.id, new)
            if self.monitor and self.monitor.detector.sensitivity != new["sensitivity"]:
                self.monitor.detector.set_sensitivity(new["sensitivity"])
                self.monitor.detector.save(model_path(self.id))
            if self.forecaster:
                self.forecaster.limits = resolve_limits(self.forecaster.baseline, self.forecaster.spread,
                                                        self._limits())
                self._refresh_forecast(save=False)
            self.store.log(user["username"], "réglages", f"{self.id} : {json.dumps(data, ensure_ascii=False)[:300]}")
            return self.public_settings()

    def _sensors(self) -> list[str]:
        if self.monitor:
            return list(self.monitor.detector.sensors)
        return list(self.history[-1]["values"]) if self.history else []

    def public_settings(self) -> dict:
        sensors = self._sensors()
        base = resolve_limits({s: 0 for s in sensors}, {}, self._limits())
        return {**self.settings, "effective_limits": {s: list(v) for s, v in base.items()},
                "default_limits": {s: list(CRITICAL_LIMITS[s]) for s in sensors if s in CRITICAL_LIMITS}}

    def _load_alerts(self) -> list[dict]:
        alerts = self.store.alerts(self.id)
        legacy = LEGACY_ALERTS_DIR / f"{self.id}.json"
        if not alerts and legacy.exists():  # import unique des anciennes alertes (fichiers JSON)
            try:
                for a in json.loads(legacy.read_text(encoding="utf-8")):
                    a.pop("id", None)
                    self.store.save_alert(self.id, a)
                legacy.rename(legacy.with_suffix(".json.importé"))
            except (json.JSONDecodeError, OSError):
                pass
            alerts = self.store.alerts(self.id)
        return alerts

    # --- lecture -------------------------------------------------------------------------
    def summary(self, with_alerts: bool = False) -> dict:
        with self.lock:
            age = None if self.last_seen is None else round(time.time() - self.last_seen, 1)
            online = age is not None and age <= OFFLINE_AFTER_S
            detector = self.monitor.detector if self.monitor else None
            open_alert = self.alerts[-1] if self.alerts and self.alerts[-1]["end"] is None else None
            out = {
                "machine": self.id,
                "name": self.settings.get("name") or "",
                "location": self.settings.get("location") or "",
                "state": self.last["state"] if online else "hors ligne",
                "online": online,
                "last_seen_s": age,
                "readings": self.count,
                "progress": self.last.get("progress"),
                "message": self.last.get("message"),
                "health": self.last.get("health"),
                "score": self.last.get("score"),
                "mode": self.last.get("mode"),
                "threshold": detector.threshold if detector else None,
                "attention": detector.threshold * ATTENTION_RATIO if detector else None,
                "sensitivity": detector.sensitivity if detector else self.settings["sensitivity"],
                "trained": detector.trained_info if detector else None,
                "sensors": list(detector.sensors) if detector else
                           (list(self.history[-1]["values"]) if self.history else []),
                "labels": SENSOR_LABELS,
                "last_values": self.history[-1]["values"] if self.history else {},
                "open_alert": open_alert,
                "unacknowledged": sum(1 for a in self.alerts if not a.get("ack_by")),
                "alerts_total": len(self.alerts),
            }
            fc = self.forecast
            # la liste du parc n'a pas besoin des courbes : seulement la fiche machine
            out["forecast"] = fc if with_alerts or not fc else \
                {k: v for k, v in fc.items() if k not in ("series", "projection")}
            if with_alerts:
                out["alerts"] = list(reversed(self.alerts[-50:]))
                out["settings"] = self.public_settings()
            return out

    def recent(self, n: int) -> list[dict]:
        with self.lock:
            return list(self.history)[-n:]


class Gateway:
    def __init__(self, learn: int = 400, sensitivity: str = "equilibre", retrain: bool = False,
                 bucket_s: int = 3600, storage: Storage | None = None, llm: bool = True):
        self.learn, self.sensitivity, self.retrain, self.bucket_s = learn, sensitivity, retrain, bucket_s
        self.storage = storage or Storage()
        self.accounts = Accounts(self.storage)
        self.notifier = notify.Notifier(lambda: self.storage.get_setting("notifications"),
                                        log=lambda m: print(m, flush=True))
        self.machines: dict[str, Machine] = {}
        self.lock = threading.Lock()
        self.assistant = AssistantService(self, use_llm=llm)
        self.library = Library()          # manuels constructeurs (indexés au démarrage par main())
        self.history = History()          # historique de maintenance importé (export GMAO de l'usine)
        for machine_id in self.storage.known_machines():  # parc connu : affiché même hors ligne
            if re.fullmatch(r"[\w.-]+", machine_id):
                self.machines[machine_id] = Machine(self, machine_id)
        self._stop = threading.Event()
        threading.Thread(target=self._watch, daemon=True, name="hors-ligne").start()

    def machine(self, machine_id: str, create: bool = False) -> Machine | None:
        with self.lock:
            if machine_id not in self.machines and create:
                self.machines[machine_id] = Machine(self, machine_id)
                if not self.storage.machine_settings(machine_id):
                    self.storage.set_machine_settings(machine_id, self.machines[machine_id].settings)
            return self.machines.get(machine_id)

    def _watch(self) -> None:
        """Prévient quand une machine n'envoie plus rien (capteur débranché, réseau coupé…)."""
        while not self._stop.wait(15):
            for m in list(self.machines.values()):
                if m.last_seen and not m.offline_notified and time.time() - m.last_seen > OFFLINE_NOTIFY_S:
                    m.offline_notified = True
                    self.notifier.notify("offline", m.id, f"{m.title} : machine hors ligne",
                                         f"Aucune mesure reçue depuis {OFFLINE_NOTIFY_S // 60} minutes. "
                                         "Vérifier l'alimentation du capteur et le réseau.")

    def report(self, days: int) -> dict:
        """Rapport de maintenance : disponibilité, alertes, réactivité, prévisions."""
        since = (datetime.now() - timedelta(days=days)).isoformat()
        alerts = self.storage.all_alerts(since)
        out = []
        for m in list(self.machines.values()):
            stats = self.storage.daily_stats(m.id, since)
            n = sum(d["n"] for d in stats) or 0
            judged = sum(d["judged"] or 0 for d in stats)
            mine =[a for a in alerts if a["machine"] == m.id]
            acked = [a for a in mine if a.get("ack_at")]
            delays = [(pd.Timestamp(a["ack_at"]) - pd.Timestamp(a["start"])).total_seconds() / 60
                      for a in acked if a.get("start")]
            delays = [d for d in delays if d >= 0]
            durations = [a.get("duration_s") or 0 for a in mine if a.get("end")]
            fc = m.forecast or {}
            out.append({
                "machine": m.id, "name": m.title, "location": m.settings.get("location", ""),
                "hours_measured": round(n / 3600, 1),
                "running_pct": round(100 * (1 - sum(d["stopped"] or 0 for d in stats) / n), 1) if n else None,
                "alert_pct": round(100 * sum(d["alert"] or 0 for d in stats) / n, 2) if n else None,
                # santé moyenne : seulement le temps où l'IA juge la machine (ni apprentissage ni arrêt)
                "mean_health": round(sum((d["health"] or 0) * (d["judged"] or 0) for d in stats) / judged, 1) if judged else None,
                "alerts": len(mine), "acknowledged": len(acked),
                "mean_ack_min": round(sum(delays) / len(delays), 1) if delays else None,
                "mean_alert_min": round(sum(durations) / len(durations) / 60, 1) if durations else None,
                "frozen_sensors": sorted({s for a in mine for s in a.get("frozen", [])}),
                "forecast": describe_forecast(fc) if fc.get("status") in ("degradation", "limite") else None,
                "daily": stats,
            })
        return {"days": days, "since": since, "generated_at": datetime.now().isoformat(timespec="seconds"),
                "machines": out}


def make_handler(gateway: Gateway):
    accounts = gateway.accounts

    class Handler(BaseHTTPRequestHandler):
        server_version = "MaintenAI"
        sys_version = ""

        def _send(self, code: int, payload, content_type="application/json; charset=utf-8",
                  cookie: str | None = None) -> None:
            body = payload if isinstance(payload, bytes) else \
                json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' "
                             "'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
            if cookie is not None:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(body)

        def _json_body(self) -> dict:
            length = int(self.headers.get("Content-Length", 0))
            if length > 100_000:
                raise ValueError("message trop gros")
            data = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("objet JSON attendu")
            return data

        def _token(self) -> str | None:
            jar = SimpleCookie(self.headers.get("Cookie", ""))
            return jar[COOKIE].value if COOKIE in jar else None

        def _user(self) -> dict | None:
            return accounts.user_for(self._token())

        def _session_cookie(self, token: str | None) -> str:
            if token is None:
                return f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"
            return f"{COOKIE}={token}; Path=/; Max-Age={12 * 3600}; HttpOnly; SameSite=Strict"

        def _local(self) -> bool:
            try:
                return ipaddress.ip_address(self.client_address[0]).is_loopback
            except ValueError:
                return False

        def _route(self, path: str):
            for name, pattern in ROUTES.items():
                if m := pattern.match(path):
                    return name, m.groups()
            return None, ()

        # --- lecture ---------------------------------------------------------------------
        def do_GET(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if url.path in ("/", "/index.html"):
                return self._send(200, DASHBOARD.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/auth/me":
                user = self._user()
                if user is None:
                    return self._send(401, {"error": "non connecté", "setup_needed": not accounts.has_users(),
                                            "local": self._local()})
                return self._send(200, {"user": user})
            if not url.path.startswith("/api/"):
                return self._send(404, {"error": "introuvable"})
            user = self._user()
            if user is None:
                return self._send(401, {"error": "connexion requise"})
            if url.path == "/api/machines":
                return self._send(200, {"machines": [m.summary() for m in list(gateway.machines.values())]})
            if url.path == "/api/assistant/status":
                return self._send(200, gateway.assistant.status())
            if url.path == "/api/history/template":
                return self._send(200, (ROOT / "docs" / "modele_export_GMAO.csv").read_bytes(), "text/csv; charset=utf-8")
            if url.path == "/api/history":
                return self._send(200, {"files": gateway.history.files(), "status": gateway.history.status()})
            if url.path == "/api/manuals":
                return self._send(200, {"documents": gateway.library.documents(),
                                        "status": gateway.library.status()})
            if url.path.startswith("/api/manuals/"):
                name, groups = self._route(url.path)
                path = manual_path(groups[0]) if name == "manual" else None
                if path is None:
                    return self._send(404, {"error": "manuel introuvable"})
                return self._send(200, path.read_bytes(), "application/pdf")
            if url.path == "/api/interventions":
                machine_id = q.get("machine", [None])[0]
                return self._send(200, {"interventions": gateway.storage.interventions(machine_id)})
            if url.path == "/api/report":
                days = max(1, min(int(q.get("days", ["30"])[0]), 365))
                return self._send(200, gateway.report(days))
            admin_routes = {"/api/settings/notifications", "/api/settings/device-key", "/api/users", "/api/audit"}
            if url.path in admin_routes:
                if user["role"] != "admin":
                    return self._send(403, {"error": "réservé aux administrateurs"})
                if url.path == "/api/settings/notifications":
                    return self._send(200, {"config": notify.public(gateway.storage.get_setting("notifications")),
                                            "events": notify.EVENTS})
                if url.path == "/api/settings/device-key":
                    return self._send(200, {"key": accounts.device_key()})
                if url.path == "/api/users":
                    return self._send(200, {"users": accounts.users()})
                return self._send(200, {"audit": gateway.storage.audit()})
            name, groups = self._route(url.path)
            machine = gateway.machine(groups[0]) if groups and name in ("summary", "history") else None
            if machine is None:
                return self._send(404, {"error": "machine inconnue"})
            if name == "summary":
                return self._send(200, machine.summary(with_alerts=True))
            if "from" in q:
                points = gateway.storage.readings(machine.id, q["from"][0], q.get("to", [None])[0])
                return self._send(200, {"points": points})
            n = int(q.get("n", ["300"])[0])
            return self._send(200, {"points": machine.recent(max(1, min(n, HISTORY_SIZE)))})

        # --- écriture --------------------------------------------------------------------
        def do_POST(self):
            path = urlparse(self.path).path
            name, groups = self._route(path)
            try:
                if name == "readings":  # appareils : clé d'appareil, pas de compte
                    if not accounts.check_device(self.headers.get("X-Device-Key")):
                        return self._send(401, {"error": "clé d'appareil invalide (en-tête X-Device-Key)"})
                    data = self._json_body()
                    values = {str(k): float(v) if v is not None else None for k, v in data["values"].items()}
                    if not values or len(values) > 64:
                        raise ValueError("entre 1 et 64 capteurs")
                    timestamp = data.get("timestamp") or datetime.now().isoformat()
                    machine = gateway.machine(groups[0], create=True)
                    return self._send(200, machine.receive(timestamp, values))
                if path == "/api/manuals/upload":  # PDF brut + en-tête X-Filename (un formulaire d'un autre site ne peut pas l'envoyer)
                    return self._upload_manual()
                if path == "/api/history/upload":
                    return self._upload_history()
                # navigateur : JSON obligatoire (protège des formulaires envoyés depuis un autre site)
                if "application/json" not in self.headers.get("Content-Type", ""):
                    return self._send(415, {"error": "Content-Type application/json attendu"})
                if path == "/api/auth/login":
                    data = self._json_body()
                    token, user = accounts.login(data.get("username", ""), data.get("password", ""))
                    gateway.storage.log(user["username"], "connexion")
                    return self._send(200, {"user": user}, cookie=self._session_cookie(token))
                if path == "/api/auth/setup":
                    if accounts.has_users():
                        return self._send(409, {"error": "un administrateur existe déjà"})
                    if not self._local():
                        return self._send(403, {"error": "le premier compte se crée depuis l'ordinateur de la passerelle"})
                    data = self._json_body()
                    accounts.create(data.get("username"), data.get("name"), data.get("password"), "admin")
                    token, user = accounts.login(data.get("username"), data.get("password"))
                    gateway.storage.log(user["username"], "création du compte administrateur")
                    return self._send(200, {"user": user}, cookie=self._session_cookie(token))
                user = self._user()
                if user is None:
                    return self._send(401, {"error": "connexion requise"})
                if path == "/api/auth/logout":
                    accounts.logout(self._token())
                    return self._send(200, {"ok": True}, cookie=self._session_cookie(None))
                if path == "/api/auth/password":
                    data = self._json_body()
                    accounts.login(user["username"], data.get("current", ""))  # vérifie l'ancien
                    accounts.set_password(user["id"], data.get("new", ""))
                    token, _ = accounts.login(user["username"], data.get("new", ""))
                    gateway.storage.log(user["username"], "changement de mot de passe")
                    return self._send(200, {"ok": True}, cookie=self._session_cookie(token))
                if path == "/api/assistant/start" or name in ("assist_reply", "assist_close"):
                    return self._assistant(path, name, groups, user)
                if name == "ack":
                    machine = gateway.machine(groups[0])
                    if machine is None:
                        return self._send(404, {"error": "machine inconnue"})
                    return self._send(200, machine.acknowledge(int(groups[1]), user))
                if user["role"] != "admin":
                    return self._send(403, {"error": "réservé aux administrateurs"})
                return self._admin_post(path, name, groups, user)
            except AuthError as exc:
                self._send(401 if path == "/api/auth/login" else 400, {"error": str(exc)})
            except KeyError as exc:
                self._send(404 if name == "ack" else 400, {"error": f"requête invalide : {exc}"})
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                self._send(400, {"error": f"requête invalide : {exc}"})

        def _upload_manual(self):
            user = self._user()
            if user is None:
                return self._send(401, {"error": "connexion requise"})
            if user["role"] != "admin":
                return self._send(403, {"error": "réservé aux administrateurs"})
            if "application/pdf" not in self.headers.get("Content-Type", "") or not self.headers.get("X-Filename"):
                return self._send(415, {"error": "PDF attendu (Content-Type application/pdf, en-tête X-Filename)"})
            length = int(self.headers.get("Content-Length", 0))
            if length <= 0 or length > 80 * 1024 * 1024:
                return self._send(413, {"error": "fichier vide ou trop gros (80 Mo au plus)"})
            data = self.rfile.read(length)
            result = gateway.library.add(unquote(self.headers["X-Filename"]), data)
            gateway.storage.log(user["username"], "ajout d'un manuel", result["source"])
            return self._send(200, result)

        def _upload_history(self):
            user = self._user()
            if user is None:
                return self._send(401, {"error": "connexion requise"})
            if user["role"] != "admin":
                return self._send(403, {"error": "réservé aux administrateurs"})
            if "application/octet-stream" not in self.headers.get("Content-Type", "") or not self.headers.get("X-Filename"):
                return self._send(415, {"error": "fichier attendu (Content-Type application/octet-stream, en-tête X-Filename)"})
            length = int(self.headers.get("Content-Length", 0))
            if length <= 0 or length > 60 * 1024 * 1024:
                return self._send(413, {"error": "fichier vide ou trop gros (60 Mo au plus)"})
            result = gateway.history.start_import(unquote(self.headers["X-Filename"]), self.rfile.read(length))
            gateway.storage.log(user["username"], "import de l'historique GMAO", f"{result['file']} ({result['rows']} lignes)")
            return self._send(200, result)

        def _assistant(self, path: str, name: str | None, groups: tuple, user: dict):
            data = self._json_body()
            service = gateway.assistant
            try:
                if path == "/api/assistant/start":
                    alert = data.get("alert")
                    state = service.start(user, data.get("machine") or None,
                                          int(alert) if alert not in (None, "") else None, data.get("text", ""))
                elif name == "assist_reply":
                    state = service.reply(user, groups[0], str(data.get("text", "")))
                else:
                    state = service.close(user, groups[0])
            except PermissionError as exc:
                return self._send(403, {"error": str(exc)})
            except KeyError as exc:
                return self._send(404, {"error": str(exc).strip("'\"")})
            return self._send(200, state)

        def _admin_post(self, path: str, name: str | None, groups: tuple, user: dict):
            store = gateway.storage
            if name in ("retrain", "msettings"):
                machine = gateway.machine(groups[0])
                if machine is None:
                    return self._send(404, {"error": "machine inconnue"})
                if name == "retrain":
                    machine.retrain(user)
                    return self._send(200, {"ok": True})
                return self._send(200, machine.update_settings(self._json_body(), user))
            if path == "/api/settings/notifications":
                cfg = notify.merge(store.get_setting("notifications") or {}, self._json_body())
                store.set_setting("notifications", cfg)
                store.log(user["username"], "réglages des notifications")
                return self._send(200, {"config": notify.public(cfg)})
            if path == "/api/settings/notifications/test":
                cfg = notify.merge(store.get_setting("notifications") or {}, {})
                if not (cfg["email"]["enabled"] or cfg["webhook"]["enabled"]):
                    return self._send(400, {"error": "aucun canal activé"})
                result = gateway.notifier.send_now(cfg, "test", "test", "Test de notification",
                                                   f"Message de test envoyé par {user['name']}. "
                                                   "Si vous le recevez, les notifications fonctionnent.")
                return self._send(200, {"result": result})
            if path == "/api/settings/device-key/rotate":
                key = accounts.new_device_key()
                write_device_key(key)
                store.log(user["username"], "nouvelle clé d'appareil")
                return self._send(200, {"key": key})
            if path == "/api/users":
                data = self._json_body()
                created = accounts.create(data.get("username"), data.get("name"), data.get("password"),
                                          data.get("role", "technicien"))
                store.log(user["username"], "création de compte", f"{created['username']} ({created['role']})")
                return self._send(200, {"user": created})
            if path == "/api/history/remove":
                data = self._json_body()
                result = gateway.history.remove(str(data.get("file", "")))
                store.log(user["username"], "retrait d'un historique GMAO", result["removed"])
                return self._send(200, result)
            if name == "manual_remove":
                result = gateway.library.remove(groups[0])
                store.log(user["username"], "retrait d'un manuel", groups[0])
                return self._send(200, result)
            if name == "user_delete":
                accounts.delete(int(groups[0]), user)
                store.log(user["username"], "suppression de compte", groups[0])
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "introuvable"})

        def log_message(self, *args):  # pas une ligne par requête : seules les alertes s'affichent
            pass

    return Handler


def write_device_key(key: str) -> None:
    DEVICE_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    DEVICE_KEY_FILE.write_text(key, encoding="utf-8")


def assistant_line(gw: Gateway) -> str:
    st = gw.assistant.status()
    if st["model"] is None:
        return "guidé (sans modèle de langage)"
    docs = f" · {len(st['manuals'])} manuel(s) indexé(s)" if st["manuals"] else " · aucun manuel indexé"
    if st["llm"]:
        return f"guidé + modèle local {st['model']} (questions libres){docs}"
    return f"guidé ; modèle local {st['model']} indisponible (lancez Ollama pour les questions libres)"


def serve(host: str, port: int, gateway: Gateway) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(gateway))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1",
                        help="0.0.0.0 pour accepter les capteurs et navigateurs du réseau de l'usine")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--learn", type=int, default=1800,
                        help="mesures d'apprentissage par nouvelle machine (1 mesure = 1 s). Une vraie "
                             "machine : au moins quelques heures couvrant tous ses régimes (ex. 14400)")
    parser.add_argument("--sensitivity", choices=SENSITIVITY, default="equilibre")
    parser.add_argument("--retrain", action="store_true", help="réapprendre même si un modèle existe")
    parser.add_argument("--bucket", type=int, default=3600,
                        help="prévision de panne : une moyenne par créneau de N secondes (défaut 1 h)")
    parser.add_argument("--db", type=Path, default=None, help="fichier de base de données (défaut data/maintenai.db)")
    parser.add_argument("--no-llm", action="store_true",
                        help="assistant sans modèle de langage local (diagnostic guidé seul)")
    parser.add_argument("--keep-days", type=int, default=90, help="durée de conservation des mesures (jours)")
    args = parser.parse_args()

    storage = Storage(args.db, keep_days=args.keep_days) if args.db else Storage(keep_days=args.keep_days)
    gw = Gateway(args.learn, args.sensitivity, args.retrain, args.bucket, storage=storage, llm=not args.no_llm)
    gw.library.sync()   # reprend la base vectorielle et indexe les nouveaux PDF de data/manuals (arrière-plan)
    key = gw.accounts.device_key()
    write_device_key(key)
    server = serve(args.host, args.port, gw)
    shown = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    print(f"Passerelle MaintenAI prête.\n  Tableau de bord : http://{shown}:{args.port}\n"
          f"  Apprentissage : {args.learn} mesures · sensibilité : {args.sensitivity}\n"
          f"  Clé d'appareil (capteurs) : {key}\n"
          f"  Machines connues : {len(gw.machines)}\n"
          f"  Assistant de diagnostic : {assistant_line(gw)}"
          + ("" if gw.accounts.has_users() else "\n  ➜ Premier lancement : ouvrez le tableau de bord pour créer "
             "le compte administrateur.")
          + "\n  Ctrl+C pour arrêter.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nPasserelle arrêtée.")
    finally:
        storage.close()


if __name__ == "__main__":
    main()
