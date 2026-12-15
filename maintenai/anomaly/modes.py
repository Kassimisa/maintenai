"""Machines à plusieurs régimes de marche : arrêts, charge réduite, charge nominale…

Problème : une pompe qui passe de 100 % à 60 % de charge, ou qui s'arrête la nuit, change
complètement de « normal ». Un modèle unique y voit une anomalie à chaque changement.

Solution (`ModeDetector`) :
1. reconnaître le régime à partir des capteurs qui suivent la charge (débit, courant…) :
   ARRÊT si tous sont presque à zéro, sinon le régime appris le plus proche ;
2. apprendre un modèle de « normal » PAR régime ;
3. après un changement de régime, laisser la machine se stabiliser :
   - pendant `settle_s` secondes : pas de jugement (démarrage, changement de consigne) ;
   - jusqu'à `thermal_settle_s` : jugement sans les capteurs lents (températures), qui mettent
     plusieurs minutes à rejoindre leur nouvelle valeur ;
   - ensuite : jugement complet ;
4. pendant un arrêt ou une stabilisation, une alerte en cours reste en l'état (elle ne se
   « referme » pas juste parce que la machine a été arrêtée).

Limite connue : une panne qui imite exactement un autre régime (ex. vanne fermée qui ressemble
à une charge réduite) est d'abord prise pour ce régime ; elle est détectée ensuite par les
autres capteurs (pression…). Si la machine fournit sa consigne (vitesse, charge), il vaut
mieux l'utiliser comme capteur de régime (`load_sensors`).
"""
import warnings
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans

from maintenai.anomaly.model import MIN_TRAIN_ROWS, SENSITIVITY, AnomalyDetector, frozen_mask, short_noise
from maintenai.config import LOAD_SENSORS, SLOW_SENSORS

STOP_RATIO = 0.2        # arrêt : chaque capteur de charge < 20 % de son niveau en marche
SIGNATURE_S = 30        # médiane glissante (mesures) pour reconnaître le régime sans à-coups
MAX_MODES = 4
MIN_MODE_GAP = 0.08     # deux régimes diffèrent d'au moins 8 % de charge…
MIN_SEPARATION = 4.0    # … et sont nettement séparés (critère de bimodalité d'Ashman)
MIN_MODE_SHARE = 0.03   # un régime représente au moins 3 % du temps de marche
MIN_MODE_ROWS = 300     # mesures stables nécessaires pour apprendre un régime
# Transitoire (changement de charge en cours) : la moyenne des 3 dernières mesures d'un capteur
# de charge s'écarte de sa médiane récente de plus de 5 % ou de 5 fois son bruit habituel.
# Chaque transitoire relance la stabilisation : on ne juge pas une machine qui change de régime.
TRANSIENT_GAP = 0.05
TRANSIENT_NOISE = 5.0
MAX_LOAD_NOISE = 0.2      # bruit relatif max d'un capteur de charge (médiane des écarts)
THERMAL_BAND = 2.5       # températures « stabilisées » : à ± 2,5 écarts-types de leur niveau
MAX_THERMAL_S = 45 * 60

STOPPED, UNLEARNED = -1, -2  # étiquettes spéciales


@dataclass
class ModeDetector:
    """Détecteur d'anomalies qui tient compte des régimes de marche et des arrêts.

    Même interface que AnomalyDetector (score, threshold, contributions…). Le score est
    exprimé en multiple du seuil du régime en cours : seuil = 1.
    """

    sensitivity: str = "equilibre"
    sensors: Sequence[str] = ()
    load_sensors: Sequence[str] | None = None
    settle_s: float = 60
    thermal_settle_s: float = 20 * 60
    window: int = 10
    long_factor: int = 3
    smooth: int = 15
    threshold: float = field(default=1.0, init=False)
    levels: dict = field(default_factory=dict, init=False)     # niveau « en marche » par capteur de charge
    centers: np.ndarray | None = field(default=None, init=False)
    modes: list = field(default_factory=list, init=False)
    trained_info: dict = field(default_factory=dict, init=False)
    sensor_std: dict = field(default_factory=dict, init=False)    # régime de référence (prévision)
    sensor_mean: dict = field(default_factory=dict, init=False)
    running_std: dict = field(default_factory=dict, init=False)   # toute la marche (anciens modèles)
    short_noise: dict = field(default_factory=dict, init=False)   # bruit sur 30 s en marche (capteur figé)
    noise: dict = field(default_factory=dict, init=False)         # bruit habituel (transitoires)
    use_transients: bool = field(default=False, init=False)       # machine à plusieurs régimes / arrêts
    thermal: dict = field(default_factory=dict, init=False)       # (avant, après) -> s de stabilisation

    def __post_init__(self) -> None:
        if self.sensitivity not in SENSITIVITY:
            raise ValueError(f"Sensibilité inconnue : {self.sensitivity!r}. Choix : {', '.join(SENSITIVITY)}")
        self.sensors = tuple(self.sensors)

    # --- outils --------------------------------------------------------------------------
    @property
    def history_needed(self) -> int:
        return max(self.window * max(self.long_factor, 1), SIGNATURE_S)

    @property
    def settle_rows(self) -> int:
        """Mesures minimales après un changement : fenêtres + lissage remplis dans le régime."""
        return self.window * max(self.long_factor, 1) + self.smooth

    @property
    def slow(self) -> list[str]:
        return [s for s in SLOW_SENSORS if s in self.sensors]

    @property
    def load(self) -> list[str]:
        wanted = LOAD_SENSORS if self.load_sensors is None else self.load_sensors
        return [s for s in wanted if s in self.sensors]

    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        return AnomalyDetector(sensors=self.sensors).prepare(df)

    def _check_fitted(self) -> None:
        if not self.modes:
            raise RuntimeError("Le modèle n'est pas entraîné : appelez fit() d'abord.")

    def signature(self, x: pd.DataFrame) -> pd.DataFrame:
        """Charge relative (1 = niveau habituel en marche) de chaque capteur de charge."""
        load = list(self.levels)
        return x[load].rolling(SIGNATURE_S, min_periods=1).median() / pd.Series(self.levels)

    def _assign(self, sig: np.ndarray) -> np.ndarray:
        if self.centers is None or not len(sig):
            return np.zeros(len(sig), int)
        stopped = (sig < STOP_RATIO).all(axis=1)
        d = ((sig[:, None, :] - self.centers[None, :, :]) ** 2).sum(axis=2)
        return np.where(stopped, STOPPED, d.argmin(axis=1))

    def labels(self, df: pd.DataFrame) -> np.ndarray:
        return self.labels_and_transients(df)[0]

    def _gap(self, x: pd.DataFrame, sig: pd.DataFrame) -> pd.DataFrame:
        """Écart entre la charge instantanée et la médiane récente."""
        return (x[list(self.levels)] / pd.Series(self.levels) - sig).abs()

    def labels_and_transients(self, df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        if not self.levels:
            return np.zeros(len(df), int), np.zeros(len(df), bool)
        x = self.prepare(df)
        sig = self.signature(x)
        labels = self._assign(sig.to_numpy())
        if not self.use_transients:
            return labels, np.zeros(len(df), bool)
        limit = pd.Series({s: max(TRANSIENT_GAP, TRANSIENT_NOISE * self.noise.get(s, 0)) for s in self.levels})
        return labels, (self._gap(x, sig) > limit).any(axis=1).to_numpy()

    @staticmethod
    def _since(change: np.ndarray, t: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Pour chaque mesure : secondes, mesures écoulées depuis le dernier `change`, et sa position."""
        pos = np.arange(len(change))
        last = np.maximum.accumulate(np.where(change, pos, -1))
        rows = np.where(last < 0, 10 ** 9, pos - last)
        secs = np.where(last < 0, 1e12, t - t[np.maximum(last, 0)]) if len(t) else np.array([])
        return secs, rows, last

    def _timeline(self, labels: np.ndarray, transients: np.ndarray, index: pd.Index) -> pd.DataFrame:
        """Âges utiles à chaque mesure. Le début du flux n'est PAS un changement (régime établi).
        - mécanique : depuis le dernier changement de régime OU transitoire ;
        - thermique : depuis le dernier changement de régime, avec le régime d'avant."""
        n = len(labels)
        t = pd.DatetimeIndex(index).asi8 / 1e9 if n else np.array([])
        switch = np.zeros(n, bool)
        switch[1:] = labels[1:] != labels[:-1]
        event = switch.copy()
        event[1:] |= transients[1:]
        mech_s, mech_rows, _ = self._since(event, t)
        # régime traversé brièvement (ex. 60 % pendant un démarrage) : fait partie du changement
        # en cours, l'horloge thermique part de la fin du dernier vrai régime
        starts = np.r_[0, np.flatnonzero(switch)] if n else np.array([], int)
        prev = np.empty(n, int)
        therm_s = np.full(n, 1e12)
        p, sw = (labels[0] if n else 0), None
        for k, c in enumerate(starts):
            end = starts[k + 1] if k + 1 < len(starts) else n
            if k > 0:
                brief = k > 1 and c - starts[k - 1] < SIGNATURE_S
                if not brief:
                    p, sw = labels[c - 1], c
            prev[c:end] = p
            if sw is not None:
                therm_s[c:end] = t[c:end] - t[sw]
        return pd.DataFrame({"label": labels, "age_s": mech_s, "rows": mech_rows,
                             "therm_s": therm_s, "prev": prev}, index=index)

    def thermal_settle(self, prev: int, label: int) -> float:
        """Temps pour que les températures rejoignent leur niveau après un changement de régime."""
        if prev == label:
            return 0.0
        return float(getattr(self, "thermal", {}).get((int(prev), int(label)), self.thermal_settle_s))

    def variant_of(self, label: int, age_s: float, rows: int, therm_s: float = 1e12,
                   prev: int | None = None) -> str | None:
        """Modèle à utiliser : None (pas de jugement), "fast" (sans capteurs lents) ou "full"."""
        if label < 0 or label >= len(self.modes):
            return None
        mode = self.modes[label]
        if rows < self.settle_rows or age_s < self.settle_s:
            return None
        warm = therm_s >= self.thermal_settle(label if prev is None else prev, label)
        if mode["full"] is not None and (warm or mode["fast"] is None):
            return "full"
        return "fast" if mode["fast"] is not None else None

    def states(self, df: pd.DataFrame) -> pd.DataFrame:
        """Régime et modèle utilisé pour chaque mesure."""
        lab, trans = self.labels_and_transients(df)
        st = self._timeline(lab, trans, df.index)
        st["variant"] = [self.variant_of(int(l), a, r, ts, int(p)) for l, a, r, ts, p in
                         zip(st["label"], st["age_s"], st["rows"], st["therm_s"], st["prev"])]
        return st

    def mode_name(self, label: int, variant: str | None = None) -> str:
        if label == STOPPED:
            return "arrêt"
        if not 0 <= label < len(self.modes):
            return "régime non appris"
        name = self.modes[label]["name"]
        return name if variant else f"{name} · stabilisation"

    # --- apprentissage -------------------------------------------------------------------
    def _cluster(self, sig: np.ndarray) -> np.ndarray:
        """Régimes de marche : le plus grand nombre de groupes nettement séparés."""
        rng = np.random.default_rng(0)
        sample = sig if len(sig) <= 20000 else sig[rng.choice(len(sig), 20000, replace=False)]
        best = sample.mean(axis=0, keepdims=True)
        for k in range(2, MAX_MODES + 1):
            if len(sample) < k * MIN_MODE_ROWS:
                break
            km = KMeans(n_clusters=k, n_init=5, random_state=0).fit(sample)
            lab, cen = km.labels_, km.cluster_centers_
            if np.bincount(lab, minlength=k).min() < MIN_MODE_SHARE * len(sample):
                continue
            ok = True
            for i in range(k):
                for j in range(i + 1, k):
                    gap = cen[j] - cen[i]
                    dist = float(np.linalg.norm(gap))
                    if dist < MIN_MODE_GAP:
                        ok = False
                        break
                    u = gap / dist
                    pi, pj = sample[lab == i] @ u, sample[lab == j] @ u
                    spread = np.sqrt(pi.var() + pj.var()) or 1e-12
                    if np.sqrt(2) * abs(pj.mean() - pi.mean()) / spread < MIN_SEPARATION:
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                best = cen
        # du plus chargé au moins chargé
        return best[np.argsort(-best.mean(axis=1))]

    def fit(self, normal_df: pd.DataFrame) -> "ModeDetector":
        """Apprend les régimes de marche et le « normal » de chacun (données SANS panne)."""
        if not self.sensors:
            self.sensors = tuple(c for c in normal_df.select_dtypes("number").columns)
        x = self.prepare(normal_df)
        load = self.load
        if load:
            # capteur de charge utilisable : grandeur physique positive (débit, courant…) et peu
            # bruitée d'une seconde à l'autre (sinon impossible de reconnaître un régime)
            lv = x[load].quantile(0.95)
            for s in load:
                rel = x[s] / lv[s] if lv[s] > 0 else None
                if rel is None or x[s].quantile(0.05) < -0.05 * lv[s]:
                    continue
                if (rel - rel.rolling(SIGNATURE_S, min_periods=1).median()).abs().median() < MAX_LOAD_NOISE:
                    self.levels[s] = float(lv[s])
        if self.levels:
            sig = self.signature(x).to_numpy()
            running = ~(sig < STOP_RATIO).all(axis=1)
            if running.sum() < MIN_TRAIN_ROWS:
                raise ValueError("La machine a été presque toujours à l'arrêt pendant l'apprentissage.")
            self.centers = self._cluster(sig[running])
            self.use_transients = len(self.centers) > 1 or not running.all()
            gap = self._gap(x, self.signature(x))[running]
            med = gap.median()
            self.noise = {s: float(1.4826 * (gap[s] - med[s]).abs().median() + med[s]) for s in self.levels}
        lab, trans = self.labels_and_transients(normal_df)
        tl = self._timeline(lab, trans, normal_df.index)
        pos = np.arange(len(lab))
        # début du flux exclu : fenêtres glissantes pas encore remplies
        steady = ((tl["rows"] >= self.settle_rows) & (tl["age_s"] >= self.settle_s)).to_numpy() \
            & (pos >= self.settle_rows)
        n_modes = 1 if self.centers is None else len(self.centers)
        self.thermal = self._learn_thermal(x, tl, steady, n_modes)
        need = np.array([self.thermal_settle(p, l) for p, l in zip(tl["prev"], lab)])
        warm_all = tl["therm_s"].to_numpy() >= need
        fast_sensors = [s for s in self.sensors if s not in self.slow]
        self.modes = []
        for m in range(n_modes):
            in_mode = (lab == m) & steady
            warm = in_mode & warm_all
            mode = {"name": "", "rows": int((lab == m).sum()), "full": None, "fast": None}
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                if warm.sum() >= MIN_TRAIN_ROWS:
                    mode["full"] = AnomalyDetector(sensors=self.sensors, sensitivity=self.sensitivity,
                                                   window=self.window, long_factor=self.long_factor,
                                                   smooth=self.smooth).fit(normal_df, mask=warm)
                if self.slow and fast_sensors and in_mode.sum() >= MIN_TRAIN_ROWS:
                    mode["fast"] = AnomalyDetector(sensors=fast_sensors, sensitivity=self.sensitivity,
                                                   window=self.window, long_factor=self.long_factor,
                                                   smooth=self.smooth).fit(normal_df, mask=in_mode)
            self.modes.append(mode)
        if all(m["full"] is None and m["fast"] is None for m in self.modes):
            raise ValueError(f"Pas assez de marche stable pour apprendre (au moins {MIN_TRAIN_ROWS} mesures "
                             "dans un même régime).")
        # noms lisibles : charge relative au régime le plus chargé
        top = self.centers[0].mean() if self.centers is not None else 1.0
        for i, mode in enumerate(self.modes):
            pct = 100 if self.centers is None else int(round(self.centers[i].mean() / top * 20) * 5)
            mode["name"] = "marche" if len(self.modes) == 1 else f"régime {i + 1} (~{pct} %)"
            mode["load_pct"] = pct
        ref = next(m for m in self.modes if m["full"] or m["fast"])
        ref_det = ref["full"] or ref["fast"]
        self.sensor_mean, self.sensor_std = dict(ref_det.sensor_mean), dict(ref_det.sensor_std)
        run = x[lab >= 0] if (lab >= 0).any() else x
        self.running_std = {s: float(v) for s, v in run.std().items()}
        # capteur figé : comparé au bruit habituel en marche, pas à l'écart entre régimes
        self.short_noise = short_noise(x, self.window * max(self.long_factor, 1),
                                       (lab >= 0) if (lab >= 0).any() else None)
        self.trained_info = {
            "rows": len(normal_df), "start": str(normal_df.index[0]), "end": str(normal_df.index[-1]),
            "trained_at": datetime.now().isoformat(timespec="seconds"),
            "modes": [{"name": m["name"], "rows": m["rows"], "load_pct": m["load_pct"],
                       "learned": bool(m["full"] or m["fast"]),
                       "thermal": m["full"] is not None} for m in self.modes],
            "stopped_rows": int((lab == STOPPED).sum()),
            "thermal_settle_min": {f"{self.mode_name(p, 'x')} -> {self.mode_name(m, 'x')}": round(v / 60, 1)
                                   for (p, m), v in self.thermal.items()},
        }
        return self

    def _learn_thermal(self, x: pd.DataFrame, tl: pd.DataFrame, steady: np.ndarray,
                       n_modes: int) -> dict:
        """Durée de stabilisation des températures pour chaque changement (régime d'avant -> régime),
        mesurée pendant l'apprentissage : temps pour revenir à ± 2,5 écarts-types de leur niveau."""
        out: dict = {}
        if not self.slow or len(x) < 2:
            return out
        lab, t = tl["label"].to_numpy(), pd.DatetimeIndex(x.index).asi8 / 1e9
        prev, therm = tl["prev"].to_numpy(), tl["therm_s"].to_numpy()
        roll = x[self.slow].rolling(SIGNATURE_S, min_periods=1).mean().to_numpy()
        starts = np.flatnonzero(np.r_[False, lab[1:] != lab[:-1]])
        bounds = np.r_[starts, len(lab)]
        times: dict = {}
        for m in range(n_modes):
            deep = (lab == m) & steady & (therm >= self.thermal_settle_s)
            if deep.sum() < MIN_MODE_ROWS:
                continue
            ref = x[self.slow].to_numpy()[deep]
            mu, sd = ref.mean(axis=0), ref.std(axis=0) + 1e-9
            inside = (np.abs(roll - mu) <= THERMAL_BAND * sd).all(axis=1)
            for k, c in enumerate(starts):
                end = bounds[k + 1]
                if lab[c] != m or prev[c] == m or end - c < SIGNATURE_S:
                    continue  # régime traversé brièvement : pas une vraie arrivée
                t0 = t[c] - therm[c]  # fin du dernier vrai régime
                hit = np.flatnonzero(inside[c:end])
                dt = t[c + hit[0]] - t0 if hit.size else max(t[end - 1] - t0, self.thermal_settle_s)
                times.setdefault((int(prev[c]), m), []).append(dt)
        for pair, v in times.items():
            out[pair] = float(np.clip(max(v), self.settle_s, MAX_THERMAL_S))
        return out

    def set_sensitivity(self, sensitivity: str) -> None:
        for m in self.modes:
            for d in (m["full"], m["fast"]):
                if d is not None:
                    d.set_sensitivity(sensitivity)
        self.sensitivity = sensitivity

    # --- surveillance --------------------------------------------------------------------
    def _detector(self, label: int, variant: str | None) -> AnomalyDetector | None:
        if variant is None or not 0 <= label < len(self.modes):
            return None
        return self.modes[label][variant]

    def frozen(self, df: pd.DataFrame) -> pd.DataFrame:
        return frozen_mask(self.prepare(df), self.window * max(self.long_factor, 1),
                           getattr(self, "short_noise", None), self.running_std)

    def raw_scores(self, df: pd.DataFrame, states: pd.DataFrame | None = None) -> np.ndarray:
        """Score non lissé, en multiple du seuil du régime ; 0 à l'arrêt / en stabilisation."""
        self._check_fitted()
        st = self.states(df) if states is None else states
        out = np.zeros(len(df))
        for (label, variant), rows in st.groupby(["label", "variant"], dropna=True).indices.items():
            det = self._detector(int(label), variant)
            if det is not None:
                out[rows] = det.raw_scores(df)[rows] / det.threshold
        return out

    def score(self, df: pd.DataFrame, states: pd.DataFrame | None = None) -> np.ndarray:
        raw = self.raw_scores(df, states)
        return pd.Series(raw).rolling(max(self.smooth, 1), min_periods=1).mean().to_numpy()

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        return (self.score(df) > self.threshold).astype(int)

    def health(self, score: float) -> float:
        return float(np.clip(200 * (1 - score / self.threshold), 0, 100))

    def contributions(self, df: pd.DataFrame, states: pd.DataFrame | None = None) -> pd.DataFrame:
        self._check_fitted()
        st = self.states(df) if states is None else states
        out = pd.DataFrame(0.0, index=df.index, columns=list(self.sensors))
        for (label, variant), rows in st.groupby(["label", "variant"], dropna=True).indices.items():
            det = self._detector(int(label), variant)
            if det is not None:
                part = det.contributions(df).iloc[rows]
                out.iloc[rows, [out.columns.get_loc(c) for c in part.columns]] = part.to_numpy()
        return out

    def blind(self, df: pd.DataFrame, states: pd.DataFrame | None = None) -> np.ndarray:
        """Vrai quand la machine n'est pas jugée (arrêt, stabilisation)."""
        st = self.states(df) if states is None else states
        return st["variant"].isna().to_numpy()

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self, path)


class ModeTracker:
    """Suit le régime en temps réel (une mesure à la fois), comme `ModeDetector.states`."""

    def __init__(self, detector: ModeDetector):
        self.d = detector
        self.label: int | None = None
        self.since: pd.Timestamp | None = None     # dernier changement ou transitoire
        self.rows = 10 ** 9
        self.switched: pd.Timestamp | None = None  # dernier vrai changement de régime
        self.prev: int | None = None
        self.seg_rows = 10 ** 9                     # mesures depuis le dernier changement d'étiquette
        self.first_seg = True

    def prime(self, states: pd.DataFrame) -> None:
        """Reprend l'état calculé sur un historique (fin de l'apprentissage)."""
        if len(states):
            last, end = states.iloc[-1], states.index[-1]
            self.label, self.rows, self.prev = int(last["label"]), int(last["rows"]), int(last["prev"])
            self.since = None if self.rows >= 10 ** 9 else end - pd.Timedelta(seconds=float(last["age_s"]))
            therm = float(last["therm_s"])
            self.switched = None if therm >= 1e11 else end - pd.Timedelta(seconds=therm)
            other = np.flatnonzero(states["label"].to_numpy() != self.label)
            self.first_seg = other.size == 0
            self.seg_rows = 10 ** 9 if self.first_seg else len(states) - 2 - int(other.max())

    def update(self, ts: pd.Timestamp, buf: pd.DataFrame) -> tuple[int, str | None]:
        labels, trans = self.d.labels_and_transients(buf)
        label = int(labels[-1])
        if self.label is None:  # début du flux : régime établi
            self.label, self.prev = label, label
        elif label != self.label:
            brief = not self.first_seg and self.seg_rows + 1 < SIGNATURE_S
            if not brief:
                self.prev, self.switched = self.label, ts
            self.label, self.since, self.rows, self.seg_rows, self.first_seg = label, ts, 0, 0, False
        elif trans[-1]:
            self.since, self.rows = ts, 0
            self.seg_rows += 1
        else:
            self.rows += 1
            self.seg_rows += 1
        age = 1e12 if self.since is None else (ts - self.since).total_seconds()
        therm = 1e12 if self.switched is None else (ts - self.switched).total_seconds()
        return label, self.d.variant_of(label, age, self.rows, therm, self.prev)
