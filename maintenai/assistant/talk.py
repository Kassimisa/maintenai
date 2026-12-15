"""Couche de conversation de l'assistant : il parle comme un collègue, sans attendre le modèle local.

Instantané (règles) :
- salutations, remerciements, « qui es-tu ? », urgence, au revoir ;
- accusés de réception variés après chaque réponse (« D'accord. », « Je vois. ») ;
- ce que la réponse change (« Cela oriente plutôt vers la cavitation. ») ;
- formulations variées pour enchaîner les questions.
Le modèle local (llm.py) ne sert qu'aux messages que ces règles et le moteur ne comprennent pas.
Les textes reçus ici sont déjà normalisés (minuscules, sans accents).
"""
import re

from maintenai.assistant.kb import CAUSES

GREET = r"^(bonjour|bonsoir|salut|slt|hello|coucou|hi|hey|salam|slm|bjr)\b"
THANKS = r"\b(merci|mrc|thanks|thank you|thx|choukran|chokran|shukran)\b"
BYE = r"\b(au revoir|bye|a plus|a\+|bonne journee|bonne soiree|bonne nuit)\b"
WHO = (r"(qui es[- ]tu|tu es qui|t'es qui|vous etes qui|tu sers a quoi|tu fais quoi|que sais[- ]tu faire|"
       r"tu peux faire quoi|comment tu marches|comment ca marche|what can you do|who are you)")
URGENT = r"\b(urgent|urgence|vite|presse|production (est )?arretee|ligne (est )?arretee|arret de production)\b"
UPSET = r"(ca m'enerve|j'en ai marre|marre|galere|ca me saoule|nul|tu sers a rien|t'es nul)"
OK_ONLY = r"^(ok|okay|d'accord|dac|entendu|compris|ca marche|parfait|super|top|cool|bien)[ .!]*$"

SOFT_YES = (r"^(un peu|legerement|plutot oui|il me semble|je crois|je pense que oui|on dirait|apparemment|"
            r"probablement|sans doute|je dirais oui|a priori oui)\b")
SOFT_NO = (r"^(plutot non|pas trop|pas vraiment|je ne crois pas|je crois pas|je pense que non|pas que je sache|"
           r"a priori non|je dirais non|pas specialement)\b")

ACK = ["D'accord.", "Merci, c'est noté.", "Très bien.", "Je vois.", "Entendu.", "Bien reçu."]
ACK_UNKNOWN = ["Pas de souci, on fait sans.", "D'accord, on avance sans cette information.",
               "Ce n'est pas grave, je pose une autre question."]
NEXT = ["", "Question suivante : ", "Pour avancer : ", "Autre vérification : ", "Encore un point : ",
        "Ensuite : ", "Pouvez-vous regarder ceci : "]


def soft_answer(t: str) -> str | None:
    """Réponses nuancées : « un peu », « plutôt non »…"""
    if re.search(SOFT_NO, t):
        return "no"
    if re.search(SOFT_YES, t):
        return "yes"
    return None


def social(t: str, stage: str, name: str | None = None) -> str | None:
    """Réponse instantanée à un message purement « humain » (pas une description, pas une réponse)."""
    who = name.split()[0] if name else None
    if re.search(WHO, t):
        return ("Je suis l'assistant de diagnostic MaintenAI. Vous me décrivez ce que vous constatez, je vous pose "
                "quelques questions simples, puis je vous propose la cause la plus probable avec la procédure, "
                "la sécurité et la page du manuel constructeur. Je m'appuie sur les tableaux de dépannage officiels "
                "(Grundfos, WEG) et sur les capteurs de la machine. Que se passe-t-il sur votre machine ?"
                if stage == "describe" else
                "Je suis l'assistant de diagnostic MaintenAI : je vous guide question par question jusqu'à la cause, "
                "en m'appuyant sur les tableaux de dépannage des constructeurs. On continue ?")
    if re.search(UPSET, t):
        return ("Je comprends, une panne qui résiste, c'est pénible. On va y aller étape par étape, "
                "et si on ne trouve pas, je vous aide à préparer le résumé pour le responsable.")
    if re.search(URGENT, t) and stage == "describe":
        return ("Compris, c'est urgent. Décrivez-moi en une phrase ce que vous voyez ou entendez "
                "(bruit, fuite, débit faible, chaleur, déclenchement…), et on va droit au but.")
    if re.search(BYE, t):
        return "Bon courage pour la suite ! Je reste disponible si le problème revient."
    if re.search(THANKS, t):
        return {"describe": "Avec plaisir ! Qu'est-ce que je peux faire pour vous ?",
                "proposal": "Avec plaisir. Faites les vérifications, puis dites-moi si c'est réparé.",
                "question": "Avec plaisir ! On continue."}.get(stage, "Avec plaisir !")
    if re.search(GREET, t):
        hello = f"Bonjour {who} !" if who else "Bonjour !"
        return (f"{hello} Qu'est-ce qui ne va pas sur la machine ? Décrivez-le avec vos mots : "
                "« la pompe vibre », « ça fuit à l'arbre », « le moteur chauffe »…"
                if stage == "describe" else f"{hello} On reprend là où on en était.")
    if re.search(OK_ONLY, t):
        return {"proposal": "Parfait. Faites ces opérations, puis dites-moi si le problème est résolu.",
                "question": "Merci. Pouvez-vous me répondre par oui, non ou je ne sais pas ?"}.get(stage)
    return None


def only_social(t: str) -> bool:
    """« ok », « merci », « d'accord je regarde » : ni oui ni non sur la réparation."""
    if re.search(r"\b(oui|ouais|non|repar|resolu|regle|marche|fonctionne|c'est bon|toujours|persiste|pas)\b", t):
        return False
    return bool(re.search(OK_ONLY, t) or re.search(THANKS, t) or
                re.search(r"^(ok|d'accord|entendu)\b.*\b(je (vais|regarde|verifie|m'en occupe)|on y va)", t))


def ack(step: int, answer: str) -> str:
    if answer == "unknown":
        return ACK_UNKNOWN[step % len(ACK_UNKNOWN)]
    return ACK[step % len(ACK)]


def shift(before: dict, after: dict) -> str:
    """Ce que la réponse a changé dans les causes possibles, en une phrase."""
    rise = max(after, key=lambda c: after[c] - before.get(c, 0))
    if after[rise] >= 0.3 and after[rise] - before.get(rise, 0) >= 0.12:
        return f"Cela oriente plutôt vers « {CAUSES[rise]['label'].lower()} »."
    drop = max(before, key=lambda c: before[c] - after.get(c, 0))
    if before[drop] >= 0.2 and after.get(drop, 0) <= before[drop] / 2:
        return f"Cela rend « {CAUSES[drop]['label'].lower()} » moins probable."
    return ""


def next_intro(step: int) -> str:
    return NEXT[step % len(NEXT)] if step > 1 else ""


def join(*parts: str) -> str:
    return " ".join(p for p in parts if p).strip()
