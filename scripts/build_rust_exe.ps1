# Rust 版の csv_viewer.exe を dist\rust\ に作る（Tauri。1 つの exe で、インストーラーは作らない）。
# 使い方: プロジェクトのフォルダで  .\scripts\build_rust_exe.ps1
#   -SkipTests  テスト（Rust のテスト・型チェック・Vitest）を飛ばして exe だけ作る
# 要るもの: Rust（cargo）、Node.js（npm）。実行する PC には WebView2（Windows 10/11 には入っている）。
param([switch]$SkipTests)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$app = Join-Path $root "rust\app"
$built = Join-Path $root "rust\target\release\csv_viewer.exe"
$out = Join-Path $root "dist\rust"

# 外のコマンドが失敗したら止める（$ErrorActionPreference は外のコマンドには効かない）
function Invoke-Step([string]$title, [scriptblock]$command) {
    Write-Host "== $title" -ForegroundColor Cyan
    & $command
    if ($LASTEXITCODE -ne 0) { throw "$title に失敗しました（終了コード $LASTEXITCODE）" }
}

# 作り直す exe が動いていると上書きできないので、先に知らせて止める
$running = Get-Process csv_viewer -ErrorAction SilentlyContinue | Where-Object { $_.Path -in @($built, (Join-Path $out "csv_viewer.exe")) }
if ($running) {
    throw "Rust 版の csv_viewer.exe が動いています（PID $($running.Id -join ', ')）。閉じてからもう一度実行してください。"
}

Push-Location $app
try {
    if (-not (Test-Path "node_modules")) {
        Invoke-Step "画面の部品を入れる（初回だけ）" { npm ci }
    }
    if (-not $SkipTests) {
        Invoke-Step "Rust のテスト" { cargo test -q -p csv_viewer_core --manifest-path (Join-Path $root "rust\Cargo.toml") }
        Invoke-Step "型チェック" { npx tsc --noEmit }
        Invoke-Step "画面のテスト（Vitest）" { npx vitest run }
    }
    Invoke-Step "exe を作る" { npx tauri build }
}
finally {
    Pop-Location
}

New-Item -ItemType Directory -Force $out | Out-Null
Copy-Item $built (Join-Path $out "csv_viewer.exe") -Force
$exe = Get-Item (Join-Path $out "csv_viewer.exe")
Write-Host ("作成しました: {0}（{1:N1} MB）" -f $exe.FullName, ($exe.Length / 1MB)) -ForegroundColor Green
Write-Host "設定ファイル csv_viewer.toml は、はじめて起動したときに exe と同じフォルダに作られます。"
