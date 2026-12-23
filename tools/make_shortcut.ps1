# Puts a Holotank icon on the desktop. Run again if you move the project folder.
param([string]$Folder = [Environment]::GetFolderPath('Desktop'))
$project = Split-Path $PSScriptRoot -Parent
$link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $Folder 'Holotank.lnk'))
$link.TargetPath = Join-Path $project 'Start Holotank.bat'
$link.WorkingDirectory = $project
$link.IconLocation = (Join-Path $project 'holotank.ico') + ',0'
$link.Description = 'Start the Holotank server'
$link.Save()
