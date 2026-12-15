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

# Usures lentes : s'aggravent de plus en plus vite (courbe en t²) jusqu'à la panne, atteinte à
# la fin de la durée indiquée. À ce moment, le capteur principal touche sa limite critique
# (voir maintenai.config.CRITICAL_LIMITS). Ex. roulement@2j:20j = panne au 22e jour.
WEAR = {
    "roulement": "usure d'un roulement (vibrations ↑ jusqu'à la casse, température moteur ↑)",
    "encrassement": "encrassement du filtre d'aspiration (débit ↓ jusqu'au désamorçage, pression ↑)",
}
FAULTS.update(WEAR)


@dataclass
class Fault:
    kind: str
    start: int            # seconde de début
    duration: int         # secondes
    intensity: float = 1.0
    ramp: int = 20        # secondes pour s'installer / disparaître

    def level(self, t: int) -> float:
        """0 = absente, 1 = pleinement installée (usure : 1 = panne)."""
        if self.kind in WEAR:  # s'aggrave en continu et ne disparaît pas toute seule
            if t < self.start:
                return 0.0
            return float(min(1.0, (t - self.start) / self.duration) ** 2) * self.intensity
        if t < self.start or t >= self.start + self.duration:
            return 0.0
        rise = (t - self.start + 1) / self.ramp
        fall = (self.start + self.duration - t) / self.ramp
        return float(min(1.0, rise, fall)) * self.intensity


MECHANICAL = ("Accelerometer1RMS", "Accelerometer2RMS", "Current", "Pressure", "Volume Flow RateRMS")
AMBIENT_MOTOR, AMBIENT_FLUID = 30.0, 25.0  # températures à l'arrêt prolongé (°C)


@dataclass
class PumpSimulator:
    """Pompe simulée. `load` = régime de marche : 1 = nominal, 0.6 = charge réduite, 0 = arrêt.
    Débit, courant et vibrations suivent la charge en quelques secondes ; les températures
    suivent avec retard (le moteur met plusieurs minutes à chauffer ou refroidir).
    `dt` = secondes de temps réel entre deux mesures (pour les constantes de temps)."""
    seed: int | None = None
    faults: list[Fault] = field(default_factory=list)
    load: float = 1.0
    dt: float = 1.0
    t: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        self.rng = np.random.default_rng(self.seed)
        self._dev = {s: 0.0 for s in NORMAL}  # écart AR(1) à la moyenne
        self._frozen: float | None = None
        self._load = self.load                 # charge réelle (suit la consigne en ~3 s)
        self._temp = self._temp_target(self.load)

    def set_load(self, load: float) -> None:
        self.load = max(0.0, float(load))

    @staticmethod
    def _on(load: float) -> float:
        return float(np.clip(load / 0.2, 0, 1))  # 0 = moteur arrêté, 1 = en marche

    def _temp_target(self, load: float) -> dict[str, float]:
        on = self._on(load)
        return {"Temperature": AMBIENT_MOTOR + (NORMAL["Temperature"][0] - AMBIENT_MOTOR) * on * (0.75 + 0.25 * load),
                "Thermocouple": AMBIENT_FLUID + on * (NORMAL["Thermocouple"][0] - AMBIENT_FLUID + (load - 1))}

    def _means(self) -> dict[str, float]:
        """Valeurs moyennes au régime actuel (identiques au tableau NORMAL à charge 1)."""
        L, on = self._load, self._on(self._load)
        m = {s: v[0] for s, v in NORMAL.items()}
        m["Volume Flow RateRMS"] *= L
        m["Current"] *= 0.35 * on + 0.65 * L
        m["Pressure"] *= on
        for s in ("Accelerometer1RMS", "Accelerometer2RMS"):
            m[s] *= 0.15 + 0.85 * on * (0.8 + 0.2 * L)
        m.update(self._temp)
        return m

    def add_fault(self, kind: str, start: int, duration: int, intensity: float = 1.0) -> Fault:
        if kind not in FAULTS:
            raise ValueError(f"Panne inconnue : {kind!r}. Choix : {', '.join(FAULTS)}")
        fault = Fault(kind, start, duration, intensity)
        self.faults.append(fault)
        return fault

    def failed(self) -> bool:
        """Vrai quand une usure a atteint la panne."""
        return any(f.kind in WEAR and f.level(self.t) >= f.intensity for f in self.faults)

    def active_faults(self) -> dict[str, float]:
        return {f.kind: lvl for f in self.faults if (lvl := f.level(self.t)) > 0}

    def step(self) -> dict[str, float]:
        """Mesures de la seconde courante, puis avance d'une seconde."""
        # régime : la charge suit la consigne (constante de temps 3 s), les températures
        # suivent leur cible avec 5 min (moteur) et 15 min (fluide) de retard
        self._load += (self.load - self._load) * (1 - np.exp(-self.dt / 3))
        target = self._temp_target(self._load)
        for s, tau in (("Temperature", 300), ("Thermocouple", 900)):
            self._temp[s] += (target[s] - self._temp[s]) * (1 - np.exp(-self.dt / tau))
        means, noise = self._means(), 0.1 + 0.9 * self._on(self._load)
        values = {}
        for s, (_, std, phi) in NORMAL.items():
            # bruit AR(1) dont l'écart-type stationnaire vaut `std` (réduit à l'arrêt)
            self._dev[s] = phi * self._dev[s] + self.rng.normal(0, std * np.sqrt(1 - phi ** 2))
            values[s] = means[s] + self._dev[s] * (noise if s in MECHANICAL else 1.0)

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
        if v := f.get("roulement"):  # à v = 1 : vibrations à leur limite critique
            values["Accelerometer1RMS"] += 0.0874 * v
            values["Accelerometer2RMS"] += 0.0816 * v
            values["Temperature"] += 6 * v
        if v := f.get("encrassement"):  # à v = 1 : débit à sa limite basse (90 L/min)
            values["Volume Flow RateRMS"] -= 35.24 * v
            values["Pressure"] += 0.8 * v
            values["Current"] -= 0.3 * v
        if f.get("capteur"):
            if self._frozen is None:
                self._frozen = values["Pressure"]
            values["Pressure"] = self._frozen
        else:
            self._frozen = None

        self.t += 1
        return {k: round(float(x), 4) for k, x in values.items()}
