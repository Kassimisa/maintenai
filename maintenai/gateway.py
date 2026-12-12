"""Passerelle MaintenAI : reçoit les mesures des machines, les surveille et sert le tableau de bord.

Joue le rôle du serveur installé à l'usine. Chaque machine envoie une mesure par seconde
(HTTP POST, JSON). Si la machine n'a pas encore de modèle, la passerelle apprend d'abord son
fonctionnement normal sur les `--learn` premières mesures, puis la surveille.

Lancement :
    python -m maintenai.gateway                    # tableau de bord : http://127.0.0.1:8000
    python -m maintenai.gateway --port 8000 --learn 400 --sensitivity equilibre

États d'une machine :
    apprentissage -> normal / attention (pré-alerte) / alerte ; hors ligne si plus de mesures.

API :
    GET  /                                      tableau de bord (page web)
    GET  /api/machines                          résumé de toutes les machines
    GET  /api/machines/<id>                     résumé + historique des alertes d'une machine
    GET  /api/machines/<id>/history?n=300       dernières mesures, scores et états
    POST /api/machines/<id>/readings            {"timestamp": "...", "values": {"Current": 2.4, ...}}
    POST /api/machines/<id>/alerts/<n>/ack      {"by": "nom du technicien"}  acquitte une alerte
    POST /api/machines/<id>/retrain             réapprend le fonctionnement normal (après réparation)
"""
import argparse
import json
import re
import threading
import time
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pandas as pd

from maintenai.anomaly.model import SENSITIVITY
from maintenai.anomaly.monitor import StreamMonitor, load_machine, model_path, train_machine
from maintenai.config import RESULTS_DIR, SENSOR_LABELS

ALERTS_DIR = RESULTS_DIR / "alerts"
DASHBOARD = Path(__file__).parent / "dashboard" / "index.html"
ATTENTION_RATIO = 0.75  # pré-alerte : au-delà de tout ce qui a été vu en marche normale
OFFLINE_AFTER_S = 10    # plus de mesure depuis 10 s -> machine hors ligne
HISTORY_SIZE = 900      # 15 minutes d'historique en mémoire par machine

MACHINE = r"([\w.-]+)"
ROUTES = {
    "summary": re.compile(rf"^/api/machines/{MACHINE}$"),
    "history": re.compile(rf"^/api/machines/{MACHINE}/history$"),
    "readings": re.compile(rf"^/api/machines/{MACHINE}/readings$"),
    "ack": re.compile(rf"^/api/machines/{MACHINE}/alerts/(\d+)/ack$"),
    "retrain": re.compile(rf"^/api/machines/{MACHINE}/retrain$"),
}


class Machine:
    """État d'une machine côté passerelle : apprentissage, puis surveillance."""

    def __init__(self, machine_id: str, learn: int, sensitivity: str, retrain: bool):
        self.id = machine_id
        self.learn = learn
        self.sensitivity = sensitivity
        self.lock = threading.RLock()
        self.buffer: list[tuple[pd.Timestamp, dict]] = []
        self.monitor: StreamMonitor | None = None
        self.history: deque = deque(maxlen=HISTORY_SIZE)
        self.alerts: list[dict] = self._load_alerts()
        self.count = 0
        self.last_seen: float | None = None
        self.last: dict = {"state": "apprentissage", "progress": f"0/{learn}"}
        if not retrain and model_path(machine_id).exists():
            self.monitor = StreamMonitor(load_machine(machine_id))
            self.last = {"state": "normal"}
            print(f"[{machine_id}] modèle existant chargé : surveillance immédiate", flush=True)

    # --- réception d'une mesure ----------------------------------------------------------
    def receive(self, timestamp, values: dict) -> dict:
        with self.lock:
            self.count += 1
            self.last_seen = time.time()
            ts = pd.Timestamp(timestamp)
            if self.monitor is None:
                status = self._learning(ts, values)
                self._remember(ts, values, status)
                return status
            out = self.monitor.update(ts, values)
            detector = self.monitor.detector
            if out["alert"]:
                state = "alerte"
            elif out["score"] > ATTENTION_RATIO * detector.threshold:
                state = "attention"
            else:
                state = "normal"
            if out["event"]:
                self._on_event(out)
            elif self.monitor.active and self.alerts and self.alerts[-1]["end"] is None:
                self.alerts[-1]["severity"] = self.monitor.active["severity"]
                self.alerts[-1]["top_sensors"] = self.monitor.active.get("top_sensors", [])
            status = {**out, "state": state, "health": round(detector.health(out["score"]), 1)}
            self._remember(ts, values, status)
            self.last = status
            return status

    def _learning(self, ts: pd.Timestamp, values: dict) -> dict:
        self.buffer.append((ts, values))
        if len(self.buffer) < self.learn:
            self.last = {"state": "apprentissage", "progress": f"{len(self.buffer)}/{self.learn}"}
            return self.last
        df = pd.DataFrame([v for _, v in self.buffer], index=[t for t, _ in self.buffer])
        detector = train_machine(self.id, df, self.sensitivity, sensors=list(df.columns))
        self.monitor = StreamMonitor(detector)
        for t, v in self.buffer[-detector.history_needed:]:  # historique pour les fenêtres
            self.monitor.update(t, v)
        self.buffer.clear()
        print(f"[{self.id}] ✅ apprentissage terminé sur {self.learn} mesures, "
              f"{len(detector.sensors)} capteurs · surveillance active", flush=True)
        self.last = {"state": "entraîné", "progress": f"{self.learn}/{self.learn}"}
        return self.last

    def _remember(self, ts, values: dict, status: dict) -> None:
        self.history.append({
            "time": ts.isoformat(), "values": values, "state": status["state"],
            "score": status.get("score"), "threshold": status.get("threshold"),
            "health": status.get("health"),
        })

    # --- alertes -------------------------------------------------------------------------
    def _on_event(self, out: dict) -> None:
        info = out["alert_info"]
        if out["event"] == "start":
            self.alerts.append({
                "id": len(self.alerts), "start": info["start"], "end": None,
                "severity": info["severity"], "top_sensors": info.get("top_sensors", []),
                "ack_by": None, "ack_at": None,
            })
            causes = ", ".join(f"{s['label']} {s['share']:.0%}" for s in info.get("top_sensors", []))
            print(f"[{self.id}] ⚠️  {out['time']}  ALERTE · capteurs en cause : {causes}", flush=True)
        elif self.alerts and self.alerts[-1]["end"] is None:
            self.alerts[-1].update(end=info["end"], severity=info["severity"])
            print(f"[{self.id}] ✅ {out['time']}  retour à la normale "
                  f"(gravité max x{info['severity']})", flush=True)
        self._save_alerts()

    def acknowledge(self, alert_id: int, by: str) -> dict:
        with self.lock:
            if not 0 <= alert_id < len(self.alerts):
                raise KeyError("alerte inconnue")
            name = re.sub(r"[^\w .'-]", "", by, flags=re.UNICODE).strip()[:60] or "technicien"
            self.alerts[alert_id].update(ack_by=name, ack_at=datetime.now().isoformat(timespec="seconds"))
            self._save_alerts()
            return self.alerts[alert_id]

    def retrain(self) -> None:
        """Après une réparation : réapprend le nouveau fonctionnement normal."""
        with self.lock:
            self.monitor = None
            self.buffer.clear()
            self.last = {"state": "apprentissage", "progress": f"0/{self.learn}"}
            print(f"[{self.id}] 🔄 réapprentissage demandé", flush=True)

    def _alerts_file(self) -> Path:
        return ALERTS_DIR / f"{self.id}.json"

    def _load_alerts(self) -> list[dict]:
        try:
            return json.loads(self._alerts_file().read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return []

    def _save_alerts(self) -> None:
        ALERTS_DIR.mkdir(parents=True, exist_ok=True)
        self._alerts_file().write_text(json.dumps(self.alerts, indent=1, ensure_ascii=False),
                                       encoding="utf-8")

    # --- lecture -------------------------------------------------------------------------
    def summary(self, with_alerts: bool = False) -> dict:
        with self.lock:
            age = None if self.last_seen is None else round(time.time() - self.last_seen, 1)
            online = age is not None and age <= OFFLINE_AFTER_S
            detector = self.monitor.detector if self.monitor else None
            open_alert = self.alerts[-1] if self.alerts and self.alerts[-1]["end"] is None else None
            out = {
                "machine": self.id,
                "state": self.last["state"] if online else "hors ligne",
                "online": online,
                "last_seen_s": age,
                "readings": self.count,
                "progress": self.last.get("progress"),
                "health": self.last.get("health"),
                "score": self.last.get("score"),
                "threshold": detector.threshold if detector else None,
                "attention": detector.threshold * ATTENTION_RATIO if detector else None,
                "sensitivity": detector.sensitivity if detector else self.sensitivity,
                "trained": detector.trained_info if detector else None,
                "sensors": list(detector.sensors) if detector else
                           (list(self.history[-1]["values"]) if self.history else []),
                "labels": SENSOR_LABELS,
                "last_values": self.history[-1]["values"] if self.history else {},
                "open_alert": open_alert,
                "unacknowledged": sum(1 for a in self.alerts if not a["ack_by"]),
                "alerts_total": len(self.alerts),
            }
            if with_alerts:
                out["alerts"] = list(reversed(self.alerts[-50:]))
            return out

    def recent(self, n: int) -> list[dict]:
        with self.lock:
            return list(self.history)[-n:]


class Gateway:
    def __init__(self, learn: int = 400, sensitivity: str = "equilibre", retrain: bool = False):
        self.learn, self.sensitivity, self.retrain = learn, sensitivity, retrain
        self.machines: dict[str, Machine] = {}
        self.lock = threading.Lock()

    def machine(self, machine_id: str, create: bool = False) -> Machine | None:
        with self.lock:
            if machine_id not in self.machines and create:
                self.machines[machine_id] = Machine(machine_id, self.learn, self.sensitivity, self.retrain)
            return self.machines.get(machine_id)


def make_handler(gateway: Gateway):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, payload, content_type="application/json; charset=utf-8") -> None:
            body = payload if isinstance(payload, bytes) else \
                json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json_body(self) -> dict:
            length = int(self.headers.get("Content-Length", 0))
            if length > 100_000:
                raise ValueError("message trop gros")
            return json.loads(self.rfile.read(length) or b"{}")

        def _route(self, path: str):
            for name, pattern in ROUTES.items():
                if m := pattern.match(path):
                    return name, m.groups()
            return None, ()

        def do_GET(self):
            url = urlparse(self.path)
            if url.path in ("/", "/index.html"):
                return self._send(200, DASHBOARD.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/machines":
                return self._send(200, {"machines": [m.summary() for m in list(gateway.machines.values())]})
            name, groups = self._route(url.path)
            machine = gateway.machine(groups[0]) if groups else None
            if machine is None:
                return self._send(404, {"error": "machine inconnue"})
            if name == "summary":
                return self._send(200, machine.summary(with_alerts=True))
            if name == "history":
                n = int(parse_qs(url.query).get("n", ["300"])[0])
                return self._send(200, {"points": machine.recent(max(1, min(n, HISTORY_SIZE)))})
            self._send(404, {"error": "introuvable"})

        def do_POST(self):
            name, groups = self._route(urlparse(self.path).path)
            try:
                if name == "readings":
                    data = self._json_body()
                    values = {k: float(v) if v is not None else None for k, v in data["values"].items()}
                    timestamp = data.get("timestamp") or datetime.now().isoformat()
                    machine = gateway.machine(groups[0], create=True)
                    return self._send(200, machine.receive(timestamp, values))
                machine = gateway.machine(groups[0]) if groups else None
                if machine is None:
                    return self._send(404, {"error": "machine inconnue"})
                if name == "ack":
                    return self._send(200, machine.acknowledge(int(groups[1]), str(self._json_body().get("by", ""))))
                if name == "retrain":
                    machine.retrain()
                    return self._send(200, {"ok": True})
                self._send(404, {"error": "introuvable"})
            except KeyError as exc:
                self._send(404 if name == "ack" else 400, {"error": f"requête invalide : {exc}"})
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                self._send(400, {"error": f"requête invalide : {exc}"})

        def log_message(self, *args):  # pas une ligne par requête : seules les alertes s'affichent
            pass

    return Handler


def serve(host: str, port: int, gateway: Gateway) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(gateway))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--learn", type=int, default=400, help="mesures d'apprentissage par nouvelle machine")
    parser.add_argument("--sensitivity", choices=SENSITIVITY, default="equilibre")
    parser.add_argument("--retrain", action="store_true", help="réapprendre même si un modèle existe")
    args = parser.parse_args()

    server = serve(args.host, args.port, Gateway(args.learn, args.sensitivity, args.retrain))
    print(f"Passerelle MaintenAI prête.\n  Tableau de bord : http://{args.host}:{args.port}\n"
          f"  Apprentissage : {args.learn} mesures · sensibilité : {args.sensitivity}\n"
          "  Ctrl+C pour arrêter.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nPasserelle arrêtée.")


if __name__ == "__main__":
    main()
