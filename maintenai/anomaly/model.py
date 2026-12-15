"""Détecteur d'anomalies : apprend le fonctionnement normal, signale ce qui s'en écarte.

Méthodes disponibles (toutes entraînées uniquement sur des données normales) :
- "mahalanobis" (par défaut) : distance statistique à l'état normal, en tenant compte des
  corrélations entre capteurs (ex. courant et débit qui varient ensemble).
- "pca" : erreur de reconstruction après projection sur les directions principales du normal.
- "autoencoder" : réseau de neurones qui apprend à reconstruire le normal ; une grosse
  erreur de reconstruction signale une anomalie.
- "iforest" : Isolation Forest (référence de départ du projet).

Chaîne de traitement : capteurs -> fenêtres glissantes (2 échelles) -> standardisation
-> score -> lissage du score dans le temps -> comparaison au seuil.
"""
import warnings
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.covariance import LedoitWolf
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

from maintenai.anomaly.features import add_rolling_features, sensor_of
from maintenai.config import SENSORS

METHODS = ("mahalanobis", "pca", "autoencoder", "iforest")

# Multiplicateur du seuil selon la sensibilité choisie par l'usine (résultats SKAB, README) :
# - sensible  : rate le moins de pannes, plus de fausses alertes ;
# - equilibre : meilleur compromis (réglage par défaut) ;
# - precis    : presque aucune fausse alerte, alerte un peu plus tard.
# Recalibré en décembre 2026 après suppression de l'artefact des premières lignes (fenêtres
# glissantes incomplètes) qui gonflait le seuil : x6 = mêmes performances qu'avant (F1 0,81)
# avec moins de fausses alertes (0,61/h contre 0,91/h sur SKAB).
SENSITIVITY = {"sensible": 4.0, "equilibre": 6.0, "precis": 12.0}
# La marge dépend de la quantité d'apprentissage : sur peu de mesures, le maximum observé
# sous-estime les variations normales ; sur plusieurs heures, il les couvre déjà. Mesuré sur
# le simulateur (0 fausse alerte et toutes les pannes vues) : x6 après 400 s, x2 après 1 h,
# x1,5 après 6 h -> marge = sensibilité x racine(370 / mesures apprises), au moins 1/4.
REF_ROWS = 370      # 400 mesures moins les 30 premières (fenêtres incomplètes) : banc SKAB
MIN_SCALE = 0.25

# Capteur figé (bloqué, débranché, câble coupé) : un capteur qui varie normalement et dont la
# valeur ne bouge presque plus pendant `history_needed` secondes. Un modèle statistique ne le
# voit pas (la valeur figée reste « normale »), d'où cette règle dédiée.
FROZEN_RATIO = 0.02     # anciens modèles : écart-type glissant < 2 % de l'écart-type global
# Référence = bruit à court terme (écart-type sur 30 s, valeur médiane en marche normale) et
# non l'écart-type global : sur une machine à plusieurs régimes, l'écart entre régimes gonfle
# l'écart-type global et le bruit ordinaire du débit passait pour un capteur figé.
FROZEN_NOISE_RATIO = 0.05
FROZEN_SEVERITY = 2.0   # score imposé = 2 x seuil : alerte franche, santé 0 %

MIN_TRAIN_ROWS = 60          # en dessous : refus
RECOMMENDED_TRAIN_ROWS = 300  # en dessous : avertissement


def short_noise(x: pd.DataFrame, window: int, rows: np.ndarray | None = None) -> dict:
    """Bruit habituel de chaque capteur : écart-type sur `window` s, médiane sur les lignes
    `rows` (fenêtres calculées sur le flux continu ; la médiane ignore celles à cheval sur
    un changement de régime)."""
    moving = x.rolling(window, min_periods=window).std()
    if rows is not None:
        moving = moving[np.asarray(rows, bool)]
    return {s: float(v) for s, v in moving.median().fillna(0).items()}


def frozen_mask(x: pd.DataFrame, window: int, noise: dict | None, global_std: dict | None) -> pd.DataFrame:
    """Vrai pour chaque (seconde, capteur) où le capteur ne varie presque plus depuis `window` s."""
    if noise:
        ref, ratio = pd.Series(noise, dtype=float).reindex(x.columns), FROZEN_NOISE_RATIO
    else:  # modèle enregistré avant le bruit à court terme
        ref, ratio = pd.Series(global_std or {}, dtype=float).reindex(x.columns), FROZEN_RATIO
    if ref.isna().all():
        return pd.DataFrame(False, index=x.index, columns=x.columns)
    moving = x.rolling(window, min_periods=window).std()
    return (moving < ratio * ref) & (ref > 0)


@dataclass
class AnomalyDetector:
    """Détecteur entraîné sur le fonctionnement normal d'une machine.

    Seuil d'alerte = quantile `threshold_quantile` des scores normaux x multiplicateur
    (donné par `sensitivity`, ou forcé avec `threshold_factor`). Avec quantile=1.0 :
    alerte quand la machine devient nettement plus « anormale » que tout ce qui a été
    observé pendant l'apprentissage.
    Le lissage (`smooth`, en secondes) moyenne le score sur les dernières secondes pour
    éviter les alertes sur un pic isolé.
    """

    method: str = "mahalanobis"
    window: int = 10
    long_factor: int = 3
    smooth: int = 15
    sensitivity: str = "equilibre"
    threshold_factor: float | None = None
    threshold_quantile: float = 1.0
    sensors: Sequence[str] = tuple(SENSORS)
    random_state: int = 42
    scaler: StandardScaler = field(default_factory=StandardScaler, init=False)
    model: object = field(default=None, init=False)
    threshold: float | None = field(default=None, init=False)
    feature_names: list[str] = field(default_factory=list, init=False)
    trained_info: dict = field(default_factory=dict, init=False)
    sensor_std: dict = field(default_factory=dict, init=False)  # variabilité normale par capteur
    sensor_mean: dict = field(default_factory=dict, init=False)  # valeur normale par capteur
    short_noise: dict = field(default_factory=dict, init=False)  # bruit habituel sur 30 s (capteur figé)

    def __post_init__(self) -> None:
        if self.method not in METHODS:
            raise ValueError(f"Méthode inconnue : {self.method!r}. Choix : {', '.join(METHODS)}")
        if self.sensitivity not in SENSITIVITY:
            raise ValueError(f"Sensibilité inconnue : {self.sensitivity!r}. "
                             f"Choix : {', '.join(SENSITIVITY)}")
        # marge adaptée à la quantité d'apprentissage, sauf multiplicateur imposé
        self.auto_scale = self.threshold_factor is None and self.method != "iforest"
        if self.method == "iforest" and self.threshold_factor is None:
            # scores bornés entre 0 et 1 : un multiplicateur n'a pas de sens, on garde le
            # réglage d'origine (quantile 99 % des scores normaux)
            self.threshold_factor, self.threshold_quantile = 1.0, 0.99
        if self.threshold_factor is None:
            if self.sensitivity not in SENSITIVITY:
                raise ValueError(f"Sensibilité inconnue : {self.sensitivity!r}. "
                                 f"Choix : {', '.join(SENSITIVITY)}")
            self.threshold_factor = SENSITIVITY[self.sensitivity]
        self.sensors = tuple(self.sensors)

    @property
    def history_needed(self) -> int:
        """Nombre de secondes passées nécessaires pour calculer un score (mode temps réel)."""
        return self.window * max(self.long_factor, 1)

    # --- préparation des données ---------------------------------------------------------
    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        """Vérifie les colonnes et nettoie les valeurs manquantes ou non numériques."""
        missing = [s for s in self.sensors if s not in df.columns]
        if missing:
            raise ValueError(f"Capteurs absents des données : {', '.join(missing)}")
        x = df[list(self.sensors)].apply(pd.to_numeric, errors="coerce")
        empty = [s for s in self.sensors if x[s].isna().all()]
        if empty:
            raise ValueError(f"Capteurs sans aucune valeur exploitable : {', '.join(empty)}")
        # trou de mesure : on garde la dernière valeur connue (puis la suivante en début de flux)
        return x.ffill().bfill()

    def _features(self, df: pd.DataFrame) -> pd.DataFrame:
        return add_rolling_features(self.prepare(df), self.window, self.sensors, self.long_factor)

    # --- modèles -------------------------------------------------------------------------
    def _build(self, X: np.ndarray) -> object:
        if self.method == "mahalanobis":
            return LedoitWolf().fit(X)
        if self.method == "pca":
            return PCA(n_components=0.9, random_state=self.random_state).fit(X)
        # imports à la demande : la méthode par défaut n'en a pas besoin
        if self.method == "autoencoder":
            from sklearn.neural_network import MLPRegressor

            k = X.shape[1]
            hidden = (max(k // 2, 4), max(k // 4, 2), max(k // 2, 4))  # goulot d'étranglement
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # convergence partielle suffisante ici
                return MLPRegressor(hidden_layer_sizes=hidden, alpha=1e-3, max_iter=500,
                                    random_state=self.random_state).fit(X, X)
        from sklearn.ensemble import IsolationForest

        return IsolationForest(n_estimators=200, random_state=self.random_state).fit(X)

    def _raw(self, Z: np.ndarray) -> np.ndarray:
        if self.method == "mahalanobis":
            return self.model.mahalanobis(Z)
        if self.method == "pca":
            return ((Z - self.model.inverse_transform(self.model.transform(Z))) ** 2).sum(axis=1)
        if self.method == "autoencoder":
            return ((Z - self.model.predict(Z)) ** 2).sum(axis=1)
        return -self.model.score_samples(Z)  # plus le score est bas, plus le point est isolé

    def _smooth(self, scores: np.ndarray) -> np.ndarray:
        if self.smooth <= 1:
            return scores
        return pd.Series(scores).rolling(self.smooth, min_periods=1).mean().to_numpy()

    def _check_fitted(self) -> None:
        if self.model is None:
            raise RuntimeError("Le modèle n'est pas entraîné : appelez fit() d'abord.")

    # --- API publique --------------------------------------------------------------------
    def fit(self, normal_df: pd.DataFrame, mask: np.ndarray | None = None) -> "AnomalyDetector":
        """Apprend le fonctionnement normal (données SANS panne, 1 mesure par seconde).
        `mask` (optionnel) : lignes à apprendre ; les fenêtres glissantes sont calculées sur
        tout le flux (utilisé pour apprendre un régime de marche parmi d'autres)."""
        keep = np.ones(len(normal_df), bool) if mask is None else np.asarray(mask, bool).copy()
        # premières lignes : fenêtres glissantes incomplètes (écart-type nul…) -> scores
        # artificiellement énormes qui gonfleraient le seuil ; écartées si possible
        warm = min(self.history_needed, len(keep))
        if keep[warm:].sum() >= MIN_TRAIN_ROWS:
            keep[:warm] = False
        n = int(keep.sum())
        if n < MIN_TRAIN_ROWS:
            raise ValueError(f"Pas assez de données normales : {n} lignes (minimum {MIN_TRAIN_ROWS}).")
        if n < RECOMMENDED_TRAIN_ROWS:
            warnings.warn(f"Seulement {n} lignes d'apprentissage : au moins "
                          f"{RECOMMENDED_TRAIN_ROWS} sont recommandées (idéalement plusieurs heures).")
        normal = self.prepare(normal_df)[keep]
        self.sensor_std = {s: float(v) for s, v in normal.std().items()}
        self.sensor_mean = {s: float(v) for s, v in normal.mean().items()}
        self.short_noise = short_noise(self.prepare(normal_df), self.history_needed, keep)
        F = self._features(normal_df)
        self.feature_names = list(F.columns)
        X = F.to_numpy()
        self.scaler.fit(X[keep])
        Z = self.scaler.transform(X)
        self.model = self._build(Z[keep])
        scores = self._smooth(self._raw(Z))[keep]
        self.base_threshold = float(np.quantile(scores, self.threshold_quantile))
        self.data_scale = float(max(MIN_SCALE, np.sqrt(REF_ROWS / n))) if self.auto_scale else 1.0
        self.threshold = self.base_threshold * self.threshold_factor * self.data_scale
        self.trained_info = {
            "rows": n,
            "start": str(normal_df.index[0]) if n else None,
            "end": str(normal_df.index[-1]) if n else None,
            "trained_at": datetime.now().isoformat(timespec="seconds"),
        }
        return self

    def set_sensitivity(self, sensitivity: str) -> None:
        """Change la sensibilité sans réapprendre (le seuil est recalculé)."""
        if sensitivity not in SENSITIVITY:
            raise ValueError(f"Sensibilité inconnue : {sensitivity!r}. Choix : {', '.join(SENSITIVITY)}")
        self._check_fitted()
        scale = getattr(self, "data_scale", 1.0)
        base = getattr(self, "base_threshold", None) or self.threshold / self.threshold_factor / scale
        self.sensitivity, self.threshold_factor = sensitivity, SENSITIVITY[sensitivity]
        self.base_threshold, self.threshold = base, base * self.threshold_factor * scale

    def frozen(self, df: pd.DataFrame) -> pd.DataFrame:
        """Vrai pour chaque (seconde, capteur) où le capteur est figé depuis `history_needed` s."""
        x = self.prepare(df)
        return frozen_mask(x, self.history_needed, getattr(self, "short_noise", None),
                           getattr(self, "sensor_std", None))

    def raw_scores(self, df: pd.DataFrame) -> np.ndarray:
        """Score d'anomalie NON lissé par ligne (capteur figé : au moins 2 x le seuil)."""
        self._check_fitted()
        raw = self._raw(self.scaler.transform(self._features(df).to_numpy()))
        # début de flux : fenêtres glissantes incomplètes -> pas de jugement (score 0)
        raw[: self.history_needed - 1] = 0.0
        stuck = self.frozen(df).any(axis=1).to_numpy()
        return np.where(stuck, np.maximum(raw, FROZEN_SEVERITY * self.threshold), raw)

    def score(self, df: pd.DataFrame) -> np.ndarray:
        """Score d'anomalie par ligne (plus haut = plus anormal), lissé dans le temps."""
        return self._smooth(self.raw_scores(df))

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        """1 = anomalie, 0 = normal."""
        return (self.score(df) > self.threshold).astype(int)

    def health(self, score: float) -> float:
        """Santé de la machine en % : 100 jusqu'à la moitié du seuil d'alerte (zone où une
        machine saine reste ~90 % du temps), puis baisse linéaire jusqu'à 0 au seuil."""
        self._check_fitted()
        return float(np.clip(200 * (1 - score / self.threshold), 0, 100))

    def contributions(self, df: pd.DataFrame) -> pd.DataFrame:
        """Part (0-1) de chaque capteur dans le score de chaque ligne : « qui a déclenché ? »."""
        self._check_fitted()
        Z = self.scaler.transform(self._features(df).to_numpy())
        if self.method == "mahalanobis":
            centered = Z - self.model.location_
            parts = centered * (centered @ self.model.precision_)  # somme = distance²
        else:
            parts = Z ** 2  # écart à la normale, en nombre d'écarts-types
        parts = pd.DataFrame(np.clip(parts, 0, None), index=df.index, columns=self.feature_names)
        by_sensor = parts.T.groupby(lambda f: sensor_of(f, self.sensors)).sum().T
        by_sensor = by_sensor.reindex(columns=list(self.sensors))
        total = by_sensor.sum(axis=1).replace(0, np.nan)
        shares = by_sensor.div(total, axis=0).fillna(0)
        stuck = self.frozen(df)
        rows = stuck.any(axis=1)
        if rows.any():  # capteur figé : c'est lui le responsable
            s = stuck.loc[rows].astype(float)
            shares.loc[rows] = s.div(s.sum(axis=1), axis=0)[shares.columns].to_numpy()
        return shares

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self, path)

    @staticmethod
    def load(path: Path) -> "AnomalyDetector":
        model = joblib.load(path)
        if not isinstance(model, AnomalyDetector):
            raise TypeError(f"{path} ne contient pas un AnomalyDetector.")
        return model
