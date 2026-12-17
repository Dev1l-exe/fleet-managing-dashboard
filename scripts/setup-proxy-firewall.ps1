# Run elevated on the dashboard host.
# Allows fleet stations to reach the filtering proxy (8081) and PAC server (8082).
param(
    [string]$RemoteAddress = "LocalSubnet"
)

$ErrorActionPreference = "Stop"
$name = "Fleet Password Lock Proxy"

Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue |
    Remove-NetFirewallRule

New-NetFirewallRule `
    -DisplayName $name `
    -Direction Inbound `
    -Action Allow `
    -Protocol TCP `
    -LocalPort 8081,8082 `
    -RemoteAddress $RemoteAddress `
    -Profile Any | Out-Null

Write-Output "Firewall rule '$name' allows TCP 8081,8082 from $RemoteAddress."
