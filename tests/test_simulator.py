from datetime import datetime, timedelta

import numpy as np
import pytest

from maintenai import gateway
from maintenai.anomaly import monitor
from maintenai.simulator.pump import NORMAL, PumpSimulator


def run(sim: PumpSimulator, n: int) -> list[dict]:
    return [sim.step() for _ in range(n)]


def test_normal_values_match_real_pump():
    rows = run(PumpSimulator(seed=0), 3000)
    for sensor, (mean, std, _) in NORMAL.items():
        values = np.array([r[sensor] for r in rows])
        assert abs(values.mean() - mean) < std  # proche du vrai fonctionnement normal


def test_valve_fault_lowers_flow_then_recovers():
    sim = PumpSimulator(seed=0)
    sim.add_fault("vanne", start=100, duration=100)
    rows = run(sim, 300)
    flow = np.array([r["Volume Flow RateRMS"] for r in rows])
    assert flow[150:180].mean() < flow[:90].mean() - 20
    assert abs(flow[260:].mean() - flow[:90].mean()) < 5


def test_unknown_fault_rejected():
    with pytest.raises(ValueError):
        PumpSimulator().add_fault("explosion", 0, 10)


@pytest.fixture
def gw(tmp_path, monkeypatch):
    from maintenai.storage import Storage

    monkeypatch.setattr(monitor, "MACHINES_DIR", tmp_path / "models")
    monkeypatch.setattr(gateway, "LEGACY_ALERTS_DIR", tmp_path / "alerts")
    monkeypatch.setattr(gateway, "DEVICE_KEY_FILE", tmp_path / "device_key.txt")
    g = gateway.Gateway(learn=400, retrain=True, storage=Storage(tmp_path / "db.sqlite", keep_days=100000))
    yield g
    g._stop.set()
    g.storage.close()


def test_gateway_learns_then_alerts(gw, tmp_path):
    sim = PumpSimulator(seed=1)
    sim.add_fault("vanne", start=450, duration=120)
    machine = gw.machine("sim-01", create=True)
    t0 = datetime(2026, 1, 1)
    states, events = [], []
    for i in range(700):
        status = machine.receive(t0 + timedelta(seconds=i), sim.step())
        states.append(status["state"])
        events.append(status.get("event"))
    assert states[0] == "apprentissage" and states[399] == "entraîné"
    start = events.index("start")
    assert 450 <= start < 480  # alerte peu après le début de la panne
    assert (tmp_path / "models" / "sim-01.joblib").exists()

    summary = machine.summary(with_alerts=True)
    assert len(summary["alerts"]) == 1
    alert = summary["alerts"][0]
    assert alert["end"] is not None  # alerte refermée après la panne
    assert alert["top_sensors"][0]["sensor"] == "Volume Flow RateRMS"  # le débit
    assert summary["health"] > 50                    # machine revenue à la normale
    user = {"id": 1, "username": "sara", "name": "Sara K"}
    assert machine.acknowledge(alert["id"], user)["ack_by"] == "Sara K"
    assert gw.storage.alerts("sim-01")[0]["ack_by"] == "Sara K"  # enregistré en base
    machine.retrain(user)
    assert machine.receive(t0 + timedelta(seconds=701), sim.step())["state"] == "apprentissage"
    assert gw.storage.readings("sim-01")  # mesures conservées


def test_gateway_http_api(gw):
    import threading

    import requests

    gw.learn = 150
    key = gw.accounts.device_key()
    server = gateway.serve("127.0.0.1", 0, gw)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    s = requests.Session()
    try:
        assert "MaintenAI" in s.get(base + "/", timeout=5).text
        me = s.get(base + "/api/auth/me", timeout=5)
        assert me.status_code == 401 and me.json()["setup_needed"]
        assert s.get(base + "/api/machines", timeout=5).status_code == 401  # connexion obligatoire
        r = s.post(base + "/api/auth/setup", timeout=5,
                   json={"username": "admin", "name": "Responsable", "password": "motdepasse-solide"})
        assert r.status_code == 200 and r.json()["user"]["role"] == "admin"
        assert s.post(base + "/api/auth/setup", json={}, timeout=5).status_code == 409  # une seule fois

        sim = PumpSimulator(seed=2)
        t0 = datetime(2026, 1, 1)
        body = lambda i: {"timestamp": (t0 + timedelta(seconds=i)).isoformat(), "values": sim.step()}  # noqa: E731
        assert requests.post(f"{base}/api/machines/m1/readings", json=body(0), timeout=5).status_code == 401
        for i in range(1, 181):
            r = requests.post(f"{base}/api/machines/m1/readings", timeout=5, json=body(i),
                              headers={"X-Device-Key": key})
            assert r.status_code == 200
        machines = s.get(base + "/api/machines", timeout=5).json()["machines"]
        assert machines[0]["machine"] == "m1" and machines[0]["state"] in ("normal", "attention", "alerte")
        assert machines[0]["health"] is not None
        assert len(s.get(base + "/api/machines/m1/history?n=50", timeout=5).json()["points"]) == 50
        assert s.get(base + "/api/machines/inconnue", timeout=5).status_code == 404
        bad = requests.post(f"{base}/api/machines/m1/readings", json={"oops": 1}, timeout=5,
                            headers={"X-Device-Key": key})
        assert bad.status_code == 400
        assert s.post(f"{base}/api/machines/m1/alerts/99/ack", json={}, timeout=5).status_code == 404

        # réglages de la machine (admin)
        r = s.post(f"{base}/api/machines/m1/settings", timeout=5,
                   json={"name": "Pompe P101", "sensitivity": "precis", "limits": {"Current": [None, 3.5]}})
        assert r.status_code == 200 and r.json()["effective_limits"]["Current"] == [None, 3.5]
        assert s.get(f"{base}/api/machines/m1", timeout=5).json()["sensitivity"] == "precis"

        # compte technicien : peut consulter, pas régler
        assert s.post(base + "/api/users", timeout=5, json={"username": "tech1", "name": "Technicien",
                      "password": "motdepasse-tech", "role": "technicien"}).status_code == 200
        t = requests.Session()
        assert t.post(base + "/api/auth/login", json={"username": "tech1", "password": "faux"},
                      timeout=5).status_code == 401
        assert t.post(base + "/api/auth/login", json={"username": "tech1", "password": "motdepasse-tech"},
                      timeout=5).status_code == 200
        assert t.get(base + "/api/machines", timeout=5).status_code == 200
        assert t.post(f"{base}/api/machines/m1/retrain", json={}, timeout=5).status_code == 403
        assert t.get(base + "/api/users", timeout=5).status_code == 403
        # formulaire venu d'un autre site (pas du JSON) : refusé
        assert t.post(f"{base}/api/machines/m1/alerts/1/ack", data="x=1", timeout=5,
                      headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 415
        report = s.get(base + "/api/report?days=7", timeout=5).json()
        assert report["machines"][0]["machine"] == "m1"
        assert any(a["action"] == "réglages" for a in s.get(base + "/api/audit", timeout=5).json()["audit"])
        assert t.post(base + "/api/auth/logout", json={}, timeout=5).status_code == 200
        assert t.get(base + "/api/machines", timeout=5).status_code == 401
    finally:
        server.shutdown()
