import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
OVERVIEWS_DIR = REPO_ROOT / "data" / "overviews"
EVENTS_PATH = REPO_ROOT / "data" / "events.json"
STATE_PATH = REPO_ROOT / ".git" / "local_tracking_state.json"
LOG_PATH = REPO_ROOT / ".git" / "sync_local_events.log"

US_RESEARCH_DIR = Path(r"C:\Users\yomin\OneDrive\Desktop\美股個股 基本面研究PDF資料")
TW_RESEARCH_DIR = Path(r"C:\Users\yomin\OneDrive\Desktop\台灣個股 基本面研究PDF資料")


def now_tw() -> str:
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str):
    line = f"[{now_tw()}] {msg}"
    print(line)
    try:
        prev = LOG_PATH.read_text(encoding="utf-8", errors="ignore").splitlines() if LOG_PATH.exists() else []
        prev.append(line)
        LOG_PATH.write_text("\n".join(prev[-120:]) + "\n", encoding="utf-8")
    except Exception:
        pass


def is_tw_ticker(ticker: str) -> bool:
    return bool(re.fullmatch(r"\d{4,6}[A-Za-z]?", ticker.strip()))


def compute_tracking_fingerprint() -> tuple[str, int]:
    tickers = sorted(p.stem.upper() for p in OVERVIEWS_DIR.glob("*.json"))
    records = []
    for t in tickers:
        base = TW_RESEARCH_DIR if is_tw_ticker(t) else US_RESEARCH_DIR
        tdir = base / t
        if not tdir.is_dir():
            continue
        cands = sorted(tdir.glob("*追蹤清單*.txt"))
        if not cands:
            continue
        latest = cands[-1]
        st = latest.stat()
        records.append(f"{t}|{latest.name}|{int(st.st_mtime)}|{st.st_size}")
    digest = hashlib.sha256("\n".join(records).encode("utf-8")).hexdigest()
    return digest, len(records)


def run_cmd(args: list[str]) -> subprocess.CompletedProcess:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        args,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
    )


def main():
    force = "--force" in sys.argv
    dry_run = "--no-push" in sys.argv

    fp, count = compute_tracking_fingerprint()
    prev_fp = None
    if STATE_PATH.exists():
        try:
            prev_fp = json.loads(STATE_PATH.read_text(encoding="utf-8")).get("fingerprint")
        except Exception:
            prev_fp = None

    if not force and prev_fp == fp:
        log(f"No tracking TXT changes across {count} tickers. Skipped.")
        return

    log(f"Detected tracking TXT update (tickers={count}, force={force}). Running update_events.py...")
    res = run_cmd([sys.executable, str(REPO_ROOT / "scripts" / "update_events.py"), "--local-only"])
    if res.returncode != 0:
        log(f"ERROR update_events.py failed: {res.stderr.strip() or res.stdout.strip()}")
        sys.exit(1)

    diff_ev = run_cmd(["git", "diff", "--quiet", "--", "data/events.json"])
    if diff_ev.returncode == 0:
        STATE_PATH.write_text(json.dumps({"fingerprint": fp, "updated_at": now_tw()}, indent=2), encoding="utf-8")
        log("events.json unchanged after rebuild. Fingerprint updated, nothing to push.")
        return

    if dry_run:
        log("Dry-run (--no-push): events.json updated locally.")
        return

    # Check if there are other unstaged changes besides data/events.json
    status_res = run_cmd(["git", "status", "--porcelain"])
    other_dirty = any(
        line.strip() and not line.strip().endswith("data/events.json")
        for line in status_res.stdout.splitlines()
    )

    stashed = False
    try:
        run_cmd(["git", "add", "data/events.json"])
        if other_dirty:
            st = run_cmd(["git", "stash", "push", "--keep-index", "-m", "auto-sync-events-temp"])
            stashed = st.returncode == 0 and "No local changes" not in st.stdout

        cm = run_cmd(["git", "commit", "-m", "chore: auto-sync local tracking list events"])
        if cm.returncode != 0:
            log(f"WARN git commit: {cm.stderr.strip() or cm.stdout.strip()}")
            return

        pl = run_cmd(["git", "pull", "--rebase"])
        if pl.returncode != 0:
            log(f"ERROR git pull --rebase failed: {pl.stderr.strip() or pl.stdout.strip()}")
            run_cmd(["git", "rebase", "--abort"])
            return

        ps = run_cmd(["git", "push"])
        if ps.returncode != 0:
            log(f"ERROR git push failed: {ps.stderr.strip() or ps.stdout.strip()}")
            return

        STATE_PATH.write_text(json.dumps({"fingerprint": fp, "updated_at": now_tw()}, indent=2), encoding="utf-8")
        log("SUCCESS: synced local tracking TXT -> data/events.json -> GitHub Pages.")
    finally:
        if stashed:
            run_cmd(["git", "stash", "pop"])


if __name__ == "__main__":
    main()
