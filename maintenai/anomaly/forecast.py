"""Prévision de panne : « au rythme actuel, quand cet indicateur atteindra-t-il sa limite ? ».

Principe (maintenance prévisionnelle par tendance, sans historique de pannes) :
1. chaque heure, on garde la moyenne de chaque capteur (le bruit seconde par seconde disparaît) ;
2. sur les derniers jours, on ajuste la tendance de chaque capteur : droite, ou courbe
   accélérée si l'usure s'aggrave de plus en plus vite (cas fréquent : roulements, filtres) ;
3. on prolonge cette tendance jusqu'à la limite critique du capteur ;
4. l'incertitude des paramètres est propagée (tirages aléatoires) : on donne une fourchette
   (10e - 90e centile) et pas un chiffre faussement précis.

Une prévision n'est donnée que si un indicateur a réellement quitté sa valeur normale (au
moins 10 % du chemin vers sa limite) ET que sa dérive est statistiquement nette : une machine
saine ne reçoit pas de date de panne.

Limite de la méthode : elle suppose que la dégradation continue au même rythme (ou à la même
accélération). Une casse soudaine sans signe avant-coureur n'est pas prévisible ainsi.
"""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from maintenai.config import CRITICAL_LIMITS, SENSOR_LABELS

DAY = 86400.0
MIN_DRIFT = 0.10      # part du chemin normale -> limite déjà parcourue pour parler de dégradation
MIN_T = 3.0           # dérive nette : pente / incertitude
DRAWS = 400


def resolve_limits(baseline: dict, spread: dict, limits: dict | None = None) -> dict:
    """Limites (bas, haut) par capteur : table fournie, sinon normale ± 8 écarts-types."""
    table = CRITICAL_LIMITS if limits is None else limits
    out = {}
    for s, mean in baseline.items():
        if s in table:
            out[s] = tuple(table[s])
        elif spread.get(s, 0) > 0:
            out[s] = (mean - 8 * spread[s], mean + 8 * spread[s])
    return out


def _crossing(coefs: np.ndarray, limit: float, horizon: float) -> np.ndarray:
    """Premier instant x > 0 (en jours) où le polynôme (par tirage) atteint `limit`."""
    a, b, c = coefs[:, 0], coefs[:, 1], coefs[:, 2] - limit
    out = np.full(len(coefs), np.inf)
    lin = np.abs(a) < 1e-12
    with np.errstate(divide="ignore", invalid="ignore"):
        x = -c / b
        out[lin] = np.where(x[lin] > 0, x[lin], np.inf)
        disc = b * b - 4 * a * c
        q = ~lin & (disc >= 0)
        r = np.sqrt(np.where(q, disc, 0))
        r1, r2 = (-b - r) / (2 * a), (-b + r) / (2 * a)
        r1 = np.where(r1 > 0, r1, np.inf)
        r2 = np.where(r2 > 0, r2, np.inf)
        out[q] = np.minimum(r1, r2)[q]
    out[out > horizon] = np.inf
    return out


@dataclass
class Forecaster:
    baseline: dict                         # valeur normale par capteur
    spread: dict                           # écart-type normal par capteur
    limits: dict | None = None             # (bas, haut) ; None = maintenai.config.CRITICAL_LIMITS
    bucket_s: int = 3600                   # une moyenne par heure de données
    window: int = 168                      # tendance ajustée sur les 7 derniers jours
    min_buckets: int = 12                  # au moins 12 h d'historique avant de prévoir
    max_buckets: int = 24 * 120            # 120 jours conservés
    horizon_days: float = 365.0
    buckets: list = field(default_factory=list)   # [(début du créneau en s, {capteur: moyenne})]
    _cur: tuple | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.limits = resolve_limits(self.baseline, self.spread, self.limits)

    # --- collecte ------------------------------------------------------------------------
    def update(self, timestamp, values: dict) -> bool:
        """Ajoute une mesure. Renvoie True quand un créneau horaire vient d'être clôturé."""
        t = pd.Timestamp(timestamp).timestamp()
        slot = int(t // self.bucket_s) * self.bucket_s
        closed = False
        if self._cur and self._cur[0] != slot:
            self._close()
            closed = True
        if not self._cur:
            self._cur = (slot, {}, 0)
        start, sums, n = self._cur
        for s, v in values.items():
            if s in self.limits and v is not None and np.isfinite(v):
                sums[s] = sums.get(s, 0.0) + float(v)
        self._cur = (start, sums, n + 1)
        return closed

    def _close(self) -> None:
        start, sums, n = self._cur
        if n:
            self.buckets.append((start, {s: v / n for s, v in sums.items()}))
            del self.buckets[:-self.max_buckets]
        self._cur = None

    # --- prévision -----------------------------------------------------------------------
    def _sensor(self, s: str, rng: np.random.Generator) -> dict | None:
        pts = [(t, v[s]) for t, v in self.buckets[-self.window:] if s in v]
        if len(pts) < self.min_buckets:
            return None
        t_now = pts[-1][0]
        x = np.array([(t - t_now) / DAY for t, _ in pts])   # jours, 0 = maintenant
        y = np.array([v for _, v in pts])
        low, high = self.limits[s]
        base = self.baseline[s]

        lin, lcov = np.polyfit(x, y, 1, cov=True)
        quad, qcov = np.polyfit(x, y, 2, cov=True)
        slope, now = lin[0], lin[1]
        se = np.sqrt(max(lcov[0, 0], 1e-30))
        # sens de la dérive et limite visée
        if high is not None and slope > 0:
            limit, sign = high, 1
        elif low is not None and slope < 0:
            limit, sign = low, -1
        else:
            return None
        if sign * (now - limit) >= 0:  # déjà au-delà de la limite
            return {"sensor": s, "eta_days": 0.0, "eta_low_days": 0.0, "eta_high_days": 0.0,
                    "limit": limit, "value": float(now), "rate_per_day": float(slope), "model": "limite"}
        drift = (now - base) / (limit - base) if limit != base else 0
        if drift < MIN_DRIFT or abs(slope) / se < MIN_T:
            return None

        # La dérive accélère vers la limite (cas courant d'une usure) : modèle accéléré, même si
        # la courbure est encore peu marquée. Une droite sous-estimerait alors la vitesse et
        # annoncerait la panne trop tard ; l'incertitude de la courbure élargit la fourchette.
        # Dérive qui ralentit : droite (prudent, la courbe n'atteindrait jamais la limite).
        accel = sign * quad[0] > 0
        if accel:
            coefs, cov, model = quad, qcov, "accéléré"
        else:
            coefs, cov, model = np.r_[0.0, lin], np.pad(lcov, ((1, 0), (1, 0))), "linéaire"
        draws = rng.multivariate_normal(coefs, cov, DRAWS, check_valid="ignore", method="eigh")
        eta = _crossing(draws, limit, self.horizon_days)
        if np.mean(np.isfinite(eta)) < 0.5:
            return None
        p10, p50, p90 = np.percentile(eta, [10, 50, 90])  # inf possible en haut de fourchette
        central = _crossing(coefs[None, :], limit, self.horizon_days)[0]
        eta_mid = float(central if np.isfinite(central) else p50)
        rate = float(coefs[1])  # pente actuelle (dérivée en x = 0)
        return {"sensor": s, "eta_days": eta_mid, "eta_low_days": float(p10),
                "eta_high_days": float(p90) if np.isfinite(p90) else None,
                "limit": float(limit), "value": float(coefs[2]), "rate_per_day": rate,
                "model": model, "drift": float(drift), "_coefs": coefs, "_t_now": t_now}

    def predict(self, with_series: bool = True) -> dict:
        n = len(self.buckets)
        if n < self.min_buckets:
            return {"status": "collecte", "buckets": n, "needed": self.min_buckets,
                    "hours_per_bucket": self.bucket_s / 3600}
        rng = np.random.default_rng(0)  # même entrée -> même fourchette (affichage stable)
        found = [r for s in self.limits if (r := self._sensor(s, rng))]
        if not found:
            return {"status": "stable", "buckets": n}
        found.sort(key=lambda r: r["eta_days"])
        top = found[0]
        t_now = self.buckets[-1][0] + self.bucket_s
        out = {
            "status": "limite" if top["eta_days"] == 0 else "degradation", "buckets": n,
            "sensor": top["sensor"], "label": SENSOR_LABELS.get(top["sensor"], top["sensor"]),
            "eta_days": round(top["eta_days"], 2), "eta_low_days": round(top["eta_low_days"], 2),
            "eta_high_days": None if top["eta_high_days"] is None else round(top["eta_high_days"], 2),
            "failure_at": pd.Timestamp(t_now + top["eta_days"] * DAY, unit="s").isoformat(),
            "limit": top["limit"], "value": round(top["value"], 4),
            "rate_per_day": round(top["rate_per_day"], 5), "model": top["model"],
            "others": [{"sensor": r["sensor"], "label": SENSOR_LABELS.get(r["sensor"], r["sensor"]),
                        "eta_days": round(r["eta_days"], 2)} for r in found[1:]],
        }
        if with_series and "_coefs" in top:
            s = top["sensor"]
            hist = [(t, v[s]) for t, v in self.buckets[-self.window * 2:] if s in v]
            out["series"] = [[pd.Timestamp(t, unit="s").isoformat(), round(v, 4)] for t, v in hist]
            xs = np.linspace(0, top["eta_days"], 25)
            ys = np.polyval(top["_coefs"], xs)
            out["projection"] = [[pd.Timestamp(top["_t_now"] + x * DAY, unit="s").isoformat(), round(float(y), 4)]
                                 for x, y in zip(xs, ys)]
        return out

    # --- sauvegarde ----------------------------------------------------------------------
    def to_dict(self) -> dict:
        return {"bucket_s": self.bucket_s, "buckets": [[t, v] for t, v in self.buckets]}

    def load_dict(self, data: dict) -> "Forecaster":
        if data.get("bucket_s") == self.bucket_s:
            self.buckets = [(int(t), dict(v)) for t, v in data.get("buckets", [])][-self.max_buckets:]
        return self


def describe(forecast: dict) -> str:
    """Phrase lisible par un technicien."""
    st = forecast.get("status")
    if st == "collecte":
        return f"Prévision en préparation : {forecast['buckets']}/{forecast['needed']} heures d'historique."
    if st == "stable":
        return "Aucune dégradation progressive : pas de panne prévisible à ce jour."
    if st == "limite":
        return f"{forecast['label']} a atteint sa limite critique ({forecast['limit']}) : intervention immédiate."
    hi = forecast["eta_high_days"]
    rng = f"entre {fmt_days(forecast['eta_low_days'])} et {fmt_days(hi)}" if hi is not None \
        else f"au plus tôt dans {fmt_days(forecast['eta_low_days'])}"
    return (f"Panne probable dans {fmt_days(forecast['eta_days'])} ({rng}) : {forecast['label']} "
            f"atteindra sa limite de {forecast['limit']} (dégradation {forecast['model']}).")


def fmt_days(d: float | None) -> str:
    if d is None:
        return "?"
    if d < 1:
        return f"{d * 24:.0f} h"
    return f"{d:.1f} j" if d < 10 else f"{d:.0f} j"
