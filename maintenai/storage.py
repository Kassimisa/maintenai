"""Base de données de la passerelle (SQLite : un seul fichier, rien à installer).

Contenu : comptes et sessions, réglages (généraux et par machine), alertes, prévisions,
mesures (avec score et état), interventions (diagnostics guidés) et journal des actions (qui a acquitté, réappris, modifié…).

Les mesures arrivent à 1 par seconde et par machine : elles sont écrites par paquets
(toutes les `flush_s` secondes) et effacées au-delà de `keep_days` jours.
"""
import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from maintenai.config import DATA_DIR

DB_PATH = DATA_DIR / "maintenai.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'technicien')),
    pw_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS machine_settings (machine TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    machine TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS alerts_machine ON alerts(machine, id);
CREATE TABLE IF NOT EXISTS forecasts (machine TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS readings (
    machine TEXT NOT NULL,
    ts TEXT NOT NULL,
    vals TEXT NOT NULL,
    score REAL,
    health REAL,
    state TEXT
);
CREATE INDEX IF NOT EXISTS readings_machine_ts ON readings(machine, ts);
CREATE TABLE IF NOT EXISTS interventions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    machine TEXT,
    closed_at REAL NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS interventions_machine ON interventions(machine, id);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    user TEXT,
    action TEXT NOT NULL,
    detail TEXT
);
"""


class Storage:
    def __init__(self, path: Path | str = DB_PATH, keep_days: int = 90, flush_s: float = 5.0):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.keep_days, self.flush_s = keep_days, flush_s
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        self._pending: list[tuple] = []
        self._last_flush = time.monotonic()
        self._last_purge = 0.0

    def close(self) -> None:
        with self.lock:
            self.flush()
            self.db.close()

    def _q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def _x(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self.lock:
            return self.db.execute(sql, args)

    # --- réglages ------------------------------------------------------------------------
    def get_setting(self, key: str, default=None):
        rows = self._q("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set_setting(self, key: str, value) -> None:
        self._x("INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value)))

    def machine_settings(self, machine: str) -> dict:
        rows = self._q("SELECT value FROM machine_settings WHERE machine = ?", (machine,))
        return json.loads(rows[0]["value"]) if rows else {}

    def set_machine_settings(self, machine: str, value: dict) -> None:
        self._x("INSERT INTO machine_settings(machine, value) VALUES (?, ?) "
                "ON CONFLICT(machine) DO UPDATE SET value = excluded.value", (machine, json.dumps(value)))

    def known_machines(self) -> list[str]:
        rows = self._q("SELECT machine FROM machine_settings UNION SELECT DISTINCT machine FROM alerts "
                       "UNION SELECT machine FROM forecasts ORDER BY 1")
        return [r[0] for r in rows]

    # --- alertes -------------------------------------------------------------------------
    def alerts(self, machine: str, limit: int = 200) -> list[dict]:
        rows = self._q("SELECT id, data FROM alerts WHERE machine = ? ORDER BY id DESC LIMIT ?", (machine, limit))
        return [{**json.loads(r["data"]), "id": r["id"]} for r in reversed(rows)]

    def save_alert(self, machine: str, alert: dict) -> dict:
        data = json.dumps({k: v for k, v in alert.items() if k != "id"}, ensure_ascii=False)
        if alert.get("id") is None:
            alert["id"] = self._x("INSERT INTO alerts(machine, data) VALUES (?, ?)", (machine, data)).lastrowid
        else:
            self._x("UPDATE alerts SET data = ? WHERE id = ? AND machine = ?", (data, alert["id"], machine))
        return alert

    def all_alerts(self, since: str | None = None) -> list[dict]:
        rows = self._q("SELECT id, machine, data FROM alerts ORDER BY id")
        out = [{**json.loads(r["data"]), "id": r["id"], "machine": r["machine"]} for r in rows]
        return [a for a in out if not since or a["start"] >= since]

    # --- prévision -----------------------------------------------------------------------
    def forecast(self, machine: str) -> dict | None:
        rows = self._q("SELECT data FROM forecasts WHERE machine = ?", (machine,))
        return json.loads(rows[0]["data"]) if rows else None

    def save_forecast(self, machine: str, data: dict | None) -> None:
        if data is None:
            self._x("DELETE FROM forecasts WHERE machine = ?", (machine,))
        else:
            self._x("INSERT INTO forecasts(machine, data) VALUES (?, ?) "
                    "ON CONFLICT(machine) DO UPDATE SET data = excluded.data", (machine, json.dumps(data)))

    # --- mesures -------------------------------------------------------------------------
    def add_reading(self, machine: str, ts: str, values: dict, score, health, state: str) -> None:
        with self.lock:
            self._pending.append((machine, ts, json.dumps(values), score, health, state))
            if time.monotonic() - self._last_flush >= self.flush_s:
                self.flush()

    def flush(self) -> None:
        with self.lock:
            if self._pending:
                self.db.execute("BEGIN")
                self.db.executemany("INSERT INTO readings VALUES (?, ?, ?, ?, ?, ?)", self._pending)
                self.db.execute("COMMIT")
                self._pending.clear()
            self._last_flush = time.monotonic()
            if time.monotonic() - self._last_purge > 3600:  # ménage une fois par heure
                self._last_purge = time.monotonic()
                limit = (datetime.now() - timedelta(days=self.keep_days)).isoformat()
                self.db.execute("DELETE FROM readings WHERE ts < ?", (limit,))

    def readings(self, machine: str, start: str | None = None, end: str | None = None,
                 limit: int = 20000) -> list[dict]:
        self.flush()
        rows = self._q("SELECT ts, vals, score, health, state FROM readings WHERE machine = ? "
                       "AND ts >= ? AND ts <= ? ORDER BY ts LIMIT ?",
                       (machine, start or "", end or "9999", limit))
        return [{"time": r["ts"], "values": json.loads(r["vals"]), "score": r["score"],
                 "health": r["health"], "state": r["state"]} for r in rows]

    def daily_stats(self, machine: str, since: str) -> list[dict]:
        """Par jour : mesures, temps en marche / à l'arrêt / en alerte (1 mesure ≈ 1 s)."""
        self.flush()
        rows = self._q(
            "SELECT substr(ts, 1, 10) AS day, COUNT(*) AS n, "
            "SUM(state = 'arrêt') AS stopped, SUM(state = 'alerte') AS alert, "
            "SUM(state = 'attention') AS attention, AVG(CASE WHEN state IN ('normal', 'attention', 'alerte') THEN health END) AS health, "
            "SUM(state IN ('normal', 'attention', 'alerte') AND health IS NOT NULL) AS judged "
            "FROM readings WHERE machine = ? AND ts >= ? GROUP BY day ORDER BY day", (machine, since))
        return [dict(r) for r in rows]

    # --- interventions (diagnostics guidés clôturés) ------------------------------------
    def add_intervention(self, data: dict) -> dict:
        data = dict(data)
        data["id"] = self._x("INSERT INTO interventions(machine, closed_at, data) VALUES (?, ?, ?)",
                             (data.get("machine"), data["closed_at"], json.dumps(data, ensure_ascii=False))).lastrowid
        return data

    def interventions(self, machine: str | None = None, limit: int = 100) -> list[dict]:
        if machine:
            rows = self._q("SELECT id, data FROM interventions WHERE machine = ? ORDER BY id DESC LIMIT ?",
                           (machine, limit))
        else:
            rows = self._q("SELECT id, data FROM interventions ORDER BY id DESC LIMIT ?", (limit,))
        return [{**json.loads(r["data"]), "id": r["id"]} for r in rows]

    # --- journal -------------------------------------------------------------------------
    def log(self, user: str | None, action: str, detail: str = "") -> None:
        self._x("INSERT INTO audit(at, user, action, detail) VALUES (?, ?, ?, ?)",
                (datetime.now().isoformat(timespec="seconds"), user, action, detail))

    def audit(self, limit: int = 200) -> list[dict]:
        return [dict(r) for r in self._q("SELECT at, user, action, detail FROM audit ORDER BY id DESC LIMIT ?",
                                         (limit,))]
