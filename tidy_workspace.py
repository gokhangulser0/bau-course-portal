"""One-time tidy-up of the quiz_system_claude folder (run once, then this file deletes itself).

    python tidy_workspace.py          # shows what will move, asks before changing anything

New layout:
    portal_data/              grades_database.xlsx, courses_config.json, announcements.json, class_status.csv,
                              portal_meta.json, portal_updates.json   (the web portal reads these; on GitHub)
    <term>_workbooks/         every course workbook of that term (e.g. 26-27fall_workbooks/MCH2008_grades.xlsx)
    local/                    backups/, review_queue/, archives/, term_archive/, billing_ledger.json,
                              revision_log.json, rubric.txt   (this computer only, never on GitHub)
    input/rosters/            university roster exports (Ogretim Elemani Not Excel Raporu*.xlsx)
    tools/                    command-line helpers (already there)
Removed: the old push_homework.py / push_midterm.py / manuel_push.py wrappers, cleanup_workspace.py,
legacy/ (its scripts are in local/archives/legacy_scripts_v1.zip) and the root copies of the tools.

Files tracked by git are moved with "git mv" (history is kept). Nothing is committed or pushed.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
PORTAL_FILES = ["courses_config.json", "grades_database.xlsx", "class_status.csv", "portal_meta.json",
                "announcements.json", "portal_updates.json"]
LOCAL_ITEMS = ["billing_ledger.json", "revision_log.json", "rubric.txt", "review_queue", "backups", "archives",
               "term_archive"]
TOOLS = ["import_rosters.py", "process_week.py", "publish.py", "sync_absent_zeros.py", "sync_workbooks.py"]
OBSOLETE = ["push_homework.py", "push_midterm.py", "manuel_push.py", "cleanup_workspace.py"]


def p(*parts):
    return os.path.join(ROOT, *parts)


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def in_git() -> bool:
    try:
        return git("rev-parse", "--is-inside-work-tree").stdout.strip() == "true"
    except OSError:
        return False


def tracked(rel: str) -> bool:
    return bool(git("ls-files", "--", rel).stdout.strip())


def locked(rel: str) -> bool:
    full = p(rel)
    if os.path.isdir(full):
        return False
    d, n = os.path.split(full)
    if os.path.exists(os.path.join(d, "~$" + n)):
        return True
    try:
        with open(full, "r+b"):
            return False
    except PermissionError:
        return True
    except OSError:
        return False


def load_config() -> tuple[dict, str]:
    for rel in ("portal_data/courses_config.json", "courses_config.json"):
        if os.path.exists(p(rel)):
            with open(p(rel), encoding="utf-8") as fh:
                return json.load(fh), rel
    return {"courses": {}}, ""


def term_dir(term: str) -> str:
    t = re.sub(r"[^A-Za-z0-9_-]+", "", str(term or "").strip())
    t = re.sub(r"^(?:\d\d)?(\d\d)-(?:\d\d)?(\d\d)", r"\1-\2", t)
    return f"{t}_workbooks" if t else ""


def plan() -> dict:
    cfg, _ = load_config()
    moves, removes, config_paths = [], [], {}
    for n in PORTAL_FILES:
        if os.path.exists(p(n)):
            moves.append((n, f"portal_data/{n}"))
    for n in LOCAL_ITEMS:
        if os.path.exists(p(n)):
            moves.append((n, f"local/{n}"))
    for n in sorted(os.listdir(ROOT)):
        if n.lower().endswith(".xlsx") and "not excel raporu" in n.lower() and not n.startswith("~$"):
            moves.append((n, f"input/rosters/{n}"))
    # course workbooks -> <term>_workbooks/
    seen = set()
    for code, c in cfg.get("courses", {}).items():
        folder = term_dir(c.get("term", ""))
        entries = [("workbooks", k) for k in (c.get("workbooks") or {})]
        entries += [("component", i) for i, x in enumerate(c.get("components") or []) if x.get("workbook")]
        for kind, key in entries:
            rel = c["workbooks"][key] if kind == "workbooks" else c["components"][key]["workbook"]
            name = rel.replace("\\", "/").split("/")[-1]
            target = f"{folder}/{name}" if folder else name
            config_paths[(code, kind, key)] = target
            if target != rel and "/" not in rel.replace("\\", "/") and os.path.exists(p(rel)) and rel not in seen:
                moves.append((rel, target))
                seen.add(rel)
    # other course-coded workbooks left in the root (e.g. older names), matched by course code
    for n in sorted(os.listdir(ROOT)):
        m = re.match(r"([A-Za-z]{2,6}\d{3,5})_.*\.xlsx$", n)
        if m and n not in seen and not n.startswith("~$"):
            c = cfg.get("courses", {}).get(m.group(1).upper())
            if c and term_dir(c.get("term", "")):
                moves.append((n, f"{term_dir(c.get('term', ''))}/{n}"))
                seen.add(n)
    for n in TOOLS:
        if os.path.exists(p(n)) and os.path.exists(p("tools", n)):
            removes.append(n)
    removes += [n for n in OBSOLETE if os.path.exists(p(n))]
    if os.path.isdir(p("legacy")) and os.path.exists(p("archives", "legacy_scripts_v1.zip")):
        removes.append("legacy")
    return {"moves": moves, "removes": removes, "config_paths": config_paths}


def rewrite_config(config_paths: dict) -> str | None:
    cfg, rel = load_config()
    if not rel:
        return None
    for (code, kind, key), target in config_paths.items():
        c = cfg["courses"].get(code)
        if not c:
            continue
        if kind == "workbooks":
            c["workbooks"][key] = target
        else:
            c["components"][key]["workbook"] = target
    with open(p(rel), "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
    return rel


def rewrite_queues() -> int:
    """Review queues store preview/PDF paths relative to the workspace: point them to local/."""
    d = p("local", "review_queue")
    if not os.path.isdir(d):
        return 0
    n = 0

    def fix(v):
        if isinstance(v, str):
            s = v.replace("\\", "/")
            if s.startswith(("review_queue/", "term_archive/")):
                return "local/" + s
            return v
        if isinstance(v, list):
            return [fix(x) for x in v]
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items()}
        return v

    for name in os.listdir(d):
        if not name.endswith(".json"):
            continue
        f = os.path.join(d, name)
        try:
            with open(f, encoding="utf-8") as fh:
                q = json.load(fh)
        except (OSError, ValueError):
            continue
        new = fix(q)
        if new != q:
            with open(f, "w", encoding="utf-8") as fh:
                json.dump(new, fh, indent=2, ensure_ascii=False)
            n += 1
    return n


def main() -> int:
    use_git = in_git()
    pl = plan()
    if not pl["moves"] and not pl["removes"]:
        print("The folder is already tidy. Nothing to do.")
        return 0
    print("The following changes will be made in", ROOT)
    print()
    for src, dst in pl["moves"]:
        print(f"  move    {src:45} -> {dst}")
    for r in pl["removes"]:
        print(f"  remove  {r}")
    print()
    busy = [src for src, _ in pl["moves"] if locked(src)]
    if busy:
        print("These files are open in Excel: " + ", ".join(busy))
        print("Save and close them (and close the desktop app), then run this again. Nothing was changed.")
        return 1
    if input("Close the desktop app and Excel first. Make these changes now? [y/N] ").strip().lower() != "y":
        print("Nothing was changed.")
        return 0
    for src, dst in pl["moves"]:
        if os.path.exists(p(dst)):
            print(f"  skipped {src}: {dst} already exists")
            continue
        os.makedirs(os.path.dirname(p(dst)), exist_ok=True)
        if use_git and tracked(src):
            r = git("mv", src, dst)
            if r.returncode == 0:
                continue
        shutil.move(p(src), p(dst))
    for r in pl["removes"]:
        if use_git and tracked(r):
            git("rm", "-r", "-q", r)
        if os.path.isdir(p(r)):
            shutil.rmtree(p(r), ignore_errors=True)
        elif os.path.exists(p(r)):
            os.remove(p(r))
    cfg_rel = rewrite_config(pl["config_paths"])
    nq = rewrite_queues()
    for d in ("__pycache__",):
        shutil.rmtree(p(d), ignore_errors=True)
    print()
    print(f"Done. Workbook paths updated in {cfg_rel or 'courses_config.json'}; {nq} review queue file(s) updated.")
    if use_git:
        print()
        print("Nothing was committed or pushed. To publish the new layout, run:")
        print('  git add -A')
        print('  git status')
        print('  git commit -m "Tidy the workspace: portal_data, term workbook folders, local, tools"')
        print('  git pull --rebase origin main')
        print('  git push origin main')
    try:
        os.remove(os.path.abspath(__file__))
        print("tidy_workspace.py removed itself.")
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
