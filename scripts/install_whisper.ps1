# Entrada de compatibilidad. El arranque desde CMD no requiere cambiar politicas.
param(
    [ValidateSet("openai", "faster")][string]$Motor,
    [switch]$Diarizacion,
    [switch]$Turnos,
    [switch]$Repair
)
$ErrorActionPreference = "Stop"
$arguments = if ($Repair) { @("repair") } else { @("install") }
$arguments = @($arguments)
if ($Motor) { $arguments += $Motor }
if ($Diarizacion) { $arguments += "--diarizacion" }
if ($Turnos) { $arguments += "--turnos" }
& (Join-Path $PSScriptRoot "..\main.cmd") @arguments
exit $LASTEXITCODE
