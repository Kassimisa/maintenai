# Démo MaintenAI en un clic (Windows PowerShell).
#
#   cd C:\maintenai
#   powershell -ExecutionPolicy Bypass -File scripts\demo.ps1
#
# Ouvre 3 fenêtres : la passerelle, une pompe qui tombe en panne (vanne puis surchauffe),
# un compresseur sain ; puis ouvre le tableau de bord dans le navigateur.
# Chronologie (temps réel, vitesse x10) :
#   0-3 min   apprentissage du fonctionnement normal
#   ~4 min    pompe-P201 : vanne partiellement fermée  -> ALERTE, bouton « Diagnostiquer »
#   ~7 min    pompe-P201 : surchauffe du moteur        -> ALERTE
#   tout le temps : compresseur-C301 reste normal (aucune fausse alerte)
# Pour arrêter : fermer les 3 fenêtres (ou Ctrl+C dans chacune).

$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Write-Host "Environnement Python introuvable : $py" -ForegroundColor Red; exit 1 }

function Start-Window($title, $command) {
    Start-Process powershell -WorkingDirectory $root -ArgumentList @(
        "-NoExit", "-Command",
        "`$host.UI.RawUI.WindowTitle = '$title'; `$env:PYTHONIOENCODING = 'utf-8'; & '$py' -W ignore $command")
}

# Ollama (IA locale) : facultatif, le diagnostic guidé marche sans
if (-not (Get-Process ollama -ErrorAction SilentlyContinue)) {
    $ollama = Get-Command ollama -ErrorAction SilentlyContinue
    if ($ollama) { Start-Process $ollama.Source -ArgumentList "serve" -WindowStyle Hidden }
}

Write-Host "1/3  Passerelle MaintenAI..." -ForegroundColor Cyan
Start-Window "MaintenAI - passerelle" "-m maintenai.gateway"
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    try { Invoke-WebRequest http://127.0.0.1:8000 -UseBasicParsing -TimeoutSec 2 | Out-Null; $ready = $true; break }
    catch { if ($_.Exception.Response) { $ready = $true; break }; Start-Sleep -Seconds 1 }
}
if (-not $ready) { Write-Host "La passerelle ne répond pas : regardez sa fenêtre." -ForegroundColor Red; exit 1 }

Write-Host "2/3  Machines virtuelles..." -ForegroundColor Cyan
Start-Window "pompe-P201 (pannes)" "-m maintenai.simulator.send --machine pompe-P201 --speed 10 --duration 6000 --fault vanne@2400:300 --fault surchauffe@4200:300"
Start-Window "compresseur-C301 (sain)" "-m maintenai.simulator.send --machine compresseur-C301 --speed 10 --duration 6000"

Write-Host "3/3  Tableau de bord : http://127.0.0.1:8000" -ForegroundColor Cyan
Start-Process "http://127.0.0.1:8000"
Write-Host "Prêt. Alerte sur pompe-P201 dans ~4 minutes." -ForegroundColor Green
