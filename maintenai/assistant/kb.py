"""Base de connaissances du diagnostic guidé : pompe centrifuge entraînée par moteur électrique.

Trois listes :
- SYMPTOMS  : ce que le technicien décrit (mots-clés tolérants aux fautes) et les capteurs
              de MaintenAI qui les signalent ;
- CAUSES    : les causes possibles, la probabilité de chaque symptôme pour cette cause,
              la procédure de réparation et les consignes de sécurité ; `en` = termes anglais
              pour retrouver la bonne page dans les manuels constructeurs (souvent en anglais) ;
- QUESTIONS : les vérifications à poser au technicien. `yes[c]` = probabilité que la réponse
              soit « oui » si la cause c est la bonne ; les autres causes prennent `other`.
              `detect` : expressions qui répondent déjà « oui » quand le technicien les écrit
              (« bruit de gravier » répond à la question sur le gravier).

Les probabilités viennent des tableaux de dépannage classiques des constructeurs de pompes
(Hydraulic Institute, guides de dépannage des pompes centrifuges) ; elles servent à classer les
causes et à choisir la question la plus utile, pas à donner une probabilité exacte.
Pour une autre famille de machines, on ajoute ses symptômes, causes et questions ici.
"""

SYMPTOMS = {
    "vibration": {
        "label": "Vibrations anormales",
        "words": ["vibr", "tremble", "secou", "oscill", "trepid", "vibar", "virb",
                  # anglais (comptes rendus d'intervention)
                  "vibrat", "shak", "wobbl"],
        "sensors": ["Accelerometer1RMS", "Accelerometer2RMS"],
    },
    "bruit": {
        "label": "Bruit anormal",
        "words": ["bruit", "bruy", "grince", "claqu", "cogn", "siffl", "gravier", "crepit", "ronfl",
                  "grond", "craqu", "son bizarre", "son anormal", "fait du son", "brui", "brit",
                  # anglais (comptes rendus d'intervention)
                  "noise", "noisy", "squeal", "knock", "rattl", "grind", "whine", "growl", "scream", "squeel", "sound"],
        "sensors": [],
    },
    "debit": {
        "label": "Débit faible ou nul",
        "words": ["debit", "debi", "ne debite", "pas d'eau", "pas de liquide", "moins d'eau", "ne pompe",
                  "pompe plus", "aspire pas", "n'aspire", "desamorc", "pas assez", "faible debit",
                  "rien ne sort", "ne sort", "coule peu",
                  # anglais (comptes rendus d'intervention)
                  "low flow", "no flow", "not pumping", "no output", "low output", "not delivering", "lost prime", "not priming", "won't prime", "no suction", "no delivery", "low delivery", "not keeping up", "pumping issue", "underperform", "not efficient", "poor flow", "restricted", "struggling", "lagging", "running slow", "too slow", "unable to reach", "not high enough"],
        "sensors": ["Volume Flow RateRMS"],
    },
    "pression": {
        "label": "Pression anormale",
        "words": ["pression", "presion", "pressio", "manometre", "bar ",
                  # anglais (comptes rendus d'intervention)
                  "pressure", "low press", "high press", "no press"],
        "sensors": ["Pressure"],
    },
    "surchauffe": {
        "label": "Échauffement / surchauffe",
        "words": ["chauf", "chaud", "temperat", "brul", "fum", "tres chaud", "surchau", "temperatur", "chofe",
                  # anglais (comptes rendus d'intervention)
                  "overheat", "over heat", "over-heat", " hot", "high temp", "temp high", "temperature", "burnt", "burning", "smok", "boil", "fire"],
        "sensors": ["Temperature", "Thermocouple"],
    },
    "fuite": {
        "label": "Fuite",
        "words": ["fuit", "fuite", "goutt", "coule", "suint", "mouill", "flaque", "perd de l'eau", "perd du",
                  # anglais (comptes rendus d'intervention)
                  "leak", "lkg", "weep", "seep", "drip", "spray", "spewing", "pissing", "dripping", "oil on", "fluid on", "spill", "overflow", "over flow", "packing", "leaking", "losing oil", "losing water", "losing fluid", "constantly losing"],
        "sensors": [],
    },
    "courant": {
        "label": "Courant élevé / déclenchements",
        "words": ["courant", "intensit", "ampere", "disjonct", "saute", "declench", "consomm", "thermique",
                  "relais", "fusible", "electri",
                  # anglais (comptes rendus d'intervention)
                  " trip", "tripping", "electrical", "overload", "amps", "current", "fuse", "breaker", "short circuit", "no power", "earth fault", "power issue", "shorted", "shorting", "earth", "phase", "not charging", "surging"],
        "sensors": ["Current", "Voltage"],
    },
    "demarrage": {
        "label": "Ne démarre pas / démarrage difficile",
        "words": ["demarre pas", "ne demarre", "demarre mal", "demarrage", "tourne pas", "ne tourne",
                  "se lance pas", "bloque", "coince", "arrete tout seul", "s'arrete", "demare",
                  # anglais (comptes rendus d'intervention)
                  "won't start", "wont start", "will not start", "not start", "no start", "fail to start", "failed to start", "seized", "jammed", "not turning", "won't turn", "wont turn", "not running", "won't run", "wont run", "u/s", "unserviceable", "inop", "not engaging", "unable to run", "cannot run", "failing to start", "unresponsive", "won't reset", "wont reset", "won't work", "wont work", "will not restart", "won't rotate", "wont rotate", "starting issue", "not kicking in"],
        "sensors": [],
    },
    "mesure": {
        "label": "Mesure incohérente (capteur)",
        "words": ["capteur", "valeur bizarre", "affiche", "mesure fausse", "valeur fausse", "valeur bloquee",
                  "ne bouge plus", "fige", "sonde",
                  # anglais (comptes rendus d'intervention)
                  "sensor", "gauge", "reading", "indicat", "sender", "transducer", "faulty switch", "alarm faulty", "no reading", "signal", "calibrat", "false high", "false low", "not accurate", "wrong range", "not reading", "indication", "erratic", "eratic", "alarming"],
        "sensors": [],
    },
}

CAUSES = {
    "vanne": {
        "label": "Vanne partiellement fermée ou bloquée",
        "en": "valve partly closed blocked, isolating valve, discharge valve, low flow",
        "symptoms": {"debit": 0.9, "pression": 0.6, "surchauffe": 0.2, "bruit": 0.15},
        "steps": [
            "Vérifier la position de toutes les vannes de la ligne (aspiration et refoulement).",
            "Ouvrir complètement la vanne fermée par erreur.",
            "Si la vanne est grippée ou ne s'ouvre pas : consigner la ligne, la vidanger et réviser ou remplacer la vanne.",
            "Contrôler sur le tableau de bord que le débit et la pression reviennent à la normale.",
        ],
        "safety": "Consigner la pompe et isoler la ligne avant de démonter une vanne.",
        "minutes": 20,
    },
    "filtre": {
        "label": "Filtre ou crépine d'aspiration colmaté",
        "en": "clogged strainer filter inlet, suction blocked, low flow",
        "symptoms": {"debit": 0.9, "pression": 0.5, "bruit": 0.4, "vibration": 0.3},
        "steps": [
            "Consigner la pompe et fermer les vannes d'isolement autour du filtre.",
            "Vidanger, ouvrir le filtre et nettoyer ou remplacer l'élément filtrant / la crépine.",
            "Remonter avec un joint neuf, ouvrir les vannes, purger l'air et redémarrer.",
            "Noter la date : si le colmatage revient vite, prévoir un nettoyage plus fréquent.",
        ],
        "safety": "Consignation électrique et isolement hydraulique obligatoires. Attention au fluide sous pression.",
        "minutes": 45,
    },
    "cavitation": {
        "label": "Cavitation (pression d'aspiration insuffisante)",
        "en": "cavitation, inlet pressure too low, NPSH, noise, liquid level inlet side",
        "symptoms": {"bruit": 0.9, "vibration": 0.7, "debit": 0.6, "pression": 0.5, "surchauffe": 0.3},  # Grundfos p. 46
        "steps": [
            "Vérifier le niveau de la cuve d'aspiration et la pression d'aspiration.",
            "Ouvrir complètement la vanne d'aspiration ; nettoyer le filtre d'aspiration s'il est encrassé.",
            "Réduire le débit (vanne de refoulement un peu fermée) pour voir si le bruit disparaît.",
            "Si le problème persiste : vérifier la température du fluide et la hauteur d'aspiration (NPSH) avec le responsable.",
        ],
        "safety": "Ne pas laisser la pompe caviter longtemps : la roue s'abîme rapidement.",
        "minutes": 30,
    },
    "air": {
        "label": "Pompe désamorcée ou air dans le circuit",
        "en": "air in the inlet pipe or pump, vent, priming, pump not primed",
        "symptoms": {"debit": 0.9, "pression": 0.5, "bruit": 0.4, "surchauffe": 0.4},
        "steps": [
            "Arrêter la pompe : elle ne doit pas tourner à sec.",
            "Remplir le corps de pompe et la conduite d'aspiration, purger l'air par la vis de purge.",
            "Chercher une entrée d'air à l'aspiration : joints, raccords, presse-étoupe, niveau de cuve trop bas.",
            "Redémarrer et vérifier que le débit est stable.",
        ],
        "safety": "Une pompe qui tourne à sec détruit sa garniture en quelques minutes.",
        "minutes": 30,
    },
    "roue": {
        "label": "Roue usée ou endommagée",
        "en": "impeller worn damaged, wear rings, clearance, reduced performance",
        "symptoms": {"debit": 0.7, "pression": 0.6, "vibration": 0.4, "bruit": 0.2, "courant": 0.15},  # Goulds VIC p. 25
        "steps": [
            "Comparer le débit et la pression actuels avec ceux de la mise en service.",
            "Consigner la pompe, la démonter et inspecter la roue et les bagues d'usure.",
            "Remplacer la roue ou les bagues d'usure si le jeu est hors tolérance constructeur.",
            "Après remontage : cliquer sur « Réapprendre » dans MaintenAI pour apprendre le nouveau normal.",
        ],
        "safety": "Consignation obligatoire. Intervention à planifier : prévoir les pièces avant l'arrêt.",
        "minutes": 240,
    },
    "roulements": {
        "label": "Roulements usés ou mal graissés",
        "en": "bearing damaged worn, lubrication, grease, oil level bearing bracket, noise",
        "symptoms": {"vibration": 0.8, "bruit": 0.8, "surchauffe": 0.5, "courant": 0.2,
                     "fuite": 0.15, "demarrage": 0.15},  # Grundfos p. 46 (joints d'huile), WEG p. 53 (roulement bloqué)
        "steps": [
            "Mesurer la température des paliers et écouter les roulements (stéthoscope ou tournevis).",
            "Si le graissage est en retard : graisser avec la graisse et la quantité indiquées par le constructeur.",
            "Si le bruit ou l'échauffement persiste : planifier le remplacement des roulements.",
            "Après remplacement : vérifier l'alignement, puis « Réapprendre » dans MaintenAI.",
        ],
        "safety": "Consigner avant tout démontage. Ne pas trop graisser : l'excès de graisse fait aussi chauffer.",
        "minutes": 120,
    },
    "alignement": {
        "label": "Désalignement moteur / pompe ou accouplement usé",
        "en": "misalignment, alignment pump motor, coupling worn, vibration",
        "symptoms": {"vibration": 0.9, "bruit": 0.4, "surchauffe": 0.3, "fuite": 0.2, "courant": 0.15},  # Goulds VIC p. 24
        "steps": [
            "Consigner la machine et retirer le carter de l'accouplement.",
            "Inspecter l'accouplement : élastomère abîmé, jeu, poussière noire.",
            "Contrôler l'alignement (comparateur ou laser) et corriger avec des cales.",
            "Remplacer l'élément d'accouplement s'il est usé, remonter le carter, redémarrer.",
        ],
        "safety": "Consignation obligatoire. Toujours remonter le carter de protection avant de redémarrer.",
        "minutes": 90,
    },
    "desequilibre": {
        "label": "Roue déséquilibrée (dépôts ou corps étranger)",
        "en": "impeller unbalanced, imbalance, deposits, foreign object, vibration",
        "symptoms": {"vibration": 0.9, "bruit": 0.3, "debit": 0.2, "courant": 0.2},  # Grundfos p. 45 : pompe bloquée → surintensité
        "steps": [
            "Consigner la pompe et l'ouvrir pour inspecter la roue.",
            "Retirer les dépôts ou le corps étranger, nettoyer la roue.",
            "Si la roue est abîmée : la faire équilibrer ou la remplacer.",
            "Après remontage : « Réapprendre » dans MaintenAI.",
        ],
        "safety": "Consignation et vidange obligatoires avant ouverture.",
        "minutes": 120,
    },
    "fixations": {
        "label": "Fixations ou socle desserrés",
        "en": "foundation, base plate, bolts loose, mounting, vibration",
        "symptoms": {"vibration": 0.8, "bruit": 0.5},
        "steps": [
            "Contrôler le serrage des boulons du socle, des pattes moteur et des pattes pompe.",
            "Resserrer au couple indiqué par le constructeur.",
            "Vérifier que le socle n'est pas fissuré et que les cales sont en place (pied boiteux).",
            "Redémarrer et vérifier la baisse des vibrations sur le tableau de bord.",
        ],
        "safety": "Resserrer machine consignée.",
        "minutes": 30,
    },
    "garniture": {
        "label": "Garniture mécanique ou presse-étoupe usé",
        "en": "shaft seal leaking, mechanical seal, stuffing box packing, leakage",
        "symptoms": {"fuite": 0.95, "surchauffe": 0.2, "bruit": 0.2, "courant": 0.15},  # Goulds VIC p. 25 : tresse trop serrée
        "steps": [
            "Évaluer le débit de fuite : un presse-étoupe doit goutter légèrement, une garniture mécanique ne doit pas fuir.",
            "Presse-étoupe : resserrer légèrement et uniformément le fouloir, sans bloquer.",
            "Garniture mécanique : planifier son remplacement (pièce à commander).",
            "Vérifier aussi l'alignement : un désalignement use vite la garniture.",
        ],
        "safety": "Consigner avant remplacement. Attention si le fluide est chaud ou dangereux.",
        "minutes": 120,
    },
    "tuyauterie": {
        "label": "Fuite sur la tuyauterie ou un raccord",
        "en": "pipe leaking, flange, gasket, pipework connections leakage",
        "symptoms": {"fuite": 0.9, "debit": 0.4, "pression": 0.4},
        "steps": [
            "Localiser la fuite (raccord, bride, joint, tuyau).",
            "Isoler la ligne, la dépressuriser, puis resserrer ou remplacer le joint.",
            "Remettre en pression et vérifier l'absence de fuite.",
        ],
        "safety": "Dépressuriser la ligne avant de desserrer un raccord.",
        "minutes": 40,
    },
    "surcharge": {
        "label": "Surcharge du moteur (frottement, débit ou viscosité trop élevés)",
        "en": "motor overload, current too high, friction, pump seized, protective circuit breaker",
        "symptoms": {"courant": 0.9, "surchauffe": 0.7, "demarrage": 0.3, "bruit": 0.2},
        "steps": [
            "Comparer le courant mesuré au courant de la plaque signalétique.",
            "Machine consignée : tourner l'arbre à la main pour détecter un frottement ou un point dur.",
            "Vérifier que le point de fonctionnement est normal (débit pas trop élevé, fluide pas trop visqueux).",
            "Vérifier le réglage du relais thermique.",
        ],
        "safety": "Consignation obligatoire avant de toucher l'arbre.",
        "minutes": 45,
    },
    "ventilation": {
        "label": "Refroidissement du moteur insuffisant",
        "en": "motor too hot, fan cover, cooling, ventilation, ambient temperature",
        "symptoms": {"surchauffe": 0.9, "bruit": 0.2},  # Grundfos p. 45 : ventilateur moteur défectueux → bruit
        "steps": [
            "Nettoyer le capot du ventilateur et les ailettes du moteur.",
            "Vérifier que le ventilateur n'est pas cassé et que rien ne gêne l'air autour du moteur.",
            "Si le local est très chaud : améliorer la ventilation du local.",
        ],
        "safety": "Nettoyer machine consignée.",
        "minutes": 20,
    },
    "alimentation": {
        "label": "Problème d'alimentation électrique (phase, bornes, variateur)",
        "en": "power supply, phase failure, voltage, fuses, terminals, frequency converter",
        "symptoms": {"courant": 0.7, "demarrage": 0.7, "surchauffe": 0.4, "bruit": 0.3, "vibration": 0.2,
                     "debit": 0.2},  # Grundfos NK p. 44 : 2 phases ou sens de rotation inversé → débit faible
        "steps": [
            "Mesurer la tension et le courant sur les 3 phases (écart normal < 5 %).",
            "Contrôler fusibles, contacteur et serrage des bornes.",
            "Vérifier le sens de rotation (flèche sur le corps de pompe) : s'il est inversé, permuter deux phases.",
            "Si un variateur est installé : lire les défauts enregistrés.",
            "Faire intervenir un électricien habilité pour toute réparation.",
        ],
        "safety": "Travaux électriques : personnel habilité uniquement, consignation électrique.",
        "minutes": 60,
    },
    # Ajoutée d'après les tableaux constructeurs (WEG p. 53, Grundfos CR p. 35, ABB p. 19-20, Goulds VIC p. 24)
    "bobinage": {
        "label": "Défaut interne du moteur (bobinage, rotor)",
        "en": "motor winding defective, short circuit between turns, insulation failure, broken rotor bar, rewind motor",
        "symptoms": {"courant": 0.7, "surchauffe": 0.6, "demarrage": 0.6, "bruit": 0.4, "vibration": 0.25},
        "steps": [
            "Faire mesurer par un électricien la résistance d'isolement du moteur (mégohmmètre) et la résistance "
            "de chaque bobinage : les 3 valeurs doivent être proches.",
            "Sentir et regarder la boîte à bornes et le moteur : odeur de brûlé, traces noires, bornes chauffées.",
            "Si l'isolement est mauvais ou une phase différente : faire rebobiner ou remplacer le moteur.",
            "Avant de remettre en service : vérifier aussi la protection moteur et l'alimentation (cause fréquente).",
        ],
        "safety": "Travaux électriques : personnel habilité uniquement, consignation électrique, mesure d'absence de tension.",
        "minutes": 60,
    },
    "capteur": {
        "label": "Défaut du capteur ou de la mesure",
        "en": "sensor faulty, transmitter, signal, measurement, calibration",
        "symptoms": {"mesure": 0.95},
        "steps": [
            "Comparer la valeur affichée avec un instrument local (manomètre, thermomètre portable).",
            "Vérifier le câble, le connecteur et l'alimentation du capteur.",
            "Nettoyer ou remplacer le capteur s'il est bouché ou en défaut.",
            "Vérifier la configuration de l'acquisition (automate, passerelle).",
        ],
        "safety": "Isoler la prise de pression avant de démonter un capteur.",
        "minutes": 30,
    },
}

# Probabilité de « oui » pour les causes qui ne sont pas citées dans `yes`.
QUESTIONS = {
    "q_vanne": {
        "text": "Une vanne de la ligne (aspiration ou refoulement) est-elle partiellement fermée ou difficile à manœuvrer ?",
        "help": "Suivez la tuyauterie de la cuve à la sortie de la pompe et regardez la position de chaque vanne.",
        "fact": "vanne fermée ou bloquée", "detect": ["vanne fermee", "vanne a moitie", "vanne bloquee", "vanne grippee", "vanne mal ouverte", "vanne partiellement"],
        "yes": {"vanne": 0.85, "cavitation": 0.25}, "other": 0.05,
    },
    "q_filtre": {
        "text": "Le filtre ou la crépine d'aspiration est-il encrassé (dépôts visibles ou écart de pression élevé avant/après le filtre) ?",
        "help": "Lisez les manomètres avant et après le filtre ; un écart plus grand que d'habitude indique un colmatage.",
        "fact": "filtre encrassé", "detect": ["filtre bouche", "filtre colmate", "filtre encrasse", "filtre sale", "crepine bouchee", "crepine colmatee", "crepine encrassee"],
        "yes": {"filtre": 0.85, "cavitation": 0.4}, "other": 0.08,
    },
    "q_gravier": {
        "text": "Entendez-vous un bruit de gravier ou de crépitement dans le corps de la pompe ?",
        "help": "La cavitation fait un bruit caractéristique, comme des cailloux qui passent dans la pompe.",
        "fact": "bruit de gravier", "detect": ["gravier", "crepit", "cailloux"],
        "yes": {"cavitation": 0.85, "filtre": 0.45, "air": 0.4, "roulements": 0.15}, "other": 0.05,
    },
    "q_aspiration": {
        "text": "Le niveau de la cuve d'aspiration est-il bas, ou la pression d'aspiration plus faible que d'habitude ?",
        "help": "Regardez le niveau de la cuve et le manomètre côté aspiration (entrée de la pompe).",
        "fact": "niveau d'aspiration bas", "detect": ["cuve vide", "cuve presque vide", "niveau bas", "bache vide", "reservoir vide"],
        "yes": {"cavitation": 0.75, "air": 0.55, "filtre": 0.45, "vanne": 0.3}, "other": 0.1,
    },
    "q_air": {
        "text": "Voyez-vous de l'air dans le circuit (la purge crache de l'air, débit irrégulier, bulles) ?",
        "help": "Ouvrez doucement la vis de purge du corps de pompe : s'il sort de l'air au lieu du liquide, la pompe est désamorcée.",
        "fact": "air dans le circuit", "detect": ["de l'air", "bulle", "desamorc", "prise d'air"],
        "yes": {"air": 0.85, "cavitation": 0.35, "tuyauterie": 0.3}, "other": 0.05,
    },
    "q_progressif": {
        "text": "Le problème s'est-il installé progressivement, sur plusieurs semaines ?",
        "help": "Regardez la courbe des capteurs sur le tableau de bord ou demandez aux opérateurs.",
        "fact": "apparition progressive", "detect": ["progressiv", "petit a petit", "peu a peu", "depuis des semaines", "depuis plusieurs semaines", "depuis des mois"],
        "yes": {"roue": 0.8, "roulements": 0.6, "filtre": 0.5, "desequilibre": 0.5, "garniture": 0.5},
        "other": 0.12,
    },
    "q_intervention": {
        "text": "Une intervention a-t-elle eu lieu récemment sur la pompe, le moteur ou l'accouplement (démontage, remplacement) ?",
        "help": "Consultez le cahier de maintenance ou demandez à l'équipe précédente.",
        "fact": "intervention récente", "detect": ["apres intervention", "apres l'intervention", "depuis l'intervention", "depuis le remontage", "apres remontage", "apres la reparation", "depuis qu'on a change", "apres le changement", "apres remplacement"],
        "yes": {"alignement": 0.7, "fixations": 0.45, "garniture": 0.3, "air": 0.3}, "other": 0.1,
    },
    "q_palier_chaud": {
        "text": "Un palier (roulement) est-il nettement plus chaud que d'habitude (plus de 80 °C ou impossible à toucher) ?",
        "help": "Mesurez avec un thermomètre infrarouge sur le carter des roulements, côté moteur et côté pompe.",
        "fact": "palier chaud", "detect": ["palier chaud", "palier chauffe", "roulement chaud", "roulement chauffe", "roulements chauffent"],
        "yes": {"roulements": 0.8, "alignement": 0.5, "surcharge": 0.3}, "other": 0.08,
    },
    "q_palier_bruit": {
        "text": "Le bruit vient-il d'un roulement (grondement ou sifflement métallique au niveau du palier) ?",
        "help": "Posez un tournevis sur le palier et l'oreille sur le manche : un roulement usé gronde ou grince.",
        "fact": "bruit de roulement", "detect": ["bruit de roulement", "bruit au palier", "bruit du palier", "roulement fait du bruit", "roulements font du bruit", "grondement au palier"],
        "yes": {"roulements": 0.85, "alignement": 0.25, "cavitation": 0.1}, "other": 0.05,
    },
    "q_graissage": {
        "text": "Le graissage des roulements est-il en retard par rapport au planning ?",
        "help": "Consultez le planning de graissage ou l'étiquette sur la machine.",
        "yes": {"roulements": 0.65}, "other": 0.2,
    },
    "q_rotation": {
        "text": "Machine consignée : l'arbre tourne-t-il difficilement, avec un point dur ou un frottement ?",
        "help": "Après consignation, tournez l'arbre à la main par l'accouplement : il doit tourner librement et régulièrement.",
        "yes": {"surcharge": 0.65, "roulements": 0.55, "alignement": 0.35, "desequilibre": 0.15}, "other": 0.05,
        "safety": True,
    },
    "q_accouplement": {
        "text": "L'accouplement est-il usé (élastomère abîmé, poussière noire sous l'accouplement, jeu) ?",
        "help": "Machine consignée, retirez le carter de l'accouplement et regardez l'élément élastique.",
        "yes": {"alignement": 0.8}, "other": 0.05, "safety": True,
    },
    "q_fixations": {
        "text": "Un boulon du socle ou des pattes est-il desserré, ou le socle est-il fissuré ?",
        "help": "Vérifiez chaque boulon à la clé et regardez le socle et les cales sous les pattes.",
        "fact": "fixation desserrée", "detect": ["boulon desserre", "boulons desserres", "socle fissure", "fixation desserree", "fixations desserrees", "desserre"],
        "yes": {"fixations": 0.85, "alignement": 0.2}, "other": 0.05,
    },
    "q_depots": {
        "text": "Le liquide pompé contient-il des dépôts, des fibres ou des particules ?",
        "help": "Regardez un échantillon du liquide ou l'état du filtre.",
        "yes": {"desequilibre": 0.7, "filtre": 0.65, "roue": 0.5}, "other": 0.15,
    },
    "q_reduit_debit": {
        "text": "Le bruit ou la vibration diminue-t-il quand on réduit un peu le débit (vanne de refoulement légèrement fermée) ?",
        "help": "Fermez doucement la vanne de refoulement de quelques tours et écoutez la pompe, puis rouvrez-la.",
        "yes": {"cavitation": 0.75, "filtre": 0.4}, "other": 0.15,
    },
    "q_fuite_arbre": {
        "text": "La fuite se situe-t-elle au niveau de l'arbre de la pompe (garniture ou presse-étoupe) ?",
        "help": "Regardez l'endroit où l'arbre sort du corps de pompe.",
        "fact": "fuite à l'arbre", "detect": ["niveau de l'arbre", "au niveau de l'arbre", "garniture", "presse-etoupe", "presse etoupe", "sur l'arbre"],
        "yes": {"garniture": 0.9, "alignement": 0.3}, "other": 0.05,
    },
    "q_fuite_raccord": {
        "text": "La fuite se situe-t-elle sur un raccord, une bride ou la tuyauterie ?",
        "help": "Essuyez les raccords et observez d'où revient le liquide.",
        "fact": "fuite sur raccord ou tuyauterie", "detect": ["raccord", "bride", "tuyau", "tuyauterie", "joint de bride"],
        "yes": {"tuyauterie": 0.9}, "other": 0.05,
    },
    "q_courant_plaque": {
        "text": "Le courant du moteur dépasse-t-il le courant nominal indiqué sur sa plaque signalétique ?",
        "help": "Mesurez avec une pince ampèremétrique (ou lisez le tableau de bord) et comparez à la plaque du moteur.",
        "yes": {"surcharge": 0.85, "alimentation": 0.45, "roulements": 0.3}, "other": 0.08,
    },
    "q_phases": {
        "text": "Les 3 phases ont-elles des tensions ou des courants différents (écart de plus de 5 %) ?",
        "help": "Mesure à faire par un électricien habilité, phase par phase.",
        "yes": {"alimentation": 0.85}, "other": 0.05,
    },
    "q_disjoncte": {
        "text": "Le disjoncteur ou le relais thermique du moteur a-t-il déclenché ?",
        "help": "Regardez l'armoire électrique : un relais déclenché a son bouton sorti ou un voyant allumé.",
        "fact": "déclenchement du disjoncteur", "detect": ["disjonct", "relais thermique", "thermique a", "thermique declenche", "saute"],
        "yes": {"surcharge": 0.7, "alimentation": 0.6, "roulements": 0.2}, "other": 0.05,
    },
    "q_ronfle": {
        "text": "Le moteur ronfle-t-il sans démarrer, ou démarre-t-il difficilement ?",
        "help": "Écoutez le moteur au moment du démarrage.",
        "fact": "moteur qui ronfle", "detect": ["ronfl"],
        "yes": {"alimentation": 0.8, "surcharge": 0.5, "roulements": 0.2}, "other": 0.05,
    },
    "q_ventilateur": {
        "text": "Le ventilateur ou le capot du moteur sont-ils encrassés, abîmés, ou l'air circule-t-il mal autour du moteur ?",
        "help": "Regardez l'arrière du moteur : grille du capot, ailettes, objets posés contre le moteur.",
        "fact": "ventilation du moteur gênée", "detect": ["ventilateur casse", "ventilateur sale", "capot bouche", "capot encrasse", "ventilateur abime"],
        "yes": {"ventilation": 0.85}, "other": 0.1,
    },
    # Vérifications tirées des tableaux constructeurs (Grundfos NK p. 44-46, WEG p. 53)
    "q_rotation": {
        "text": "Le moteur tourne-t-il dans le sens inverse de la flèche gravée sur le corps de la pompe ?",
        "help": "Au démarrage ou à l'arrêt, regardez le ventilateur du moteur et comparez avec la flèche sur la pompe.",
        "fact": "sens de rotation inversé", "detect": ["sens de rotation inverse", "tourne a l'envers", "tourne dans le mauvais sens", "sens inverse"],
        "yes": {"alimentation": 0.35}, "other": 0.02,
    },
    "q_tuyauterie_contrainte": {
        "text": "Les tuyauteries tirent-elles sur la pompe (mal supportées, brides forcées au montage) ?",
        "help": "Regardez si chaque tuyauterie a son propre support près de la pompe et si les brides sont bien en face sans forcer.",
        "fact": "tuyauteries qui tirent sur la pompe", "detect": ["tuyauterie tire", "tuyau tire", "bride forcee", "tuyauterie mal supportee"],
        "yes": {"alignement": 0.5, "tuyauterie": 0.35}, "other": 0.05,
    },
    "q_ambiance": {
        "text": "Le local est-il plus chaud que d'habitude (été, soleil, autre machine chaude à côté) ?",
        "help": "Comparez avec la température habituelle du local.",
        "yes": {"ventilation": 0.6, "surcharge": 0.2}, "other": 0.15,
    },
    "q_isolement": {
        "text": "Le moteur sent-il le brûlé, ou un électricien a-t-il trouvé un isolement faible ou un bobinage différent des autres ?",
        "help": "Odeur près du capot et de la boîte à bornes ; mesure au mégohmmètre et à l'ohmmètre par un électricien habilité.",
        "fact": "odeur de brûlé au moteur", "detect": ["odeur de brule", "sent le brule", "sent le crame", "moteur fume", "fumee du moteur", "isolement faible"],
        "yes": {"bobinage": 0.8, "surcharge": 0.15, "alimentation": 0.1}, "other": 0.03,
    },
    "q_capteur_compare": {
        "text": "Un instrument local (manomètre, thermomètre portable) donne-t-il une valeur différente de celle affichée ?",
        "help": "Comparez la mesure du tableau de bord avec un instrument indépendant posé au même endroit.",
        "yes": {"capteur": 0.85}, "other": 0.05,
    },
    "q_capteur_cable": {
        "text": "Le câble ou le connecteur du capteur est-il abîmé, débranché ou oxydé ?",
        "help": "Suivez le câble du capteur jusqu'au boîtier d'acquisition.",
        "yes": {"capteur": 0.75}, "other": 0.02,
    },
}

# Capteur MaintenAI -> symptôme signalé quand ce capteur est en cause dans une alerte
SENSOR_SYMPTOM = {s: sym for sym, d in SYMPTOMS.items() for s in d["sensors"]}


def check() -> list[str]:
    """Erreurs de cohérence de la base (utilisé par les tests)."""
    errors = []
    for c, d in CAUSES.items():
        for s, p in d["symptoms"].items():
            if s not in SYMPTOMS:
                errors.append(f"cause {c} : symptôme inconnu {s}")
            if not 0 < p < 1:
                errors.append(f"cause {c} : probabilité {p}")
        if not d["steps"] or not d["safety"]:
            errors.append(f"cause {c} : procédure ou sécurité manquante")
    for q, d in QUESTIONS.items():
        for c, p in d["yes"].items():
            if c not in CAUSES:
                errors.append(f"question {q} : cause inconnue {c}")
            if not 0 < p < 1:
                errors.append(f"question {q} : probabilité {p}")
    for c in CAUSES:
        if not any(c in q["yes"] and q["yes"][c] >= 0.6 for q in QUESTIONS.values()):
            errors.append(f"cause {c} : aucune question ne permet de la confirmer")
    return errors
