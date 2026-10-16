<#
    DocMaster - one-click bootstrap (Windows / Docker Desktop).

    The pure-Docker path makes DocMaster cross-platform with one command. This
    script generates throwaway dev secrets into .env, starts the Compose stack,
    waits for health, and prints the URL. Set $env:DM_WITH_LLM = "1" to also
    start the local Ollama runtime and pull models (multi-GB; opt-in).

    Logging follows the DocMaster PowerShell transcript standard.
#>

$ErrorActionPreference = "Stop"

$AppName          = "DocMaster-Bootstrap"
$TranscriptFolder = Join-Path $env:TEMP $AppName
$CurrentDate      = Get-Date -Format "MM-dd-yyyy_HH-mm-ss"
$TranscriptFile   = Join-Path $TranscriptFolder "${AppName}_${CurrentDate}.log"
New-Item -ItemType Directory -Force -Path $TranscriptFolder | Out-Null
Start-Transcript -Path $TranscriptFile -Append | Out-Null

$Port    = if ($env:DM_APP_PORT) { $env:DM_APP_PORT } else { "8080" }
$WithLlm = ($env:DM_WITH_LLM -eq "1")
$Root    = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
$status  = "ok"

function Write-Log($msg) { Write-Host ("[{0}] {1}" -f (Get-Date -Format o), $msg) }

function New-Hex([int]$bytes) {
    $b = New-Object 'System.Byte[]' $bytes
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    ($b | ForEach-Object { $_.ToString('x2') }) -join ''
}
function New-B64([int]$bytes) {
    $b = New-Object 'System.Byte[]' $bytes
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    [Convert]::ToBase64String($b)
}

try {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw "Docker not found. Install Docker Desktop: https://docs.docker.com/desktop/"
    }
    docker compose version *> $null
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose v2 plugin not found ('docker compose')." }

    Set-Location $Root

    if (-not (Test-Path ".env")) {
        Write-Log "Generating .env with random dev secrets"
        @(
            "DM_DB_PASSWORD=$(New-Hex 16)",
            "DM_REDIS_PASSWORD=$(New-Hex 16)",
            "POSTGRES_SUPERUSER_PASSWORD=$(New-Hex 16)",
            "DM_VAULT_KEY=$(New-B64 32)"
        ) | Set-Content -Path ".env" -Encoding ascii
    }
    else {
        Write-Log ".env already present; leaving it untouched"
    }

    $composeArgs = @("up", "-d", "--build")
    if ($WithLlm) { $composeArgs = @("--profile", "llm") + $composeArgs }
    Write-Log ("Starting stack: docker compose {0}" -f ($composeArgs -join ' '))
    docker compose @composeArgs
    if ($LASTEXITCODE -ne 0) { throw "docker compose up failed." }

    Write-Log "Waiting for health at http://localhost:$Port/dm/sentinel/health ..."
    $ok = $false
    for ($i = 0; $i -lt 60; $i++) {
        try {
            $r = Invoke-WebRequest -UseBasicParsing "http://localhost:$Port/dm/sentinel/health" -TimeoutSec 4
            if ($r.StatusCode -eq 200) { $ok = $true; break }
        }
        catch { }
        Start-Sleep -Seconds 3
    }
    if ($ok) {
        Write-Log "DocMaster is up -> http://localhost:$Port"
    }
    else {
        Write-Log "WARN: health not green yet; check: docker compose logs -f core"
        $status = "unhealthy"
    }
}
catch {
    $status = "error"
    Write-Log ("ERROR: {0}" -f $_.Exception.Message)
}
finally {
    Write-Host ""
    Write-Host "============================================================"
    Write-Host " DocMaster bootstrap: $status"
    Write-Host "   UI / API : http://localhost:$Port"
    Write-Host "   Log      : $TranscriptFile"
    Write-Host "   Models   : set `$env:DM_WITH_LLM = '1' to fetch local models"
    Write-Host "============================================================"
    Stop-Transcript | Out-Null
}
