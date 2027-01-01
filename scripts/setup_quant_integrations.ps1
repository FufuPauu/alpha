$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
$taskPython = Join-Path $taskRoot '.runtime/quant-integrations/Scripts/python.exe'
& (Join-Path $taskRoot '.venv/Scripts/python.exe') -m venv (Join-Path $taskRoot '.runtime/quant-integrations')
if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear el entorno aislado' }
# Exact tested environment. --no-deps deliberately avoids FinRL's unrelated
# Ray/broker/TA-Lib stack; every package used by this bridge is in the lock.
& $taskPython -m pip install --no-deps -r (Join-Path $taskRoot 'integrations/quant-environment.lock.txt')
if ($LASTEXITCODE -ne 0) { throw 'Dependencias cuantitativas incompatibles' }
$env:Path = (Join-Path $taskRoot '.runtime/tools/node-v22.23.5-win-x64') + ';' + $env:Path
Push-Location (Join-Path $taskRoot 'integrations/tradingview')
try {
  & (Join-Path $taskRoot '.runtime/tools/node-v22.23.5-win-x64/npm.cmd') ci --ignore-scripts --no-fund --no-audit
  if ($LASTEXITCODE -ne 0) { throw 'No se pudo instalar TradingView' }
} finally { Pop-Location }
