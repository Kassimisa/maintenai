# MaintenAI : installation sur un poste Windows (PC de l'usine ou serveur local)
# Usage : powershell -ExecutionPolicy Bypass -File scripts\install.ps1
#   -SansIA       : ne pas télécharger les modèles d'IA locale (le diagnostic guidé marche quand même)
#   -Service      : démarrer MaintenAI automatiquement à l'ouverture de session Windows
param([switch]$SansIA, [switch]$Service)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
Write-Host "== MaintenAI $(Get-Content VERSION) : installation dans $root ==" -ForegroundColor Cyan

# 1. Python 3.10 ou plus
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { throw "Python introuvable. Installez Python 3.11 depuis https://www.python.org/downloads/ (cochez 'Add python.exe to PATH'), puis relancez." }
$v = & python -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')"
if ([version]$v -lt [version]"3.10") { throw "Python $v trop ancien : il faut Python 3.10 ou plus." }
Write-Host "[1/5] Python $v trouvé"

# 2. Environnement et dépendances
if (-not (Test-Path ".venv\Scripts\python.exe")) { & python -m venv .venv }
& .venv\Scripts\python.exe -m pip install --quiet --upgrade pip
& .venv\Scripts\python.exe -m pip install --quiet -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Échec de l'installation des dépendances (voir le message ci-dessus)." }
Write-Host "[2/5] Dépendances installées"

# 3. IA locale (Ollama) : rien ne sort de l'usine
if ($SansIA) {
  Write-Host "[3/5] IA locale ignorée (-SansIA) : diagnostic guidé seul, sans réponses libres ni recherche dans les manuels"
} elseif (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
  Write-Host "[3/5] Ollama n'est pas installé. Installez-le depuis https://ollama.com/download puis relancez ce script." -ForegroundColor Yellow
} else {
  $chat = if ($env:MAINTENAI_CHAT_MODEL) { $env:MAINTENAI_CHAT_MODEL } else { "qwen3.5:9b" }
  $emb = if ($env:MAINTENAI_EMBED_MODEL) { $env:MAINTENAI_EMBED_MODEL } else { "nomic-embed-text" }
  & ollama pull $emb
  & ollama pull $chat
  Write-Host "[3/5] Modèles d'IA locale prêts ($emb, $chat)"
}

# 4. Dossiers de données
New-Item -ItemType Directory -Force data\manuals, data\historique, backups | Out-Null
Write-Host "[4/5] Dossiers prêts : copiez les manuels PDF de vos machines dans data\manuals (ou ajoutez-les depuis Réglages)"

# 5. Vérification
& .venv\Scripts\python.exe -m pytest -q tests
if ($LASTEXITCODE -ne 0) { Write-Host "[5/5] Des tests échouent : contactez le support MaintenAI avant la mise en service." -ForegroundColor Yellow }
else { Write-Host "[5/5] Tests automatiques : OK" }

if ($Service) {
  $action = New-ScheduledTaskAction -Execute "$root\.venv\Scripts\python.exe" -Argument "-m maintenai.gateway --host 0.0.0.0" -WorkingDirectory $root
  $trigger = New-ScheduledTaskTrigger -AtLogOn
  $settings = New-ScheduledTaskSettingsSet -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
  Register-ScheduledTask -TaskName "MaintenAI" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
  Write-Host "MaintenAI démarrera automatiquement à l'ouverture de session (tâche planifiée 'MaintenAI', redémarrage auto en cas d'arrêt)."
}

Write-Host ""
Write-Host "Installation terminée. Pour démarrer :" -ForegroundColor Green
Write-Host "  .venv\Scripts\python.exe -m maintenai.gateway            (ce poste seulement)"
Write-Host "  .venv\Scripts\python.exe -m maintenai.gateway --host 0.0.0.0   (accessible depuis le réseau de l'usine)"
Write-Host "Puis ouvrez http://127.0.0.1:8000 et créez le compte administrateur."
