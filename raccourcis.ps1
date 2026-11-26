# Cree ou retire les raccourcis du Post-it.
# Fichier volontairement sans accents : PowerShell 5.1 lit mal l'UTF-8 sans BOM.
param(
    [ValidateSet('Bureau', 'DemarrageOn', 'DemarrageOff')]
    [string]$Mode = 'Bureau'
)

$app = Split-Path -Parent $MyInvocation.MyCommand.Path
$startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'Post-it.lnk'

if ($Mode -eq 'DemarrageOff') {
    if (Test-Path -LiteralPath $startup) {
        Remove-Item -LiteralPath $startup -Confirm:$false
        Write-Output 'Le Post-it ne se lancera plus au demarrage.'
    } else {
        Write-Output 'Le Post-it ne se lancait pas au demarrage : rien a faire.'
    }
    exit 0
}

$pyw = $null
foreach ($name in 'pythonw', 'pyw') {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { $pyw = $cmd.Source; break }
}
if (-not $pyw) {
    Write-Output 'Python 3 est introuvable (pythonw). Installez-le puis relancez.'
    exit 1
}

if ($Mode -eq 'Bureau') {
    $dest = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Post-it.lnk'
} else {
    $dest = $startup
}

$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($dest)
$link.TargetPath = $pyw
$link.Arguments = '"' + (Join-Path $app 'postit.py') + '"'
$link.WorkingDirectory = $app
$icon = Join-Path $app 'postit.ico'
if (Test-Path -LiteralPath $icon) { $link.IconLocation = $icon }
$link.Description = 'Post-it'
$link.Save()
Write-Output "Raccourci cree : $dest"
