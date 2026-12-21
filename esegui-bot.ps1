# Esegue il bot una volta sul PC e salva il log in logs\ (solo per prove: dal 21/12/2026 il bot gira su GitHub Actions).
# Uso manuale:  powershell -ExecutionPolicy Bypass -File esegui-bot.ps1 [--dry-run]
$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
# preferisce l'ambiente virtuale del progetto, poi Python 3.12 di sistema, poi quello nel PATH
$py = Join-Path $root 'bot-annunci-pc\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe' }
if (-not (Test-Path $py)) { $py = 'python' }

$logs = Join-Path $root 'logs'
New-Item -ItemType Directory -Force $logs | Out-Null
$log = Join-Path $logs ("bot_{0}.log" -f (Get-Date -Format 'yyyy-MM-dd'))

# senza token il bot segnerebbe gli annunci come "visti" senza inviarli: meglio non partire
if ($args -notcontains '--dry-run' -and -not $env:TELEGRAM_TOKEN -and
    -not (Select-String -Path (Join-Path $root '.env') -Pattern '^TELEGRAM_TOKEN=.+' -Quiet -ErrorAction SilentlyContinue)) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') STOP: manca TELEGRAM_TOKEN nel file .env" | Out-File $log -Append -Encoding utf8
    exit 1
}

$env:PYTHONIOENCODING = 'utf-8'
Set-Location (Join-Path $root 'bot-annunci-pc')
"===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') =====" | Out-File $log -Append -Encoding utf8
# cmd scrive i byte di Python così come sono (UTF-8), senza ricodifiche di PowerShell
cmd /c "`"$py`" -m bot.main $($args -join ' ') >> `"$log`" 2>&1"
"exit $LASTEXITCODE" | Out-File $log -Append -Encoding utf8

# conserva solo gli ultimi 14 giorni di log
Get-ChildItem $logs -Filter 'bot_*.log' | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-14) } | Remove-Item -Force
