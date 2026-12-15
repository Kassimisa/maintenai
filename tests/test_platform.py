"""Régimes de marche, base de données, comptes et notifications."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np
import pandas as pd
import pytest

from maintenai import notify
from maintenai.anomaly.monitor import StreamMonitor, find_alerts, make_detector
from maintenai.auth import Accounts, AuthError, check_password, hash_password
from maintenai.simulator.pump import PumpSimulator
from maintenai.simulator.send import load_at, parse_modes
from maintenai.storage import Storage

CYCLE = parse_modes("1:40min,0.6:30min,0:20min")


def cycling(seed: int, hours: float, fault=None) -> pd.DataFrame:
    sim = PumpSimulator(seed=seed)
    if fault:
        sim.add_fault(*fault)
    n = int(hours * 3600)
    rows = []
    for i in range(n):
        sim.set_load(load_at(CYCLE, i))
        rows.append(sim.step())
    return pd.DataFrame(rows, index=pd.date_range("2026-01-01", periods=n, freq="s"))


@pytest.fixture(scope="module")
def trained():
    df = cycling(1, 7.5)
    return make_detector(df.iloc[:6 * 3600]), df


# --- régimes de marche -----------------------------------------------------------------------
def test_modes_and_stops_are_learned(trained):
    det, _ = trained
    names = [m["name"] for m in det.trained_info["modes"]]
    assert len(names) == 2 and "100" in names[0] and "65" in names[1]
    assert det.trained_info["stopped_rows"] > 3600  # 20 min d'arrêt par cycle reconnues
    # les températures mettent plus longtemps à se stabiliser après un démarrage à froid
    restart, down = (det.thermal.get((-1, 0)), det.thermal.get((0, 1)))
    assert restart and down and restart > down


def test_load_changes_and_stops_give_no_false_alert(trained):
    det, df = trained
    assert find_alerts(det, df, skip=6 * 3600) == []


def test_fault_at_reduced_load_is_detected_and_explained(trained):
    det, _ = trained
    at = 6 * 3600 + 50 * 60  # 10 min après le passage à 60 %
    df = cycling(2, 7.5, ("desequilibre", at, 600))
    alerts = find_alerts(det, df, skip=6 * 3600)
    assert len(alerts) == 1
    assert alerts[0]["top_sensors"][0]["sensor"].startswith("Accelerometer")


def test_live_score_matches_file_analysis(trained):
    det, df = trained
    mon = StreamMonitor(det)
    mon.prime(df.iloc[:6 * 3600])
    live = [mon.update(t, r) for t, r in zip(df.index[6 * 3600:], df.iloc[6 * 3600:].to_dict("records"))]
    batch = det.score(df)[6 * 3600:]
    assert np.allclose([s["score"] for s in live], batch.round(3), atol=1e-3)
    assert any(s["stopped"] for s in live) and any(not s["judged"] and not s["stopped"] for s in live)


def test_alert_stays_open_while_machine_is_stopped(trained):
    det, _ = trained
    df = cycling(3, 7.5, ("desequilibre", 6 * 3600 + 35 * 60, 40 * 60))  # panne qui couvre l'arrêt
    assert len(find_alerts(det, df, skip=6 * 3600)) == 1


def test_regime_changes_are_not_mistaken_for_a_frozen_sensor():
    # apprentissage court : les 2 régimes sont mélangés dans un seul « marche » ; avant le
    # correctif, le bruit normal du débit passait pour un capteur figé -> fausses alertes
    short = parse_modes("1:4min,0.6:3min,0:2min")
    sim = PumpSimulator(seed=5)
    rows = []
    for i in range(3600):
        sim.set_load(load_at(short, i + 330))
        rows.append(sim.step())
    df = pd.DataFrame(rows, index=pd.date_range("2026-01-01", periods=3600, freq="s"))
    det = make_detector(df.iloc[:720])
    judged = ~det.blind(df)  # à l'arrêt le débit est réellement plat, mais rien n'y est jugé
    stuck = det.frozen(df)[judged].iloc[720:]
    assert not stuck.any().any(), stuck.sum()[stuck.sum() > 0].to_dict()
    assert all(not a["frozen"] for a in find_alerts(det, df, skip=720))


def test_frozen_sensor_still_detected_on_a_cycling_machine(trained):
    det, df = trained
    part = df.iloc[6 * 3600: 6 * 3600 + 1200].copy()
    part.iloc[600:, part.columns.get_loc("Pressure")] = part["Pressure"].iloc[600]  # capteur bloqué
    stuck = det.frozen(part)["Pressure"]
    assert stuck.iloc[700:].all() and not stuck.iloc[:600].any()


def test_constant_machine_has_a_single_mode():
    sim = PumpSimulator(seed=4)
    df = pd.DataFrame([sim.step() for _ in range(1200)],
                      index=pd.date_range("2026-01-01", periods=1200, freq="s"))
    det = make_detector(df)
    assert len(det.modes) == 1 and not det.use_transients
    assert det.sensitivity == "equilibre"
    before = det.modes[0]["full"].threshold
    det.set_sensitivity("precis")
    assert det.modes[0]["full"].threshold > before


# --- base de données ---------------------------------------------------------------------------
def test_storage_round_trip(tmp_path):
    s = Storage(tmp_path / "db.sqlite", flush_s=0, keep_days=100000)
    a = s.save_alert("p1", {"start": "2026-01-01T00:00:00", "end": None, "severity": 2.0})
    a["end"] = "2026-01-01T00:05:00"
    s.save_alert("p1", a)
    assert s.alerts("p1") == [{**a}]
    s.add_reading("p1", "2026-01-01T00:00:00", {"Current": 2.4}, 0.1, 100.0, "normal")
    s.add_reading("p1", "2026-01-01T00:00:01", {"Current": 0.0}, 0.0, None, "arrêt")
    assert [r["state"] for r in s.readings("p1")] == ["normal", "arrêt"]
    stats = s.daily_stats("p1", "2025-12-31")
    assert stats[0]["n"] == 2 and stats[0]["stopped"] == 1
    s.set_machine_settings("p1", {"name": "Pompe"})
    assert s.machine_settings("p1")["name"] == "Pompe" and "p1" in s.known_machines()
    s.log("sara", "test", "détail")
    assert s.audit()[0]["action"] == "test"
    s.close()


# --- comptes -------------------------------------------------------------------------------------
def test_password_hash_is_salted_and_checked():
    h1, h2 = hash_password("secret-123"), hash_password("secret-123")
    assert h1 != h2 and "secret" not in h1
    assert check_password("secret-123", h1) and not check_password("autre", h1)


def test_accounts_rules(tmp_path):
    acc = Accounts(Storage(tmp_path / "db.sqlite", keep_days=100000))
    admin = acc.create("Admin", "Responsable", "motdepasse1", "admin")
    assert admin["username"] == "admin"
    with pytest.raises(AuthError):
        acc.create("admin", "Doublon", "motdepasse1", "admin")
    with pytest.raises(AuthError):
        acc.create("tech", "Tech", "court", "technicien")
    token, user = acc.login("admin", "motdepasse1")
    assert acc.user_for(token)["role"] == "admin" and acc.user_for("faux") is None
    with pytest.raises(AuthError):
        acc.delete(admin["id"], user)  # pas soi-même
    for _ in range(5):
        with pytest.raises(AuthError):
            acc.login("admin", "mauvais")
    with pytest.raises(AuthError, match="Trop d'essais"):
        acc.login("admin", "motdepasse1")  # bloqué après 5 échecs
    acc.set_password(admin["id"], "nouveau-mdp")
    assert acc.user_for(token) is None  # anciennes sessions fermées
    key = acc.device_key()
    assert acc.check_device(key) and not acc.check_device("x") and acc.new_device_key() != key


# --- notifications ---------------------------------------------------------------------------------
def test_notification_settings_hide_password_and_validate():
    cfg = notify.merge({}, {"email": {"enabled": True, "host": "smtp.test", "sender": "a@b.c",
                                      "recipients": "x@y.z; t@u.v", "password": "secret"}})
    assert cfg["email"]["recipients"] == ["x@y.z", "t@u.v"]
    shown = notify.public(cfg)
    assert shown["email"]["password"] == notify.SECRET_MASK
    assert notify.merge(cfg, shown)["email"]["password"] == "secret"  # masque = inchangé
    with pytest.raises(ValueError):
        notify.merge({}, {"webhook": {"enabled": True, "url": "ftp://x"}})


def test_webhook_is_sent_once_per_event():
    received = []

    class Hook(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Hook)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cfg = notify.merge({}, {"webhook": {"enabled": True, "url": f"http://127.0.0.1:{server.server_port}/h"}})
    n = notify.Notifier(lambda: cfg, log=lambda m: None)
    try:
        assert n.send_now(cfg, "alert", "p1", "Titre", "Texte") == {"webhook": "envoyé"}
        assert received[0]["machine"] == "p1" and received[0]["event"] == "alert"
        assert n.notify("alert", "p2", "A", "B") is True
        assert n.notify("alert", "p2", "A", "B") is False  # répétition dans les 10 min : ignorée
    finally:
        server.shutdown()
