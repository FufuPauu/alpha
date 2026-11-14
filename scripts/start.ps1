param(
    [string]$HostAddress = "127.0.0.1",
    [int]$ApiPort = 8000,
    [int]$DashboardPort = 8501
)

$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root
python launcher.py --host $HostAddress --api-port $ApiPort --dashboard-port $DashboardPort
