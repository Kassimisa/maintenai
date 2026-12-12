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


def test_gateway_learns_then_alerts(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, "MACHINES_DIR", tmp_path / "models")
    monkeypatch.setattr(gateway, "ALERTS_DIR", tmp_path / "alerts")
    sim = PumpSimulator(seed=1)
    sim.add_fault("vanne", start=450, duration=120)
    machine = gateway.Machine("sim-01", learn=400, sensitivity="equilibre", retrain=True)
    t0 = datetime(2026, 1, 1)
    states, events = [], []
    for i in range(700):
        status = machine.receive(t0 + timedelta(seconds=i), sim.step())
        states.append(status["state"])
        events.append(status.get("event"))
    assert states[0] == "apprentissage" and states[399] == "entraîné"
    start = events.index("start")
    assert 450 <= start < 480  # alerte peu après le début de la panne
    assert (tmp_path / "alerts" / "sim-01.json").exists()
    assert (tmp_path / "models" / "sim-01.joblib").exists()

    summary = machine.summary(with_alerts=True)
    assert len(summary["alerts"]) == 1
    assert summary["alerts"][0]["end"] is not None  # alerte refermée après la panne
    assert summary["alerts"][0]["top_sensors"][0]["sensor"] == "Volume Flow RateRMS"  # le débit
    assert summary["health"] > 50                    # machine revenue à la normale
    assert machine.acknowledge(0, "Sara <script>")["ack_by"] == "Sara script"
    machine.retrain()
    assert machine.receive(t0 + timedelta(seconds=701), sim.step())["state"] == "apprentissage"


def test_gateway_http_api(tmp_path, monkeypatch):
    import threading

    import requests

    monkeypatch.setattr(monitor, "MACHINES_DIR", tmp_path / "models")
    monkeypatch.setattr(gateway, "ALERTS_DIR", tmp_path / "alerts")
    server = gateway.serve("127.0.0.1", 0, gateway.Gateway(learn=100, retrain=True))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert "MaintenAI" in requests.get(base + "/", timeout=5).text
        sim = PumpSimulator(seed=2)
        t0 = datetime(2026, 1, 1)
        for i in range(130):
            r = requests.post(f"{base}/api/machines/m1/readings", timeout=5,
                              json={"timestamp": (t0 + timedelta(seconds=i)).isoformat(), "values": sim.step()})
            assert r.status_code == 200
        machines = requests.get(base + "/api/machines", timeout=5).json()["machines"]
        assert machines[0]["machine"] == "m1" and machines[0]["state"] in ("normal", "attention", "alerte")
        assert machines[0]["health"] is not None
        assert len(requests.get(base + "/api/machines/m1/history?n=50", timeout=5).json()["points"]) == 50
        assert requests.get(base + "/api/machines/inconnue", timeout=5).status_code == 404
        bad = requests.post(f"{base}/api/machines/m1/readings", json={"oops": 1}, timeout=5)
        assert bad.status_code == 400
        assert requests.post(f"{base}/api/machines/m1/alerts/99/ack", json={"by": "x"}, timeout=5).status_code == 404
    finally:
        server.shutdown()
