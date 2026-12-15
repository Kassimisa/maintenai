"""Chemins et paramètres partagés du projet."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SKAB_DIR = DATA_DIR / "skab"
MANUALS_DIR = DATA_DIR / "manuals"
INDEX_DIR = DATA_DIR / "index"
MODELS_DIR = ROOT / "models"
RESULTS_DIR = ROOT / "results"

# Capteurs SKAB (pompe à eau du banc d'essai Skoltech)
SENSORS = [
    "Accelerometer1RMS",
    "Accelerometer2RMS",
    "Current",
    "Pressure",
    "Temperature",
    "Thermocouple",
    "Voltage",
    "Volume Flow RateRMS",
]

# Libellés lisibles pour l'interface
SENSOR_LABELS = {
    "Accelerometer1RMS": "Vibration 1 (g)",
    "Accelerometer2RMS": "Vibration 2 (g)",
    "Current": "Courant moteur (A)",
    "Pressure": "Pression (bar)",
    "Temperature": "Température moteur (°C)",
    "Thermocouple": "Température fluide (°C)",
    "Voltage": "Tension (V)",
    "Volume Flow RateRMS": "Débit (L/min)",
}

# Limites critiques (bas, haut) : au-delà, la machine est considérée en panne. Valeurs pour la
# pompe du banc SKAB ; sur une vraie machine, prendre celles du constructeur ou des normes
# (ISO 10816 pour les vibrations, classe d'isolation du moteur pour la température…).
# Un capteur absent de cette table reçoit une limite apprise : normale ± 8 écarts-types.
CRITICAL_LIMITS = {
    "Accelerometer1RMS": (None, 0.30),
    "Accelerometer2RMS": (None, 0.35),
    "Current": (None, 4.0),
    "Pressure": (None, 2.5),
    "Temperature": (None, 105.0),
    "Thermocouple": (None, 45.0),
    "Voltage": (200.0, 255.0),
    "Volume Flow RateRMS": (90.0, None),
}

# Régimes de marche : capteurs qui suivent la charge de la machine (servent à reconnaître
# « arrêt », « charge réduite », « nominal »…). Capteurs lents : températures, qui mettent
# plusieurs minutes à se stabiliser après un changement de régime.
LOAD_SENSORS = ("Volume Flow RateRMS", "Current")
SLOW_SENSORS = ("Temperature", "Thermocouple")

# Assistant IA (Ollama en local)
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
CHAT_MODEL = os.getenv("MAINTENAI_CHAT_MODEL", "qwen3.5:9b")
EMBED_MODEL = os.getenv("MAINTENAI_EMBED_MODEL", "nomic-embed-text")
