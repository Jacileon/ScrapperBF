# veille_horaire.ps1 — lanceur d'une passe de veille (à planifier chaque heure)
# ============================================================================
# Exécute UNE passe complète : détection des nouveaux Quotidiens SECOP ->
# téléchargement -> stockage R2 (PDF + MD) -> segmentation/MD -> ingestion ->
# communiqués -> critères d'éligibilité (LLM si clé) -> synchronisation.
#
# Les secrets ne sont JAMAIS dans ce fichier : ils sont lus depuis le fichier
# local « .env.veille » (gitignoré) à la racine du projet, s'il existe.
# Copier « .env.veille.exemple » en « .env.veille » et y mettre les vraies clés.
#
# Planification (Planificateur de tâches Windows), une seule commande :
#   $a = "-NoProfile -ExecutionPolicy Bypass -File `"$PWD\scripts\veille_horaire.ps1`""
#   schtasks /Create /TN "VeilleBF horaire" /SC HOURLY `
#       /TR "powershell.exe $a" /RL LIMITED /F
# (ou via l'interface : Déclencheur = toutes les 1 heure ; Action = powershell.exe
#  avec les arguments ci-dessus.)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot        # racine du projet
Set-Location $Root

# 1) Charger les secrets locaux dans l'environnement du process (si présents).
$envFile = Join-Path $Root ".env.veille"
if (Test-Path $envFile) {
    Get-Content $envFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $k, $v = $line.Split("=", 2)
            [Environment]::SetEnvironmentVariable($k.Trim(), $v.Trim(), "Process")
        }
    }
}

# 2) Une passe unique (le Planificateur fournit la cadence horaire).
python "recuperer_nouveaux_pdf_quotidien.py"
exit $LASTEXITCODE
