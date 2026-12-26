param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:BEHIVE_LLM_MODE = 'spark'
$env:BEHIVE_ALLOW_CLOUD_LLM = '0'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
# Never start an old image with the previous GPT configuration.
python -B -c "from behive.engine.spark_inference import inference_status; import json,sys; s=inference_status(); print(json.dumps(s)); sys.exit(0 if s['ready'] and s['mode']=='spark' else 1)"
if($LASTEXITCODE -ne 0){throw 'Spark Qwen is not ready. BeHive was not started; GPT is disabled.'}
$os = Get-CimInstance Win32_OperatingSystem
$freeGB = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
Write-Host "Free Windows RAM: $freeGB GB"
if($CheckOnly){return}
if($freeGB -lt 2){throw 'Not enough free Windows RAM to rebuild/start BeHive safely. Close other apps and retry. No containers were started.'}
docker compose -f docker-compose.yml config --quiet
if($LASTEXITCODE -ne 0){throw 'Compose configuration check failed.'}
docker compose -f docker-compose.yml up -d --build behive
if($LASTEXITCODE -ne 0){throw 'BeHive build/start failed. Check Docker; no cloud fallback was enabled.'}
$port = 8091
$portSetting = Get-Content .env | Where-Object { $_ -match '^BEHIVE_PORT=\d+$' } | Select-Object -Last 1
if($portSetting){$port = [int]($portSetting.Split('=')[1])}
$url = "http://localhost:$port/health/llm"
$deadline=(Get-Date).AddMinutes(2)
do {
  try {
    $status=Invoke-RestMethod -Uri $url -TimeoutSec 5
    if($status.ready -and $status.mode -eq 'spark' -and -not $status.cloud_authorized){
      Write-Host "BeHive is ready with Spark Qwen. Open http://localhost:$port/app"
      exit 0
    }
  } catch {}
  Start-Sleep -Seconds 3
} while((Get-Date) -lt $deadline)
throw 'BeHive started but Spark readiness could not be verified. Do not assume inference is ready.'
