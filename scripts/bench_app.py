"""Python 版と Rust 版の画面の速さとメモリを、同じ操作・同じ設定で比べる（Windows 専用）。

    uv run python scripts/bench_app.py [--runs 3] [--folder samples] [--settings rust/target/release/csv_viewer.toml]

- Rust 版は rust/target/release/csv_viewer.exe を一時フォルダに写し、設定ファイルの写しと並べて
  --bench-ops で起動する（exe と同じフォルダの設定ファイルを使うので、元の設定を書き換えない）。
- Python 版は scripts/bench_gui.py を .venv の Python で動かす（設定ファイルの写しを渡す）。
- 「起動から最初の表まで」は、起動を命じた時刻から、アプリが最初の表を描き終えた時刻まで。
- メモリは操作を全部終えたときの、子プロセス（WebView2 など）を含めた合計。
操作ごとに、何回か測った中央値を並べる。
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUST_EXE = ROOT / "rust" / "target" / "release" / "csv_viewer.exe"
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
TIMEOUT = 600

MEMORY_SCRIPT = r"""
$all = Get-CimInstance Win32_Process | Select-Object ProcessId, ParentProcessId, WorkingSetSize, PrivatePageCount
$ids = New-Object System.Collections.Generic.HashSet[uint32]
[void]$ids.Add([uint32]{pid})
do {{
  $added = $false
  foreach ($p in $all) {{ if ($ids.Contains([uint32]$p.ParentProcessId) -and $ids.Add([uint32]$p.ProcessId)) {{ $added = $true }} }}
}} while ($added)
$mine = $all | Where-Object {{ $ids.Contains([uint32]$_.ProcessId) }}
"{{0}} {{1}} {{2}}" -f ($mine | Measure-Object WorkingSetSize -Sum).Sum, ($mine | Measure-Object PrivatePageCount -Sum).Sum, $mine.Count
"""


def memory_of_tree(pid: int) -> dict:
    """pid とその子孫のプロセスの、作業セットとプライベートメモリの合計（MB）。"""
    output = subprocess.run(
        ["powershell", "-NoProfile", "-Command", MEMORY_SCRIPT.format(pid=pid)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    working, private, count = (int(v) for v in output[:3])
    return {"working_mb": working / 2**20, "private_mb": private / 2**20, "processes": count}


def kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)


def follow(lines, started: float) -> tuple[dict[str, float], float, dict[str, list]]:
    """記録を読み、操作ごとの秒数と、起動から最初の表までの秒数を返す（done で止まる）。"""
    steps: dict[str, float] = {}
    shapes: dict[str, list] = {}
    first = float("nan")
    deadline = time.time() + TIMEOUT
    for line in lines():
        if time.time() > deadline:
            raise TimeoutError("計測が終わりません")
        line = line.strip()
        if not line.startswith("{"):
            continue
        record = json.loads(line)
        if record["name"] == "first":
            first = (record["epoch"] - started) / 1000
        elif record["name"] == "done":
            break
        elif "seconds" in record:
            steps[record["name"]] = record["seconds"][0]
            shapes[record["name"]] = record.get("shape")
    return steps, first, shapes


def run_rust(folder: Path, settings: Path) -> dict:
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        exe = work / "csv_viewer.exe"
        shutil.copy(RUST_EXE, exe)
        shutil.copy(settings, work / "csv_viewer.toml")
        log = work / "bench.log"
        log.touch()
        started = time.time() * 1000
        process = subprocess.Popen(
            [str(exe), str(folder), "--bench-ops"],
            env={**__import__("os").environ, "CSV_VIEWER_LOG": str(log)},
        )

        def lines():
            with log.open(encoding="utf-8") as f:
                while True:
                    line = f.readline()
                    if line:
                        yield line
                    elif process.poll() is not None:
                        raise RuntimeError("Rust 版が途中で終わりました")
                    else:
                        time.sleep(0.05)

        try:
            steps, first, shapes = follow(lines, started)
            time.sleep(1)
            memory = memory_of_tree(process.pid)
        finally:
            kill_tree(process.pid)
            process.wait()
            time.sleep(0.5)  # exe を消せるように
    return {"steps": steps, "first": first, "memory": memory, "shapes": shapes}


def run_python(folder: Path, settings: Path) -> dict:
    with tempfile.TemporaryDirectory() as work:
        copy = Path(work) / "csv_viewer.toml"
        shutil.copy(settings, copy)
        started = time.time() * 1000
        process = subprocess.Popen(
            [str(PYTHON), str(ROOT / "scripts" / "bench_gui.py"), str(folder), "--settings", str(copy)],
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        try:
            steps, first, shapes = follow(lambda: iter(process.stdout.readline, ""), started)
            time.sleep(1)
            memory = memory_of_tree(process.pid)
        finally:
            kill_tree(process.pid)
            process.wait()
    return {"steps": steps, "first": first, "memory": memory, "shapes": shapes}


def median(values: list[float]) -> float:
    return statistics.median(values) if values else float("nan")


def seconds_text(value: float) -> str:
    return f"{value:.2f} 秒" if value >= 0.1 else f"{value * 1000:.0f} ms"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--folder", default=str(ROOT / "samples"))
    parser.add_argument("--settings", default=str(ROOT / "rust" / "target" / "release" / "csv_viewer.toml"))
    parser.add_argument("--json", help="結果を JSON で書き出すファイル")
    args = parser.parse_args()
    folder, settings = Path(args.folder).resolve(), Path(args.settings).resolve()

    results: dict[str, list[dict]] = {"Python": [], "Rust": []}
    for i in range(args.runs):
        for name, runner in (("Python", run_python), ("Rust", run_rust)):
            print(f"{name} {i + 1} 回目…", file=sys.stderr, flush=True)
            results[name].append(runner(folder, settings))
    if args.json:
        Path(args.json).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

    names = ["起動から最初の表まで"] + list(results["Rust"][0]["steps"])
    print("| 操作 | Python 版 | Rust 版 | 速さ |")
    print("|---|---:|---:|---:|")
    for name in names:
        values = {}
        for app, runs in results.items():
            if name == "起動から最初の表まで":
                values[app] = median([r["first"] for r in runs])
            else:
                values[app] = median([r["steps"][name] for r in runs if name in r["steps"]])
        ratio = values["Python"] / values["Rust"] if values["Rust"] > 0 else float("nan")
        print(f"| {name} | {seconds_text(values['Python'])} | {seconds_text(values['Rust'])} | {ratio:.1f} 倍 |")
    for key, label in (("working_mb", "メモリ（作業セット）"), ("private_mb", "メモリ（プライベート）")):
        py = median([r["memory"][key] for r in results["Python"]])
        rs = median([r["memory"][key] for r in results["Rust"]])
        print(f"| {label} | {py:,.0f} MB | {rs:,.0f} MB | {py / rs:.1f} 分の 1 |")
    for name in names[1:]:
        shapes = {app: runs[0]["shapes"].get(name) for app, runs in results.items()}
        if shapes["Python"] != shapes["Rust"]:
            print(f"注意: 「{name}」のあとの表の大きさが違う: {shapes}", file=sys.stderr)
    print(f"| プロセスの数 | {results['Python'][0]['memory']['processes']} | {results['Rust'][0]['memory']['processes']} | |")


if __name__ == "__main__":
    main()
