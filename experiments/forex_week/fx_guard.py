"""Safety harness for the bot changing its own code during the forex week.

The check-ins may improve fx_paper.py, fx_chart.py and fx_review.py. This file
makes each change a transaction that either passes every check or is undone:

    fx_guard.py begin "why"   pause the every-minute task and back the code up
    ... edit the code, add a test to test_fx_extra.py ...
    fx_guard.py finish        run every check; on failure restore the backup;
                              restart the every-minute task either way

    fx_guard.py verify        run the checks without changing anything
    fx_guard.py restore NN    put back the code from backup NN
    fx_guard.py seal          setup only: record the hashes of the frozen files

Checks: the frozen files are untouched, the experiment's rules still have their
original values, every test passes, and the CLI runs end to end on a copy of
the real account. It is standalone on purpose, so it works when fx_paper.py is
broken. The check-ins must never edit this file.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSIONS = HERE / "versions"
OPEN = VERSIONS / "OPEN"
SEAL = HERE / "guard.seal.json"
TASK = "ForexWeekBot"
EDITABLE = ["fx_paper.py", "fx_chart.py", "fx_review.py", "test_fx_extra.py", "PLAYBOOK.md"]
FROZEN = ["test_fx_paper.py", "RUNBOOK.md", "fx_guard.py"]
# The rules of the experiment. Changing any of these would make the result meaningless.
LOCKED = {
    "START_BALANCE": 100.0, "MAX_LEVERAGE": 100.0, "STOP_OUT_LEVEL": 0.5,
    "WINDOW_OPEN": "2026-12-06 22:00:00+00:00", "WINDOW_CLOSE": "2026-12-11 21:00:00+00:00",
    "STALE_AFTER": "0 days 00:20:00",
    "PAIRS": {"EURUSD": 1.0, "USDJPY": 1.2, "GBPUSD": 1.4, "AUDUSD": 1.2, "USDCAD": 1.6,
              "USDCHF": 1.5, "NZDUSD": 1.8, "EURJPY": 1.8, "GBPJPY": 2.6, "EURGBP": 1.4},
}
PROBE = ("import json, fx_paper as f; print(json.dumps({k: (v if isinstance(v, (int, float, dict)) else str(v)) "
         "for k, v in ((k, getattr(f, k)) for k in %r)}))" % list(LOCKED))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(cmd: list, home: Path | None = None, timeout: int = 300):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    if home:
        env["FX_HOME"] = str(home)
    p = subprocess.run(cmd, cwd=HERE, env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).strip()


def task(action: str) -> str:
    """Enable, disable or query the every-minute Windows task. Never raises."""
    ps = {"disable": f"Disable-ScheduledTask -TaskName {TASK} | Out-Null; (Get-ScheduledTask {TASK}).State",
          "enable": f"Enable-ScheduledTask -TaskName {TASK} | Out-Null; (Get-ScheduledTask {TASK}).State",
          "state": f"(Get-ScheduledTask {TASK}).State"}[action]
    try:
        code, out = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=60)
        return out.splitlines()[-1] if out and code == 0 else f"unknown ({out[-200:]})"
    except Exception as err:
        return f"unknown ({err})"


def verify() -> bool:
    results = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"\n{detail}" if detail and not ok else ""))

    if SEAL.exists():
        seal = json.loads(SEAL.read_text(encoding="utf-8"))
        changed = [f for f in FROZEN if not (HERE / f).exists() or sha(HERE / f) != seal.get(f)]
        check("frozen files untouched (original tests, runbook, guard)", not changed, "changed: " + ", ".join(changed))
    else:
        check("frozen files untouched", False, "guard.seal.json is missing")

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        code, out = run([sys.executable, "-c", PROBE], home)
        try:
            got = json.loads(next(l for l in reversed(out.splitlines()) if l.startswith("{"))) if code == 0 else None
        except (ValueError, StopIteration):
            got = None
        diff = [k for k in LOCKED if got is None or got.get(k) != LOCKED[k]]
        check("experiment rules unchanged (balance, leverage, stop-out, window, spreads)", not diff,
              ("fx_paper.py does not import:\n" + out[-1500:]) if got is None else "changed: " + ", ".join(diff))

        tests = sorted(p.name for p in HERE.glob("test_*.py"))
        code, out = run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests])
        check(f"all tests pass ({out.splitlines()[-1] if out else 'no output'})", code == 0, out[-3000:])

        for name in ("state.json", "bars_cache.pkl"):
            if (HERE / name).exists():
                shutil.copyfile(HERE / name, home / name)
        if (home / "state.json").exists():
            for cmd in ("status", "quotes", "review", "report", "dashboard", "tick"):
                code, out = run([sys.executable, str(HERE / "fx_paper.py"), cmd], home)
                check(f"`{cmd}` runs on a copy of the real account", code == 0, out[-1500:])
            page = home / "dashboard.html"
            check("dashboard page is produced", page.exists() and page.stat().st_size > 10_000)
            log = home / "tick.log"
            check("the every-minute tick logs no error", not log.exists(),
                  log.read_text(encoding="utf-8")[-800:] if log.exists() else "")
        else:
            check("end-to-end run", False, "state.json is missing")
    print(f"Every-minute task {TASK}: {task('state')}")
    print("VERIFY " + ("PASSED" if all(results) else "FAILED"))
    return all(results)


def backup(reason: str) -> Path:
    VERSIONS.mkdir(exist_ok=True)
    n = 1 + max([int(p.name[:2]) for p in VERSIONS.iterdir() if p.is_dir() and p.name[:2].isdigit()] or [0])
    dest = VERSIONS / f"{n:02d}-{datetime.now(timezone.utc):%Y%m%d-%H%M}"
    dest.mkdir()
    for name in EDITABLE + ["state.json"]:
        if (HERE / name).exists():
            shutil.copyfile(HERE / name, dest / name)
    (dest / "reason.txt").write_text(reason + "\n", encoding="utf-8")
    return dest


def restore(dest: Path) -> None:
    """Put the code back. The playbook and the account are never rolled back."""
    for name in EDITABLE:
        if name.endswith(".py") and (dest / name).exists():
            shutil.copyfile(dest / name, HERE / name)


def main(argv: list) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "verify":
        return 0 if verify() else 1
    if cmd == "seal":
        SEAL.write_text(json.dumps({f: sha(HERE / f) for f in FROZEN}, indent=1), encoding="utf-8")
        print("Sealed: " + ", ".join(FROZEN))
        return 0
    if cmd == "begin":
        if len(argv) < 2:
            print("usage: fx_guard.py begin \"what is being changed and why\"")
            return 2
        if OPEN.exists():
            print(f"A change is already open ({OPEN.read_text(encoding='utf-8').strip()}). Run `finish` first.")
            return 2
        print(f"Every-minute task {TASK}: {task('disable')} (paused while the code changes; fills are replayed "
              f"when it restarts)")
        dest = backup(argv[1])
        OPEN.write_text(dest.name, encoding="utf-8")
        print(f"Backup saved to {dest}. Edit the code, add a test to test_fx_extra.py, then run `finish`.")
        return 0
    if cmd == "finish":
        if not OPEN.exists():
            print("No change is open. Use `begin` first, or `verify` to only run the checks.")
            return 2
        dest = VERSIONS / OPEN.read_text(encoding="utf-8").strip()
        ok = verify()
        if ok:
            print("CHANGE KEPT.")
        else:
            restore(dest)
            print(f"\nCHANGE ROLLED BACK to {dest.name}. Re-checking the restored code:")
            if not verify():
                print("The restored code also fails. Stop changing code and report this to the user.")
        OPEN.unlink()
        print(f"Every-minute task {TASK}: {task('enable')}")
        return 0 if ok else 3
    if cmd == "restore":
        match = [p for p in VERSIONS.iterdir() if p.is_dir() and p.name.startswith(f"{int(argv[1]):02d}-")]
        if not match:
            print(f"no backup {argv[1]}")
            return 2
        restore(match[0])
        print(f"Code restored from {match[0].name}.")
        return 0 if verify() else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
