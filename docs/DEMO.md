# Démo MaintenAI : guide de présentation (≈ 10 minutes)

## Avant la présentation (la veille ou 30 min avant)

1. Ordinateur branché sur secteur, mise en veille désactivée.
2. Lancer la démo une fois pour vérifier :
   ```powershell
   cd C:\maintenai
   powershell -ExecutionPolicy Bypass -File scripts\demo.ps1
   ```
3. Se connecter au tableau de bord avec votre compte administrateur.
4. Fermer les 3 fenêtres, puis **relancer `demo.ps1` 5 minutes avant de passer** : l'alerte tombe
   ~4 minutes après le lancement, pendant que vous présentez le contexte.
5. Si possible, poser une première question libre à l'assistant avant de passer (l'IA locale se charge en mémoire).

## Le déroulé

| Temps | Ce que vous montrez | Ce que vous dites |
|---|---|---|
| 0:00 | Tableau de bord, 2 machines en **apprentissage** | « MaintenAI apprend seul le fonctionnement normal de chaque machine, à partir de ses capteurs. Pas de règles à écrire. » |
| 1:00 | Les machines passent en **Normal**, santé 100 % | « La surveillance démarre automatiquement. » |
| ~4:00 | **pompe-P201 → Alerte**. Montrer : capteur en cause (Débit), vérifications recommandées | « L'IA détecte l'anomalie en quelques secondes et dit au technicien **quel capteur** et **quoi vérifier**. » |
| 4:30 | Cliquer **Diagnostiquer** | « Le technicien est guidé par l'assistant. » |
| 5:00 | Répondre aux questions (Oui / Non), montrer la liste **Causes possibles** qui bouge | « Une question à la fois, toujours la plus utile. En moyenne 4 questions. » |
| 6:00 | La **cause**, la **procédure**, la **sécurité**, **✅ Confirmé par le constructeur (page N)** et les **cas réels** | « Sa connaissance vient des tableaux de dépannage officiels des constructeurs, vérifiés ligne par ligne, et de vrais ordres de travail. » |
| 6:30 | Poser une question libre : « c'est quoi la cavitation ? » | « Une IA tourne **sur place**, sans internet : les données ne quittent jamais l'usine. » |
| 7:30 | Cliquer **Oui, c'est réparé** → **Interventions récentes** | « Chaque réparation est enregistrée et rend l'assistant plus précis sur cette machine. » |
| 8:00 | **Rapport de maintenance** : disponibilité, alertes, délai de prise en charge, export Excel/PDF | « Ce que le responsable maintenance montre à sa direction. » |
| 9:00 | Les chiffres (ci-dessous) | « Testé sur des données réelles, avec nos limites. » |

### Conversation à montrer (écrite au clavier, comme un vrai chat)

1. « bonjour » → il salue et demande ce qui ne va pas.
2. « la pompe vibre et fait du bruit » → il résume et pose sa première question.
3. « oui un peu, comme des cailloux » → « Cela oriente plutôt vers la cavitation » + cause, procédure, ✅ page constructeur.
4. « le niveau de la cuve est bas depuis ce matin » → l'IA locale réagit (≈ 30 s, sans internet).
5. « ok merci » → il attend la confirmation (il ne clôt pas tout seul).
6. « c'est bon, ça marche » → intervention enregistrée.

Si l'alerte tarde, montrer l'assistant directement : menu **Assistant de diagnostic**, écrire
« la pompe vibre et fait un bruit de gravier ».

## Les chiffres à citer (tous mesurés, scripts dans le dépôt)

| Résultat | Source |
|---|---|
| **32/34 pannes réelles détectées**, < 1 fausse alerte par heure, alerte en ~28 s | banc d'essai public SKAB (vraie pompe) |
| **0 fausse alerte** sur machine à charge variable avec arrêts, 9/9 pannes détectées | contrôle qualité, 23/23 critères |
| Alerte **2 à 3 jours avant** la casse de roulements réels | données NASA (roulements usés jusqu'à la rupture) |
| Assistant : **bonne cause trouvée dans 94 % des cas**, ~4 questions | 640 diagnostics simulés, 10 % de réponses fausses |
| Base de dépannage **vérifiée contre les tableaux officiels** Grundfos, WEG, ABB, Goulds et SKF : 160/160 lignes cohérentes | `python -m maintenai.assistant.manual_kb` |
| Assistant : **100 % de justesse** quand il reconnaît un problème dans un vrai compte rendu | comptes rendus réels annotés par des experts (ISO 14224) |
| 93 tests automatiques | `pytest` |

## Les questions probables et les réponses honnêtes

- **« C'est testé sur une vraie usine ? »** Pas encore : sur des données publiques réelles (SKAB, NASA,
  700 000 ordres de travail) et un simulateur. **Prochaine étape : un pilote** sur une machine réelle.
- **« Vous prévoyez la date de la panne ? »** Sur roulements réels : alerte 2 à 3 jours avant ; le nombre
  exact de jours n'est pas encore fiable. Nous le disons.
- **« D'où vient la connaissance de l'assistant ? »** Tableaux de dépannage classiques des pompes et moteurs,
  manuels constructeurs (Grundfos, WEG), données publiques d'experts (ISO 14224, IBM). À faire valider par des
  techniciens, puis à enrichir avec l'historique de maintenance du client.
- **« Pourquoi pas ChatGPT ? »** Les usines ne veulent pas envoyer leurs données dehors ; une IA générale invente
  parfois. Ici le diagnostic est traçable et tout tourne en local.

## Ce qu'il nous faut maintenant (à demander aux mentors)

1. **Une usine pilote** : une machine, un export de l'historique de maintenance (Excel).
2. **1 à 2 heures avec un technicien** pour valider la base de dépannage.
3. **3 à 5 techniciens** pour tester l'assistant sur de vrais cas.
