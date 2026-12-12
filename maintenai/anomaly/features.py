"""Construction des variables (features) à partir des capteurs bruts."""
from collections.abc import Sequence

import pandas as pd

from maintenai.config import SENSORS

# suffixe -> (fenêtre « courte » ou « longue », statistique)
SUFFIXES = ("_mean", "_std", "_mean_long", "_std_long")


def add_rolling_features(
    df: pd.DataFrame,
    window: int = 10,
    sensors: Sequence[str] = SENSORS,
    long_factor: int = 3,
) -> pd.DataFrame:
    """Valeurs brutes + moyennes et écarts-types glissants à deux échelles de temps.

    - fenêtre courte (`window` secondes) : réagit vite à un changement brutal ;
    - fenêtre longue (`long_factor` x `window`) : repère les dérives lentes et évite
      de s'alarmer sur un pic isolé.
    Mesures supposées à 1 Hz. Les premières lignes utilisent la fenêtre partielle disponible.
    """
    x = df[list(sensors)]
    parts = [x]
    for w, tag in ((window, ""), (window * long_factor, "_long")):
        if long_factor <= 1 and tag:
            continue
        r = x.rolling(w, min_periods=1)
        parts += [r.mean().add_suffix(f"_mean{tag}"), r.std().fillna(0).add_suffix(f"_std{tag}")]
    return pd.concat(parts, axis=1)


def sensor_of(feature: str, sensors: Sequence[str]) -> str:
    """Nom du capteur d'origine d'une variable (ex. 'Current_std_long' -> 'Current')."""
    for suffix in sorted(SUFFIXES, key=len, reverse=True):
        if feature.endswith(suffix) and feature[: -len(suffix)] in sensors:
            return feature[: -len(suffix)]
    return feature
