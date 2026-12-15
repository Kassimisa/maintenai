# MaintenAI : sauvegarde des données de l'usine dans backups\maintenai_AAAA-MM-JJ_HHmm.zip
# Contenu : base (comptes, alertes, mesures, diagnostics), base vectorielle (manuels + historique GMAO indexés),
#           manuels PDF, exports GMAO importés, modèles appris par machine, clé des capteurs.
# Usage : powershell -ExecutionPolicy Bypass -File scripts\backup.ps1   [-Garder 30]
# Conseil : planifiez-la chaque nuit (Planificateur de tâches Windows) et copiez le dossier backups sur un autre disque.
param([int]$Garder = 30)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
New-Item -ItemType Directory -Force backups | Out-Null
$stamp = Get-Date -Format "yyyy-MM-dd_HHmm"
$tmp = Join-Path $env:TEMP "maintenai_backup_$stamp"
New-Item -ItemType Directory -Force $tmp | Out-Null

# Base SQLite : copie cohérente même si la passerelle tourne (API de sauvegarde de SQLite)
if (Test-Path data\maintenai.db) {
  & .venv\Scripts\python.exe -c "import sqlite3,sys; s=sqlite3.connect('data/maintenai.db'); d=sqlite3.connect(sys.argv[1]); s.backup(d); d.close(); s.close()" "$tmp\maintenai.db"
}
foreach ($item in @("data\qdrant", "data\manuals", "data\historique", "models\machines", "data\device_key.txt")) {
  if (Test-Path $item) {
    $dest = Join-Path $tmp $item
    New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
    Copy-Item $item $dest -Recurse -Force -ErrorAction SilentlyContinue
  }
}
$zip = "backups\maintenai_$stamp.zip"
Compress-Archive -Path "$tmp\*" -DestinationPath $zip -Force
Remove-Item $tmp -Recurse -Force
Write-Host ("Sauvegarde créée : {0} ({1:N1} Mo)" -f $zip, ((Get-Item $zip).Length / 1MB))

# Ne garder que les $Garder dernières sauvegardes
Get-ChildItem backups -Filter "maintenai_*.zip" | Sort-Object Name -Descending | Select-Object -Skip $Garder | Remove-Item -Force
