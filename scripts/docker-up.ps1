# Démarre PFE Agent avec Docker Compose (NE PAS utiliser "Run" sur une seule image).
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

Write-Host "=== PFE Agent — Docker Compose ===" -ForegroundColor Cyan

# 1. Docker Desktop doit tourner
try {
    docker info | Out-Null
} catch {
    Write-Host "ERREUR: Docker Desktop n'est pas démarré. Lancez Docker Desktop puis réessayez." -ForegroundColor Red
    exit 1
}

# 2. Fichier .env obligatoire
if (-not (Test-Path ".env")) {
    if (Test-Path ".env.example") {
        Copy-Item ".env.example" ".env"
        Write-Host "AVERTISSEMENT: .env créé depuis .env.example — éditez-le (JWT, Azure, OAuth)." -ForegroundColor Yellow
    } else {
        Write-Host "ERREUR: fichier .env manquant." -ForegroundColor Red
        exit 1
    }
}

# 3. Fichiers OAuth (optionnels mais requis pour Gmail)
$oauthFiles = @("credentials.json", "token.json", "graph_token.json")
foreach ($f in $oauthFiles) {
    if (-not (Test-Path $f)) {
        Write-Host "AVERTISSEMENT: $f absent — Gmail/Outlook peuvent échouer." -ForegroundColor Yellow
    }
}

# 4. Frontend (repo pfe_agent)
$defaultFrontend = Resolve-Path (Join-Path $Root "..\..\WebstormProjects\pfe_agent") -ErrorAction SilentlyContinue
if (-not $env:FRONTEND_DIR) {
    if ($defaultFrontend -and (Test-Path (Join-Path $defaultFrontend "package.json"))) {
        $env:FRONTEND_DIR = $defaultFrontend.Path
    } else {
        Write-Host "ERREUR: frontend introuvable. Définissez FRONTEND_DIR vers le dossier pfe_agent." -ForegroundColor Red
        Write-Host "  Exemple: `$env:FRONTEND_DIR='C:\Users\USER\WebstormProjects\pfe_agent'" -ForegroundColor Gray
        exit 1
    }
}
Write-Host "Frontend: $env:FRONTEND_DIR" -ForegroundColor Gray

# 5. Build et démarrage
Write-Host "Lancement: docker compose up --build -d ..." -ForegroundColor Cyan
docker compose up --build -d
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Start-Sleep -Seconds 5

# 6. Vérification
Write-Host "`n=== Vérification ===" -ForegroundColor Cyan
docker compose ps

try {
    $health = (Invoke-WebRequest -Uri "http://127.0.0.1:8000/health" -UseBasicParsing -TimeoutSec 10).Content
    Write-Host "API /health : $health" -ForegroundColor Green
} catch {
    Write-Host "API /health : ECHEC — docker compose logs api" -ForegroundColor Red
}

try {
    $code = (Invoke-WebRequest -Uri "http://127.0.0.1:3000/" -UseBasicParsing -TimeoutSec 10).StatusCode
    Write-Host "Frontend : HTTP $code" -ForegroundColor Green
} catch {
    Write-Host "Frontend : ECHEC — docker compose logs frontend" -ForegroundColor Red
}

Write-Host "`nURLs:" -ForegroundColor Cyan
Write-Host "  Frontend : http://localhost:3000"
Write-Host "  API      : http://localhost:8000"
Write-Host "  Health   : http://localhost:8000/health"
Write-Host ""
Write-Host "  Production (nginx, build fige): docker compose build --no-cache frontend && docker compose up -d" -ForegroundColor Gray
Write-Host "  Dev (meme UI que npm start):    docker compose up -d mongodb api && docker compose -f docker-compose.dev.yml up -d" -ForegroundColor Gray
