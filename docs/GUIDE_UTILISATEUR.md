# MaintenAI : guide d'utilisation

MaintenAI surveille vos machines en continu, prévient le technicien au début d'une dérive, et l'aide à trouver
la cause d'une panne en s'appuyant sur les manuels constructeurs et sur l'historique de maintenance de l'usine.
Tout fonctionne **sur place, sans internet** : aucune donnée ne quitte l'usine.

---

## 1. Installation (une seule fois, par le responsable informatique ou maintenance)

Poste conseillé : Windows 10/11, 16 Go de mémoire, 20 Go libres (une carte graphique rend l'IA locale beaucoup plus rapide).

1. Installez **Python 3.11** (python.org, cocher *Add python.exe to PATH*) et **Ollama** (ollama.com).
2. Copiez le dossier MaintenAI sur le poste, puis dans PowerShell :
   ```powershell
   cd C:\maintenai
   powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Service
   ```
   `-Service` démarre MaintenAI automatiquement à l'ouverture de session et le relance s'il s'arrête.
3. Ouvrez **http://127.0.0.1:8000** et créez le **compte administrateur** (responsable maintenance).

Pour l'ouvrir depuis les autres postes de l'usine : démarrez avec `--host 0.0.0.0`, puis utilisez
`http://<adresse-du-poste>:8000`.

## 2. Premiers réglages (administrateur, menu **Réglages**)

| Réglage | Quoi faire |
|---|---|
| **Comptes** | Créez un compte par technicien (rôle *Technicien* : consulter, acquitter, diagnostiquer). |
| **Connexion des capteurs** | Copiez la clé dans vos capteurs (ESP32, automate). Ils envoient leurs mesures chaque seconde. |
| **Notifications** | E-mail et/ou webhook (Teams, Slack, n8n, SMS) : le technicien est prévenu sans regarder l'écran. Bouton *Envoyer un test*. |
| **Documentation technique** | Ajoutez les **manuels PDF** de vos machines. L'assistant citera leurs pages. |
| **Historique de maintenance (GMAO)** | Importez l'export de vos ordres de travail (voir §5). C'est ce qui rend l'assistant expert de **votre** usine. |

Pour chaque machine, le bouton **Réglages de la machine** permet de donner un nom lisible, un emplacement,
une sensibilité et les **limites critiques** de chaque capteur (valeurs du constructeur).

## 3. Surveillance au quotidien

- À la première connexion, une machine **apprend** son fonctionnement normal (30 minutes ; plus long si elle
  change souvent de charge). Ensuite elle passe en **Normal**.
- **Attention** (orange) : début de dérive. **Alerte** (rouge) : anomalie confirmée, avec les capteurs en cause
  et les vérifications à faire en premier.
- **Acquitter** : le technicien indique qu'il prend l'alerte en charge ; son nom apparaît dans l'historique.
- **Prévision de panne** : quand un capteur dérive lentement, MaintenAI estime le nombre de jours avant la limite
  critique. C'est une **estimation** : sur des roulements réels, l'avance fiable est de 2 à 3 jours.
- **Réapprendre** : après une réparation ou un changement de réglage durable de la machine.

## 4. Assistant de diagnostic

1. Cliquez sur **Diagnostiquer** dans une alerte, ou ouvrez **Assistant de diagnostic** et décrivez le problème
   avec vos mots (« la pompe vibre et chauffe côté accouplement »).
2. L'assistant pose **une question à la fois** (en moyenne 4) et explique ce que chaque réponse change.
   Vous pouvez répondre « oui », « non », « je ne sais pas », ou écrire librement.
3. Il propose la cause la plus probable avec :
   - les **étapes de réparation** et les **consignes de sécurité** (consignation avant toute intervention) ;
   - **✅ Confirmé par le constructeur** : la ligne du tableau de dépannage officiel, avec lien vers la page ;
   - **📋 Cas similaires dans votre historique** : les pannes passées les plus proches, sur la même machine d'abord ;
   - **🔧 Cas réels** : exemples d'ordres de travail publics.
4. Dites si c'est réparé. Sinon l'assistant passe à la cause suivante. Chaque intervention est enregistrée et
   sert aux diagnostics suivants.

Les réponses aux questions libres sont rédigées par l'IA locale (20 à 40 s sur un PC portable) et marquées
**« à vérifier »**. Le choix de la cause, lui, ne vient jamais de l'IA générative : il vient de la base de
connaissances vérifiée contre les tableaux constructeurs.

## 5. Importer l'historique de maintenance (GMAO)

Exportez vos ordres de travail depuis votre GMAO (SAP PM, Maximo, CARL, Excel…) en **CSV** ou **Excel**,
puis **Réglages → Historique de maintenance → Importer**.

Colonnes reconnues automatiquement, en français ou en anglais (seule la description est obligatoire) :

| Champ | Exemples de noms de colonne |
|---|---|
| Date | date, date début, created on, ActStartDate |
| Machine | machine, équipement, poste technique, asset, AssetID |
| Problème | problème, description, libellé, texte court, ShortText |
| Cause | cause, cause racine, root cause |
| Action | action, travaux réalisés, remède, corrective action |
| Durée | durée (h), heures, temps passé |

Modèle : `docs/modele_export_GMAO.csv` (aussi téléchargeable depuis la page Réglages).
**Conseil** : 2 à 3 ans d'historique, avec la cause et l'action remplies, donnent les meilleurs résultats.
Ré-importer un fichier du même nom remplace l'ancien (pas de doublons).

## 6. Sauvegarde

```powershell
powershell -ExecutionPolicy Bypass -File scripts\backup.ps1
```
Crée `backups\maintenai_AAAA-MM-JJ_HHmm.zip` (comptes, alertes, mesures, diagnostics, manuels, historique,
modèles appris) et garde les 30 dernières. Planifiez-la chaque nuit et copiez `backups` sur un autre disque.

**Restaurer** : arrêtez MaintenAI, dézippez la sauvegarde à la racine du dossier MaintenAI (`maintenai.db` va
dans `data\`), puis redémarrez.

## 7. En cas de problème

| Symptôme | Solution |
|---|---|
| « Passerelle injoignable » | MaintenAI est arrêté : relancez-le (ou redémarrez la session si le service est installé). |
| Une machine reste « Hors ligne » | Le capteur n'envoie plus : alimentation, réseau, clé des capteurs (changée ?). |
| Trop d'alertes sur une machine | Réglages de la machine → sensibilité « précise », ou **Réapprendre** si la machine a changé. |
| Les réponses libres ne viennent pas | Ollama n'est pas démarré : lancez l'application Ollama. Le diagnostic guidé marche quand même. |
| Un manuel n'apparaît pas | Réglages → Documentation technique : attendez la fin de l'indexation (environ 1 minute pour 50 pages). |

## 8. Limites connues (à connaître avant la mise en service)

- Machines couvertes par l'assistant : **pompes centrifuges et moteurs électriques**. Les compresseurs et
  convoyeurs sont surveillés (détection d'anomalies) mais pas encore diagnostiqués.
- La base de connaissances doit être **relue par vos techniciens** lors du pilote.
- La prévision en jours n'est fiable qu'à quelques jours près ; une casse brutale sans signe avant-coureur ne
  peut pas être prévue, mais elle est détectée immédiatement.
