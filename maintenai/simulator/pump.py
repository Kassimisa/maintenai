"""Modèle simplifié d'une pompe centrifuge, calé sur le fonctionnement normal du banc SKAB.

Chaque capteur suit sa valeur moyenne avec un bruit réaliste : les grandeurs « lentes »
(débit, vibrations, températures) gardent une mémoire d'une seconde à l'autre, les grandeurs
« rapides » (courant, tension, pression) sont plus bruitées. On peut déclencher des pannes,
qui s'installent progressivement puis disparaissent, comme sur une vraie machine.
"""
from dataclasses import dataclass, field

import numpy as np

# Fonctionnement normal mesuré sur l'enregistrement SKAB « anomaly-free » :
# capteur -> (moyenne, écart-type, autocorrélation d'une seconde à l'autre)
NORMAL = {
    "Accelerometer1RMS": (0.2126, 0.0047, 0.93),
    "Accelerometer2RMS": (0.2684, 0.0040, 0.89),
    "Current": (2.4030, 0.4865, 0.07),
    "Pressure": (0.1113, 0.2533, 0.11),
    "Temperature": (89.4723, 0.6671, 0.94),
    # dérive lente réduite : l'écart-type SKAB (0.73) couvre 2 h 45 d'enregistrement,
    # sur quelques minutes la température du fluide varie beaucoup moins
    "Thermocouple": (28.4743, 0.25, 0.97),
    "Voltage": (228.6472, 10.9806, 0.01),
    "Volume Flow RateRMS": (125.2375, 1.6053, 0.95),
}

FAULTS = {
    "vanne": "fermeture partielle de la vanne de refoulement (débit ↓, pression ↑, courant ↓)",
    "desequilibre": "balourd du rotor (vibrations ↑, courant ↑)",
    "cavitation": "cavitation à l'aspiration (débit ↓, pression instable, vibrations ↑)",
    "surchauffe": "échauffement du moteur (température moteur ↑ progressivement)",
    "capteur": "capteur de pression bloqué (valeur figée)",
}


@dataclass
class Fault:
    kind: str
    start: int            # seconde de début
    duration: int         # secondes
    intensity: float = 1.0
    ramp: int = 20        # secondes pour s'installer / disparaître

    def level(self, t: int) -> float:
        """0 = absente, 1 = pleinement installée."""
        if t < self.start or t >= self.start + self.duration:
            return 0.0
        rise = (t - self.start + 1) / self.ramp
        fall = (self.start + self.duration - t) / self.ramp
        return float(min(1.0, rise, fall)) * self.intensity


@dataclass
class PumpSimulator:
    seed: int | None = None
    faults: list[Fault] = field(default_factory=list)
    t: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        self.rng = np.random.default_rng(self.seed)
        self._dev = {s: 0.0 for s in NORMAL}  # écart AR(1) à la moyenne
        self._frozen: float | None = None

    def add_fault(self, kind: str, start: int, duration: int, intensity: float = 1.0) -> Fault:
        if kind not in FAULTS:
            raise ValueError(f"Panne inconnue : {kind!r}. Choix : {', '.join(FAULTS)}")
        fault = Fault(kind, start, duration, intensity)
        self.faults.append(fault)
        return fault

    def active_faults(self) -> dict[str, float]:
        return {f.kind: lvl for f in self.faults if (lvl := f.level(self.t)) > 0}

    def step(self) -> dict[str, float]:
        """Mesures de la seconde courante, puis avance d'une seconde."""
        values = {}
        for s, (mean, std, phi) in NORMAL.items():
            # bruit AR(1) dont l'écart-type stationnaire vaut `std`
            self._dev[s] = phi * self._dev[s] + self.rng.normal(0, std * np.sqrt(1 - phi ** 2))
            values[s] = mean + self._dev[s]

        f = self.active_faults()
        if v := f.get("vanne"):
            values["Volume Flow RateRMS"] -= 35 * v
            values["Pressure"] += 1.2 * v
            values["Current"] -= 0.6 * v
        if v := f.get("desequilibre"):
            values["Accelerometer1RMS"] += 0.035 * v
            values["Accelerometer2RMS"] += 0.030 * v
            values["Current"] += 0.4 * v
        if v := f.get("cavitation"):
            values["Volume Flow RateRMS"] -= 12 * v
            values["Pressure"] += self.rng.normal(0, 0.8 * v)
            values["Accelerometer1RMS"] += 0.02 * v + abs(self.rng.normal(0, 0.01 * v))
            values["Accelerometer2RMS"] += 0.02 * v + abs(self.rng.normal(0, 0.01 * v))
        if v := f.get("surchauffe"):
            values["Temperature"] += 8 * v
            values["Thermocouple"] += 2 * v
        if f.get("capteur"):
            if self._frozen is None:
                self._frozen = values["Pressure"]
            values["Pressure"] = self._frozen
        else:
            self._frozen = None

        self.t += 1
        return {k: round(float(x), 4) for k, x in values.items()}
