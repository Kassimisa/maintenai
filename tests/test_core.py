import numpy as np
import pandas as pd
import pytest

from maintenai.anomaly import monitor
from maintenai.anomaly.features import add_rolling_features, sensor_of
from maintenai.anomaly.model import METHODS, SENSITIVITY, AnomalyDetector
from maintenai.anomaly.monitor import StreamMonitor, find_alerts, read_sensor_csv
from maintenai.anomaly.train import detection_events, false_alert_episodes
from maintenai.assistant.ingest import chunk_text
from maintenai.config import SENSORS


def make_signal(n: int, shift: float = 0.0, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2020-01-01", periods=n, freq="s")
    return pd.DataFrame(rng.normal(shift, 1.0, (n, len(SENSORS))), index=idx, columns=SENSORS)


def with_fault(n_normal=400, n_fault=60, n_after=200, sensor="Current", size=8.0) -> pd.DataFrame:
    df = make_signal(n_normal + n_fault + n_after, seed=3)
    df.iloc[n_normal:n_normal + n_fault, SENSORS.index(sensor)] += size
    return df


# --- variables ---------------------------------------------------------------------------
def test_rolling_features_shape():
    feats = add_rolling_features(make_signal(50), window=5)
    assert feats.shape == (50, 5 * len(SENSORS))  # brut + 2 échelles x (moyenne, écart-type)
    assert not feats.isna().any().any()


def test_sensor_of():
    assert sensor_of("Current_std_long", SENSORS) == "Current"
    assert sensor_of("Volume Flow RateRMS_mean", SENSORS) == "Volume Flow RateRMS"
    assert sensor_of("Pressure", SENSORS) == "Pressure"


# --- détecteur ---------------------------------------------------------------------------
@pytest.mark.parametrize("method", METHODS)
def test_detector_flags_shifted_data(method):
    model = AnomalyDetector(method=method, window=5).fit(make_signal(500))
    normal_rate = model.predict(make_signal(300, seed=1)).mean()
    shifted_rate = model.predict(make_signal(300, shift=6.0, seed=2)).mean()
    assert normal_rate < 0.1
    assert shifted_rate > 0.9


def test_sensitivity_orders_thresholds():
    normal = make_signal(500)
    thresholds = [AnomalyDetector(sensitivity=s).fit(normal).threshold for s in SENSITIVITY]
    assert thresholds == sorted(thresholds)


@pytest.mark.parametrize("kwargs", [{"method": "magic"}, {"sensitivity": "maximum"}])
def test_bad_settings_rejected(kwargs):
    with pytest.raises(ValueError):
        AnomalyDetector(**kwargs)


def test_missing_sensor_rejected():
    model = AnomalyDetector().fit(make_signal(400))
    with pytest.raises(ValueError, match="Current"):
        model.predict(make_signal(100).drop(columns="Current"))


def test_too_little_training_data():
    with pytest.raises(ValueError):
        AnomalyDetector().fit(make_signal(30))
    with pytest.warns(UserWarning):
        AnomalyDetector().fit(make_signal(100))


def test_missing_values_are_filled():
    df = make_signal(400)
    df.iloc[50:55, 0] = np.nan
    model = AnomalyDetector().fit(df)
    assert np.isfinite(model.score(df)).all()


def test_contributions_point_to_faulty_sensor():
    df = with_fault(sensor="Pressure")
    model = AnomalyDetector().fit(df.iloc[:400])
    shares = model.contributions(df).iloc[410:460].mean()
    assert shares.idxmax() == "Pressure"
    assert np.allclose(model.contributions(df).sum(axis=1), 1.0)


def test_health_scale():
    model = AnomalyDetector().fit(make_signal(400))
    t = model.threshold
    assert model.health(0) == 100 and model.health(0.5 * t) == 100
    assert model.health(0.75 * t) == pytest.approx(50)  # seuil d'attention
    assert model.health(t) == 0 and model.health(3 * t) == 0


def test_save_and_load(tmp_path):
    model = AnomalyDetector().fit(make_signal(400))
    model.save(tmp_path / "m.joblib")
    loaded = AnomalyDetector.load(tmp_path / "m.joblib")
    df = make_signal(100, seed=5)
    assert np.allclose(model.score(df), loaded.score(df))


# --- surveillance ------------------------------------------------------------------------
def test_find_alerts_locates_fault():
    df = with_fault(sensor="Current")
    model = AnomalyDetector().fit(df.iloc[:400])
    alerts = find_alerts(model, df, skip=400)
    assert len(alerts) == 1
    assert pd.Timestamp(alerts[0]["start"]) - df.index[400] < pd.Timedelta(seconds=15)
    assert alerts[0]["top_sensors"][0]["sensor"] == "Current"


def test_frozen_sensor_is_detected_and_blamed():
    df = make_signal(700, seed=4)
    df.iloc[450:600, SENSORS.index("Pressure")] = 0.12  # capteur bloqué sur une valeur normale
    model = AnomalyDetector().fit(df.iloc[:400])
    alerts = find_alerts(model, df, skip=400)
    assert len(alerts) == 1 and alerts[0]["frozen"] == ["Pressure"]
    assert alerts[0]["top_sensors"][0]["sensor"] == "Pressure"
    assert pd.Timestamp(alerts[0]["start"]) - df.index[450] < pd.Timedelta(seconds=45)


def test_hysteresis_keeps_one_alert_while_score_hovers():
    thr = 1.0
    # passe au-dessus du seuil, redescend dans la zone d'attention (0.8), remonte, puis vraie accalmie
    scores = np.r_[np.zeros(10), [1.2] * 5, [0.8] * 50, [1.3] * 5, [0.1] * 40]
    assert monitor.alert_episodes(scores, thr, merge_gap=30) == [(10, 69)]
    # sans hystérésis (relâchement au seuil lui-même) : deux alertes
    assert len(monitor.alert_episodes(scores, thr, merge_gap=30, release=1.0)) == 2


def test_same_problem_reappearing_is_grouped():
    top = [{"sensor": "Current", "label": "", "share": 0.9}]
    other = [{"sensor": "Pressure", "label": "", "share": 0.9}]
    base = {"severity": 2.0, "frozen": [], "duration_s": 60}
    alerts = [
        {**base, "start": "2026-01-01 00:00", "end": "2026-01-01 01:00", "top_sensors": top},
        {**base, "start": "2026-01-02 00:00", "end": "2026-01-02 01:00", "top_sensors": top, "severity": 3.0},
        {**base, "start": "2026-01-02 02:00", "end": "2026-01-02 03:00", "top_sensors": other},
        {**base, "start": "2026-01-09 00:00", "end": "2026-01-09 01:00", "top_sensors": other},
    ]
    grouped = monitor.group_alerts(alerts)
    assert [a["occurrences"] for a in grouped] == [2, 1, 1]  # 3 jours plus tard : nouveau problème
    assert grouped[0]["severity"] == 3.0 and grouped[0]["end"] == "2026-01-02 01:00"
    assert not monitor.same_problem({**alerts[0], "repaired": True}, top, 3600)


def test_stream_matches_batch():
    df = with_fault()
    model = AnomalyDetector().fit(df.iloc[:400])
    mon = StreamMonitor(model)
    stream = [mon.update(t, r.to_dict())["score"] for t, r in df.iterrows()]
    assert np.allclose(stream, np.round(model.score(df), 3), atol=1e-3)


def test_stream_opens_and_closes_alert():
    df = with_fault()
    model = AnomalyDetector().fit(df.iloc[:400])
    mon = StreamMonitor(model, merge_gap=30)
    events = [mon.update(t, r.to_dict())["event"] for t, r in df.iterrows()]
    assert events.count("start") == 1 and events.count("end") == 1


def test_train_and_check_machine(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, "MACHINES_DIR", tmp_path)
    df = with_fault().drop(columns=["Voltage"])
    csv = tmp_path / "mesures.csv"
    df.iloc[:400].rename_axis("timestamp").to_csv(csv)
    read = read_sensor_csv(csv)
    assert len(read) == 400 and "Voltage" not in read.columns
    det = monitor.train_machine("pompe-01", read)
    assert "Voltage" not in det.sensors
    assert monitor.load_machine("pompe-01").threshold == det.threshold
    with pytest.raises(ValueError):
        monitor.model_path("../piratage")


# --- évaluation --------------------------------------------------------------------------
def test_detection_events_delay_and_miss():
    y_true = np.array([0, 1, 1, 1, 0, 0, 1, 1, 0])
    y_pred = np.array([0, 0, 1, 1, 0, 0, 0, 0, 0])
    assert detection_events(y_true, y_pred) == [1.0, None]


def test_false_alert_episodes_ignore_recovery():
    y_true = np.array([0] * 5 + [1] * 5 + [0] * 300)
    y_pred = np.zeros_like(y_true)
    y_pred[12:20] = 1    # juste après la panne : retour à la normale, toléré
    y_pred[250:260] = 1  # loin de toute panne : vraie fausse alerte
    assert false_alert_episodes(y_true, y_pred, grace=120) == 1


# --- assistant ---------------------------------------------------------------------------
def test_chunk_text_overlap_and_coverage():
    text = "mot " * 1000
    chunks = chunk_text(text, max_chars=300, overlap=50)
    assert all(len(c) <= 300 for c in chunks)
    assert chunks[-1].endswith("mot")
    assert chunk_text("   ") == []
