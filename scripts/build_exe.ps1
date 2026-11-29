# csv_viewer.exe を dist\ に作る（PyInstaller の --onefile）。
# 使い方: プロジェクトのフォルダで  .\scripts\build_exe.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

uv run pyinstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name csv_viewer `
    --paths src `
    --exclude-module tkinter `
    src\csv_viewer\__main__.py

Write-Host "作成しました: $(Resolve-Path dist\csv_viewer.exe)"
