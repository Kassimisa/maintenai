"""Connaissance réelle : les tableaux de dépannage officiels des constructeurs, ligne par ligne.

Sources (documents officiels des constructeurs, dans data/manuals/) :
  - Grundfos NK, NKG : « 12. Fault finding the product », pages 44 à 46 (pompes centrifuges) ;
  - Grundfos CR, CRI, CRN : « 10. Fault finding the product », pages 35-36 (pompes multicellulaires) ;
  - Goulds VIC : « Troubleshooting », pages 24-25 (pompes verticales) ;
  - WEG moteurs asynchrones, ligne M : « Table 10.1 Abnormalities, causes and solutions », pages 53-54 ;
  - ABB moteurs basse tension : « 9. Troubleshooting », pages 19-20 ;
  - SKF « Bearing damage and failure analysis » : modes de défaillance ISO 15243, pages 44-63.

Chaque ligne du tableau constructeur (défaut → cause → remède) est reliée à une cause de la base
de connaissances (kb.CAUSES). Cela sert à :
  1. vérifier la base : chaque lien constructeur « défaut → cause » doit exister dans kb.py
     (fonction `alignment`, testée automatiquement) ;
  2. citer le constructeur dans chaque diagnostic (« Confirmé par le manuel Grundfos, p. 45 ») ;
  3. lister honnêtement ce que la base ne couvre pas encore (cause = None).
"""
from maintenai.assistant.kb import CAUSES

DOCS = {
    "NK": {"file": "Grundfos_NK-NKG_pompe_installation_et_utilisation.pdf", "title": "Grundfos NK/NKG (pompe)"},
    "WEG": {"file": "WEG_moteur_asynchrone_installation_et_maintenance.pdf", "title": "WEG moteur asynchrone"},
    "CR": {"file": "Grundfos_CR-CRI-CRN_pompe_multicellulaire_installation_et_utilisation.pdf",
           "title": "Grundfos CR/CRI/CRN (pompe multicellulaire)"},
    "ABB": {"file": "ABB_moteur_basse_tension_installation_et_maintenance.pdf", "title": "ABB moteur basse tension"},
    "VIC": {"file": "Goulds_VIC_pompe_verticale_installation_et_maintenance.pdf", "title": "Goulds VIC (pompe verticale)"},
    "SKF": {"file": "SKF_roulements_analyse_des_defaillances.pdf", "title": "SKF analyse des défaillances de roulements"},
}

# (document, page, défaut constructeur, symptômes kb du défaut)
FAULTS = {
    "NK1": ("NK", 44, "The pump delivers no or too little liquid", ["debit"]),
    "NK2": ("NK", 45, "The motor-protective circuit breaker has tripped (motor overloaded)", ["courant"]),
    "NK3": ("NK", 45, "The pump makes too much noise, runs unevenly and vibrates", ["bruit", "vibration"]),
    "NK4": ("NK", 45, "The pump, connections, shaft seal or stuffing box are leaking", ["fuite"]),
    "NK5": ("NK", 46, "The temperature in the pump or motor is too high", ["surchauffe"]),
    "NK6": ("NK", 46, "Oil is leaking from the bearing bracket", ["fuite"]),
    "WEG1": ("WEG", 53, "The motor does not start (coupled or uncoupled)", ["demarrage"]),
    "WEG2": ("WEG", 53, "The motor starts with no load but fails or starts slowly under load", ["demarrage", "courant"]),
    "WEG3": ("WEG", 53, "When coupled there is noise; when uncoupled the noise disappears", ["bruit", "vibration"]),
    "WEG4": ("WEG", 53, "Hot spots in the stator or rotor winding", ["surchauffe"]),
    "WEG5": ("WEG", 54, "Stator winding becomes very hot under load", ["surchauffe"]),
    "WEG6": ("WEG", 54, "Noisy operation when uncoupled", ["bruit", "vibration"]),
    "CR1": ("CR", 35, "The motor does not run when started", ["demarrage"]),
    "CR2": ("CR", 35, "The motor-protective circuit breaker trips immediately at switch-on", ["courant", "demarrage"]),
    "CR3": ("CR", 35, "The motor-protective circuit breaker trips occasionally", ["courant"]),
    "CR5": ("CR", 35, "The pump performance is not constant", ["debit", "pression"]),
    "CR6": ("CR", 36, "The pump runs but gives no water", ["debit"]),
    "CR8": ("CR", 36, "There is leakage from the shaft seal", ["fuite"]),
    "CR9": ("CR", 36, "The motor produces unexpected noise", ["bruit"]),
    "ABB1": ("ABB", 19, "Motor fails to start", ["demarrage"]),
    "ABB2": ("ABB", 19, "Motor stalls", ["demarrage", "courant"]),
    "ABB3": ("ABB", 20, "Motor takes too long to accelerate and/or draws high current", ["courant", "demarrage"]),
    "ABB4": ("ABB", 20, "Wrong rotation direction", ["debit"]),
    "ABB5": ("ABB", 20, "Motor overheats while running", ["surchauffe"]),
    "ABB6": ("ABB", 20, "Motor vibrates", ["vibration"]),
    "ABB7": ("ABB", 20, "Scraping noise", ["bruit"]),
    "ABB8": ("ABB", 20, "Noisy operation", ["bruit"]),
    "ABB9": ("ABB", 20, "Hot bearings", ["surchauffe"]),
    "VIC1": ("VIC", 24, "Pump does not start", ["demarrage"]),
    "VIC2": ("VIC", 24, "No liquid delivered", ["debit"]),
    "VIC3": ("VIC", 24, "Not enough liquid", ["debit"]),
    "VIC5": ("VIC", 24, "Pump works for a while and quits", ["courant", "debit"]),
    "VIC6": ("VIC", 25, "Pump takes too much power", ["courant"]),
    "VIC7": ("VIC", 25, "Pump is too noisy", ["bruit"]),
    "VIC8": ("VIC", 25, "Excessive vibrations", ["vibration"]),
    "VIC9": ("VIC", 25, "Pump leaks excessively at stuffing box", ["fuite"]),
    "VIC10": ("VIC", 25, "Stuffing box is overheating", ["surchauffe"]),
    "SKF1": ("SKF", 44, "Bearing damage: surface initiated fatigue (noise, vibration, heat)", ["vibration", "bruit", "surchauffe"]),
    "SKF2": ("SKF", 50, "Bearing damage: moisture corrosion", ["vibration", "bruit"]),
    "SKF3": ("SKF", 53, "Bearing damage: electrical erosion", ["vibration", "bruit"]),
    "SKF4": ("SKF", 56, "Bearing damage: overload deformation", ["vibration", "bruit"]),
    "SKF5": ("SKF", 63, "Bearing damage: spalling on one side of the raceway", ["vibration", "bruit"]),
}

# (défaut, repère, cause constructeur, remède constructeur, cause kb ou None si non couverte)
ENTRIES = [
    ("NK1", "a", "Wrong electrical connection (e.g. two phases)", "Check the electrical connection", "alimentation"),
    ("NK1", "b", "Wrong direction of rotation", "Interchange two phases of the power supply", "alimentation"),
    ("NK1", "c", "Air in the inlet pipe", "Vent and fill the inlet pipe and pump", "air"),
    ("NK1", "d", "Counterpressure too high", "Set the duty point per the data sheet; check for impurities", "vanne"),
    ("NK1", "e", "Inlet pressure too low", "Increase inlet liquid level; open the inlet isolating valve", "cavitation"),
    ("NK1", "f", "Inlet pipe or impeller blocked by impurities", "Clean the inlet pipe or pump", "filtre"),
    ("NK1", "g", "Pump draws in air through a defective seal", "Check and replace pipe, housing and shaft seals", "air"),
    ("NK1", "h", "Pump draws in air due to low liquid level", "Increase and stabilise the inlet liquid level", "air"),
    ("NK2", "a", "Pump blocked by impurities", "Clean the pump", "desequilibre"),
    ("NK2", "b", "Pump running above rated duty point", "Set the duty point per the data sheet", "surcharge"),
    ("NK2", "c", "Liquid density or viscosity higher than specified", "Reduce the flow or fit a more powerful motor", "surcharge"),
    ("NK2", "d", "Motor-protective circuit breaker set incorrectly", "Check the setting; replace if necessary", "alimentation"),
    ("NK2", "e", "Motor runs on two phases", "Check the electrical connection; replace a defective fuse", "alimentation"),
    ("NK3", "a", "Inlet pressure too low: the pump cavitates", "Increase inlet liquid level; open the inlet valve", "cavitation"),
    ("NK3", "b", "Air in the inlet pipe or pump", "Vent and fill the inlet pipe or pump", "air"),
    ("NK3", "c", "Counterpressure lower than specified", "Set the duty point per the data sheet", "surcharge"),
    ("NK3", "d", "Pump draws in air due to low liquid level", "Increase and stabilise the inlet liquid level", "air"),
    ("NK3", "e", "Impeller out of balance or blades clogged", "Clean and check the impeller", "desequilibre"),
    ("NK3", "f", "Inner parts worn", "Replace the defective parts", "roue"),
    ("NK3", "g", "Pump stressed by the pipes", "Mount the pump stress-free; support the pipes", "alignement"),
    ("NK3", "h", "Bearings defective", "Replace the bearings", "roulements"),
    ("NK3", "i", "Motor fan defective", "Replace the fan", "ventilation"),
    ("NK3", "j", "Coupling defective", "Replace and align the coupling", "alignement"),
    ("NK3", "k", "Foreign bodies in the pump", "Clean the pump", "desequilibre"),
    ("NK3", "l", "Frequency converter operation", "See frequency converter operation", "alimentation"),
    ("NK4", "a", "Pump stressed by the pipes: leaks at housing or connections", "Mount stress-free; support the pipes", "tuyauterie"),
    ("NK4", "b", "Pump housing gaskets or connection gaskets defective", "Replace the gaskets", "tuyauterie"),
    ("NK4", "c", "Mechanical shaft seal dirty or stuck together", "Check and clean the shaft seal", "garniture"),
    ("NK4", "d", "Mechanical shaft seal defective", "Replace the mechanical shaft seal", "garniture"),
    ("NK4", "e", "Stuffing box defective", "Retighten, repair or replace the stuffing box", "garniture"),
    ("NK4", "f", "Shaft surface or shaft sleeve defective", "Replace the shaft or sleeve and the packing rings", "garniture"),
    ("NK5", "a", "Air in the inlet pipe or pump", "Vent the inlet pipe or pump and replenish", "air"),
    ("NK5", "b", "Inlet pressure too low", "Increase inlet liquid level; open the inlet valve", "cavitation"),
    ("NK5", "c", "Bearings with too little, too much or unsuitable lubricant", "Replenish, reduce or replace the lubricant", "roulements"),
    ("NK5", "d", "Pump with bearing seat stressed by the pipes", "Mount stress-free; check coupling alignment", "alignement"),
    ("NK5", "e", "Axial pressure too high", "Check impeller relief holes and inlet lock rings", "roulements"),
    ("NK5", "f", "Motor-protective circuit breaker defective or set incorrectly", "Check the setting; replace if necessary", "alimentation"),
    ("NK5", "g", "Motor overloaded", "Reduce the flow rate", "surcharge"),
    ("NK6", "b", "Oil seals defective", "Replace the oil seals", "roulements"),
    ("WEG1", "-", "Power cables interrupted, no voltage", "Check the control panel, cables and terminals", "alimentation"),
    ("WEG1", "-", "Rotor locked", "Unlock the rotor", "surcharge"),
    ("WEG1", "-", "Bearing damaged", "Replace the bearing", "roulements"),
    ("WEG2", "-", "Load torque too high during start", "Do not load the driven machine during the start", "surcharge"),
    ("WEG2", "-", "Supply voltage too low or high voltage drop", "Measure and correct the voltage; check the installation sizing", "alimentation"),
    ("WEG2", "-", "Rotor bar faulty or interrupted", "Check and repair the rotor winding", "bobinage"),
    ("WEG3", "-", "Defect in the coupling or the driven machine", "Check the transmission, coupling and alignment", "alignement"),
    ("WEG3", "-", "Base not aligned or not level", "Align and level motor and driven machine", "fixations"),
    ("WEG3", "-", "Faulty balancing of the components", "Perform new balancing", "desequilibre"),
    ("WEG3", "-", "Wrong rotation direction of the motor", "Invert the connection of two phases", "alimentation"),
    ("WEG4", "-", "Short-circuit between turns, interrupted wires or faulty connection", "Rewind or redo the connection", "bobinage"),
    ("WEG5", "-", "Fans turning the wrong way", "Correct the rotation direction of the fans", "ventilation"),
    ("WEG5", "-", "Insufficient cooling: dirty air channels, clogged ducts or filter", "Clean the air channels and filter", "ventilation"),
    ("WEG5", "-", "Overload", "Measure the stator current; reduce the load", "surcharge"),
    ("WEG5", "-", "Too many starts or inertia too high", "Reduce the number of starts", "surcharge"),
    ("WEG5", "-", "Voltage too high or too low", "Keep voltage within 110 % of rated; check the voltage drop", "alimentation"),
    ("WEG5", "-", "Interruption in a cable or phase, supply unbalance", "Measure the current in all phases and correct", "alimentation"),
    ("WEG5", "-", "Rotor drags against the stator", "Check airgap, vibration and bearing condition", "roulements"),
    ("WEG5", "-", "Dirty windings", "Clean", "ventilation"),
    ("WEG6", "-", "Unbalance", "Perform new balancing", "desequilibre"),
    ("WEG6", "-", "Interruption in one phase of the stator winding", "Measure the current of all cables", "alimentation"),
    ("WEG6", "-", "Fastening screws loose", "Retighten and lock the screws", "fixations"),
    ("WEG6", "-", "Resonance in the foundation or deformed motor frame", "Adjust the foundation; check base flatness", "fixations"),
    ("WEG6", "-", "Bent shaft", "Check rotor balancing and eccentricity", "desequilibre"),
    ("WEG6", "-", "Uneven airgap from shaft warping or bearing wear", "Check shaft warping or bearing wear", "roulements"),
    ("CR1", "-", "Power supply failure", "Connect the power supply", "alimentation"),
    ("CR1", "-", "One or more fuses blown", "Replace the fuses", "alimentation"),
    ("CR1", "-", "Motor-protective circuit breaker has tripped", "Reset the motor-protective circuit breaker", "alimentation"),
    ("CR1", "-", "Thermal protection has tripped", "Reactivate the thermal protection", "surcharge"),
    ("CR1", "-", "Breaker contacts not making contact or coil faulty", "Replace the contacts or the magnetic coil", "alimentation"),
    ("CR1", "-", "Control circuit defective", "Repair the control circuit", "alimentation"),
    ("CR1", "-", "Motor defective", "Replace the motor", "bobinage"),
    ("CR2", "-", "Cable connection loose or faulty", "Fasten or replace the cable connection", "alimentation"),
    ("CR2", "-", "Motor winding defective", "Replace the motor", "bobinage"),
    ("CR2", "-", "Pump mechanically blocked", "Remove the mechanical blocking of the pump", "surcharge"),
    ("CR2", "-", "Overload setting of the breaker too low", "Set the motor-protective circuit breaker correctly", "alimentation"),
    ("CR3", "-", "Low voltage at peak times", "Ensure a constant power supply", "alimentation"),
    ("CR5", "-", "Pump inlet pressure too low", "Check the inlet conditions; check for cavitation", "cavitation"),
    ("CR5", "-", "Inlet pipe or pump partly blocked by impurities", "Clean the inlet pipe or pump", "filtre"),
    ("CR5", "-", "Pump draws in air", "Check the inlet conditions", "air"),
    ("CR6", "-", "Inlet pipe or pump blocked by impurities", "Clean the inlet pipe or pump", "filtre"),
    ("CR6", "-", "Foot or non-return valve blocked closed", "Repair the foot or non-return valve", "vanne"),
    ("CR6", "-", "Leakage in the inlet pipe", "Repair the inlet pipe", "air"),
    ("CR6", "-", "Air in the inlet pipe or pump", "Check the inlet conditions", "air"),
    ("CR6", "-", "Motor runs in the wrong direction", "Change the direction of rotation", "alimentation"),
    ("CR8", "-", "Shaft seal defective", "Replace the shaft seal", "garniture"),
    ("CR9", "-", "Insufficient inlet pressure: cavitation", "Check the inlet conditions", "cavitation"),
    ("CR9", "-", "Incorrect pump shaft position causing friction", "Adjust the pump shaft", "surcharge"),
    ("CR9", "-", "Frequency converter operation", "Protect against voltage peaks; fit an output filter", "alimentation"),
    ("ABB1", "-", "Blown fuses", "Replace fuses with proper type and rating", "alimentation"),
    ("ABB1", "-", "Overload trips", "Check and reset the overload in the starter", "surcharge"),
    ("ABB1", "-", "Improper power supply or line connections", "Check supply and connections against the rating plate", "alimentation"),
    ("ABB1", "-", "Open circuit in winding or control switch (humming)", "Check loose wiring and control contacts", "alimentation"),
    ("ABB1", "-", "Mechanical failure", "Check motor and drive turn freely; check bearings and lubrication", "roulements"),
    ("ABB1", "-", "Short-circuited stator or poor coil connection", "Motor must be rewound", "bobinage"),
    ("ABB1", "-", "Rotor defective", "Look for broken bars or end rings", "bobinage"),
    ("ABB2", "-", "One phase may be open", "Check lines for open phase", "alimentation"),
    ("ABB2", "-", "Overload or wrong application", "Reduce load; change type or size", "surcharge"),
    ("ABB2", "-", "Low voltage", "Maintain rating plate voltage; check connection", "alimentation"),
    ("ABB3", "-", "Excessive load", "Reduce load", "surcharge"),
    ("ABB3", "-", "Low voltage during start", "Check for high resistance and cable size", "alimentation"),
    ("ABB3", "-", "Defective squirrel cage rotor", "Replace with new rotor", "bobinage"),
    ("ABB4", "-", "Wrong sequence of phases", "Reverse connections at motor or switchboard", "alimentation"),
    ("ABB5", "-", "Overload", "Reduce load", "surcharge"),
    ("ABB5", "-", "Frame or ventilation openings full of dirt", "Open vent holes; check the stream of air", "ventilation"),
    ("ABB5", "-", "One phase open or unbalanced terminal voltage", "Check leads, connections and transformers", "alimentation"),
    ("ABB5", "-", "Grounded coil", "Motor must be rewound", "bobinage"),
    ("ABB6", "-", "Motor misaligned", "Realign", "alignement"),
    ("ABB6", "-", "Weak support", "Strengthen base", "fixations"),
    ("ABB6", "-", "Coupling or driven equipment out of balance", "Balance coupling or driven equipment", "desequilibre"),
    ("ABB6", "-", "Defective bearings or bearings not in line", "Replace or repair bearings", "roulements"),
    ("ABB6", "-", "Balancing weights shifted", "Rebalance motor", "desequilibre"),
    ("ABB6", "-", "Polyphase motor running single phase", "Check for open circuit", "alimentation"),
    ("ABB6", "-", "Excessive end play", "Adjust bearing or add shim", "roulements"),
    ("ABB7", "-", "Fan rubbing end shield or fan cover", "Correct fan mounting", "ventilation"),
    ("ABB7", "-", "Loose on bedplate", "Tighten holding bolts", "fixations"),
    ("ABB8", "-", "Air gap not uniform", "Check end shield fits or bearing fits", "roulements"),
    ("ABB8", "-", "Rotor unbalance", "Rebalance rotor", "desequilibre"),
    ("ABB9", "-", "Bent shaft, excessive belt pull or misalignment", "Straighten shaft; correct belt and alignment", "alignement"),
    ("ABB9", "-", "Insufficient, deteriorated or excess grease", "Maintain proper quality and amount of grease", "roulements"),
    ("ABB9", "-", "Overloaded bearing, broken ball or rough races", "Check alignment and thrust; replace bearing", "roulements"),
    ("VIC1", "A", "Electrical circuit open or not completed", "Check circuit and correct", "alimentation"),
    ("VIC1", "B", "Improper lateral adjustment: impeller on bottom", "Reset impeller adjustment", "surcharge"),
    ("VIC1", "C", "Low voltage supplied to electric driver", "Check wiring and full voltage", "alimentation"),
    ("VIC1", "D", "Defective motor", "Consult factory", "bobinage"),
    ("VIC2", "A", "Discharge valve closed", "Be sure the discharge valve is fully open", "vanne"),
    ("VIC2", "B", "Speed too low / reduced voltage", "Check RPM, voltage and amps", "alimentation"),
    ("VIC2", "C", "Damaged bowl assembly, broken or disconnected shaft", "Pull pump and repair damaged components", "roue"),
    ("VIC2", "E", "Barrel or discharge head not properly vented", "Open vent", "air"),
    ("VIC2", "F", "Suction valve closed", "Confirm valve position", "vanne"),
    ("VIC3", "B", "Cavitation: insufficient NPSH available", "Lower the bowl assembly", "cavitation"),
    ("VIC3", "C", "Impellers adjusted too high", "Readjust impellers", "roue"),
    ("VIC3", "D", "Air or gas in the water", "Lower pump or throttle discharge", "air"),
    ("VIC3", "E", "Excessive pump wear", "Pull pump and repair", "roue"),
    ("VIC3", "F", "Suction valve partially open", "Confirm valve position", "vanne"),
    ("VIC5", "A", "Excessive horsepower required", "Use larger driver", "surcharge"),
    ("VIC5", "B", "Liquid viscosity or specific gravity higher than designed", "Test the liquid", "surcharge"),
    ("VIC5", "C", "Mechanical failure of critical parts (bearings, impellers)", "Check bearings and impellers", "roulements"),
    ("VIC5", "D", "Suction strainer clogged", "Pull pump and clean the strainer", "filtre"),
    ("VIC5", "E", "Misalignment", "Realign pump and driver", "alignement"),
    ("VIC6", "A", "Damaged impeller", "Inspect, replace if damaged", "roue"),
    ("VIC6", "B", "Foreign object lodged between impeller and bowl", "Remove object", "desequilibre"),
    ("VIC6", "C", "Specific gravity or viscosity too high", "Test liquid", "surcharge"),
    ("VIC6", "E", "Defective bearing", "Replace bearing; check shaft for scoring", "roulements"),
    ("VIC6", "F", "Packing too tight", "Release gland pressure", "garniture"),
    ("VIC7", "A", "Cavitation", "Insufficient NPSH: see item 3", "cavitation"),
    ("VIC7", "B", "Bent shaft", "Straighten as required", "desequilibre"),
    ("VIC7", "D", "Bearings worn out", "Replace bearings", "roulements"),
    ("VIC7", "E", "Resonance", "Check piping strain; consult factory", "fixations"),
    ("VIC8", "A", "Coupling misalignment or piping strain", "Analyse vibration frequency; realign", "alignement"),
    ("VIC8", "A", "Impeller unbalance", "Analyse vibration frequency; disassemble", "desequilibre"),
    ("VIC8", "A", "Worn bearings", "Analyse vibration frequency; replace", "roulements"),
    ("VIC8", "A", "Cavitation", "Analyse vibration frequency", "cavitation"),
    ("VIC8", "C", "Bent shaft", "Straighten as required", "desequilibre"),
    ("VIC9", "A", "Defective or wrong type of packing", "Replace the packing", "garniture"),
    ("VIC10", "A", "Packing too tight, not lubricated or improperly packed", "Release gland pressure; repack", "garniture"),
    ("SKF1", "-", "Inadequate lubrication (surface distress, spalling)", "Check lubricant type, quantity and relubrication interval", "roulements"),
    ("SKF2", "-", "Moisture or aggressive liquid entering through ineffective sealing", "Improve sealing; protect the lubricant", "roulements"),
    ("SKF3", "-", "Electric current passing through the bearing", "Insulated bearings, shaft grounding, VFD filters", "roulements"),
    ("SKF4", "-", "Static overload, shock loads or improper handling", "Correct mounting tools and handling", "roulements"),
    ("SKF5", "-", "Misalignment causing edge loading", "Check and correct shaft alignment", "alignement"),
]

LINK = 0.15   # en dessous, la base ne relie pas vraiment la cause au symptôme


def _ref(fault: str, letter: str, cause_en: str, remedy: str) -> dict:
    doc, page, fault_en, _ = FAULTS[fault]
    return {"source": DOCS[doc]["file"], "title": DOCS[doc]["title"], "page": page,
            "fault": fault_en, "item": letter, "cause": cause_en, "remedy": remedy}


def sources(cause: str, symptoms=()) -> list[dict]:
    """Lignes constructeur qui confirment cette cause ; celles qui partagent un symptôme décrit d'abord."""
    rows = []
    for fault, letter, cause_en, remedy, kb in ENTRIES:
        if kb != cause:
            continue
        shared = len(set(FAULTS[fault][3]) & set(symptoms))
        rows.append((-shared, fault, _ref(fault, letter, cause_en, remedy)))
    rows.sort(key=lambda r: (r[0], r[1]))
    return [r[2] for r in rows]


def alignment() -> dict:
    """Compare la base de connaissances aux tableaux constructeurs.

    Une ligne est « alignée » si la cause kb est liée (probabilité ≥ LINK) à au moins un symptôme du défaut.
    """
    aligned, missing, gaps = [], [], []
    for fault, letter, cause_en, remedy, kb in ENTRIES:
        if kb is None:
            gaps.append(_ref(fault, letter, cause_en, remedy))
            continue
        probs = CAUSES[kb]["symptoms"]
        (aligned if any(probs.get(s, 0) >= LINK for s in FAULTS[fault][3]) else missing).append((fault, letter, kb))
    return {"lines": len(ENTRIES), "aligned": aligned, "missing": missing, "gaps": gaps,
            "covered_causes": sorted({e[4] for e in ENTRIES if e[4]}),
            "unconfirmed_causes": sorted(set(CAUSES) - {e[4] for e in ENTRIES if e[4]})}


if __name__ == "__main__":
    a = alignment()
    print(f"{a['lines']} lignes constructeur · alignées : {len(a['aligned'])} · liens manquants : {len(a['missing'])} "
          f"· non couvertes : {len(a['gaps'])}")
    for m in a["missing"]:
        print("  manquant :", m)
    for g in a["gaps"]:
        print("  non couvert :", g["title"], "p.", g["page"], "·", g["cause"])
    print("causes kb sans confirmation constructeur :", a["unconfirmed_causes"])
