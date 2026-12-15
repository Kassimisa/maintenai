import numpy as np
import pandas as pd
import pytest

from maintenai.anomaly.forecast import Forecaster, describe, resolve_limits
from maintenai.simulator.pump import PumpSimulator
from maintenai.simulator.send import parse_fault, parse_time

BASE = {"Vib": 1.0, "Flow": 100.0}
SPREAD = {"Vib": 0.05, "Flow": 1.0}
LIMITS = {"Vib": (None, 2.0), "Flow": (80.0, None)}


def feed(fc, hours, vib=lambda h: 1.0, flow=lambda h: 100.0, seed=0, per_hour=6):
    rng = np.random.default_rng(seed)
    t0 = pd.Timestamp("2026-01-01")
    for h in range(hours):
        for k in range(per_hour):
            ts = t0 + pd.Timedelta(minutes=h * 60 + k * 60 // per_hour)
            fc.update(ts, {"Vib": vib(h) + rng.normal(0, 0.05), "Flow": flow(h) + rng.normal(0, 1)})
    return fc


def test_waits_for_enough_history():
    fc = feed(Forecaster(BASE, SPREAD, LIMITS), 5)
    assert fc.predict()["status"] == "collecte"


def test_healthy_machine_gets_no_failure_date():
    fc = feed(Forecaster(BASE, SPREAD, LIMITS), 24 * 10)
    assert fc.predict()["status"] == "stable"


def test_linear_drift_predicts_time_to_limit():
    # vibration +0.1 par jour depuis 5 jours : 1.5 aujourd'hui, limite 2.0 -> ~5 jours restants
    fc = feed(Forecaster(BASE, SPREAD, LIMITS), 24 * 5, vib=lambda h: 1.0 + 0.1 * h / 24)
    p = fc.predict()
    assert p["status"] == "degradation" and p["sensor"] == "Vib"
    assert 4.0 < p["eta_days"] < 6.0
    assert p["eta_low_days"] <= p["eta_days"] <= (p["eta_high_days"] or np.inf)
    assert p["series"] and p["projection"]
    assert "Panne probable" in describe(p)


def test_low_limit_and_limit_reached():
    fc = feed(Forecaster(BASE, SPREAD, LIMITS), 24 * 4, flow=lambda h: 100 - 6 * h / 24)
    assert fc.predict()["sensor"] == "Flow"
    fc = feed(Forecaster(BASE, SPREAD, LIMITS), 24 * 6, flow=lambda h: 100 - 6 * h / 24)
    assert fc.predict()["status"] == "limite"


def test_history_survives_restart():
    fc = feed(Forecaster(BASE, SPREAD, LIMITS), 30)
    again = Forecaster(BASE, SPREAD, LIMITS).load_dict(fc.to_dict())
    assert again.buckets == fc.buckets


def test_learned_limits_for_unknown_sensor():
    lim = resolve_limits({"X": 10.0}, {"X": 0.5}, limits={})
    assert lim["X"] == (6.0, 14.0)


def test_simulated_wear_reaches_failure():
    sim = PumpSimulator(seed=1)
    sim.add_fault("roulement", 10, 100)
    for _ in range(109):
        sim.step()
    assert not sim.failed()
    sim.step()
    assert sim.failed()


@pytest.mark.parametrize("text, seconds", [("90", 90), ("15min", 900), ("6h", 21600), ("20j", 1728000)])
def test_parse_time(text, seconds):
    assert parse_time(text) == seconds


def test_parse_fault_with_days():
    assert parse_fault("roulement@2j:20j") == ("roulement", 172800, 1728000)
