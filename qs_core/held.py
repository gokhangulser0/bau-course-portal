"""Held papers: a paper was graded but the student's signature is missing on the attendance sheet.

The student keeps seeing the usual result (absent, 0 points, "signature missing"); the real score and feedback of
the paper are kept here, on this computer only (local/held_papers.json, never published), so the student cannot
see them. When the instructor later marks the student present for that week (Grade Revision -> Attendance),
the held score and feedback replace the 0 in the course workbook and the portal database.

Entry key: course|student|week|item, e.g. "MCH2008|2363982|8|Quiz #7".
"""
from __future__ import annotations

import os

from .common import HELD_FILE, clean_id, now_iso, read_json, write_json


def _key(code: str, sid: str, week: int, item: str) -> str:
    return f"{code}|{clean_id(sid)}|{int(week)}|{item}"


def load() -> dict:
    return read_json(HELD_FILE, {}) or {}


def _save(data: dict) -> None:
    from .common import path
    os.makedirs(os.path.dirname(path(HELD_FILE)), exist_ok=True)
    write_json(HELD_FILE, data)


def add(code: str, week: int, item: str, item_file: str, target: str, papers: dict, source: str = "") -> int:
    """papers {sid: {"score", "feedback", "section"}} -> stored (a newer grading of the same paper replaces it)."""
    if not papers:
        return 0
    data = load()
    for sid, p in papers.items():
        data[_key(code, sid, week, item)] = {
            "course": code, "student_id": clean_id(sid), "week": int(week), "item": item, "workbook": item_file,
            "target": target, "score": p.get("score"), "feedback": p.get("feedback") or "",
            "section": p.get("section", ""), "source": source, "held_at": now_iso()}
    _save(data)
    return len(papers)


def for_student(code: str, sid: str, week: int | None = None) -> list[dict]:
    sid = clean_id(sid)
    return [e for e in load().values() if e["course"] == code and e["student_id"] == sid
            and (week is None or int(e["week"]) == int(week))]


def for_course(code: str) -> list[dict]:
    return sorted((e for e in load().values() if e["course"] == code),
                  key=lambda e: (int(e["week"]), e["item"], e["student_id"]))


def drop(entries: list[dict]) -> None:
    data = load()
    for e in entries:
        data.pop(_key(e["course"], e["student_id"], e["week"], e["item"]), None)
    _save(data)


def backfill_from_queues(course: dict) -> int:
    """Earlier runs (before held papers existed): papers of applied review queues whose student was not on the
    present list. Only added when that student's record still shows the 0 written for the missing signature."""
    import glob
    import json
    from . import dbio
    from .common import REVIEW_DIR, path
    code = course["code"]
    db = dbio.read_records()
    db = db[db["course_code"].astype(str).str.strip() == code] if not db.empty else db
    have = load()
    found = {}
    for f in glob.glob(path(REVIEW_DIR, "*.json")):
        try:
            with open(f, encoding="utf-8") as fh:
                q = json.load(fh)
        except (OSError, ValueError):
            continue
        if q.get("course") != code or q.get("status") != "applied" or not q.get("attendance", {}).get("processed"):
            continue
        present = {clean_id(s) for s in q["attendance"].get("present") or []}
        target = q.get("target", "quiz")
        week, quiz = int(q["week"]), q.get("quiz") or 1
        item = f"Quiz #{quiz}" if target == "quiz" else None
        if item is None:
            from . import grader
            comp = grader.target_component(course, target)
            if not comp or comp["type"] not in ("items", "single"):
                continue
            item = grader.target_column(comp, quiz)
            item_file = comp["workbook"]
        else:
            item_file = course["workbooks"]["grades"]
        for p in q.get("papers") or []:
            sid = clean_id(p.get("student_id"))
            if not sid or p.get("excluded") or sid in present or p.get("score") is None:
                continue
            if _key(code, sid, week, item) in have:
                continue
            if target == "quiz" and not db.empty:
                rows = db[(db["student_id"].map(clean_id) == sid) & (db["week"].astype(str) == f"Week {week}")]
                fb = " ".join(rows["feedback"].astype(str))
                if "signature is missing" not in fb:
                    continue                  # already changed by hand: leave it
            found[sid, week, item, item_file, target] = {"score": p.get("score"), "feedback": p.get("feedback", ""),
                                                         "section": str(q.get("section", ""))}
    n = 0
    for (sid, week, item, item_file, target), p in found.items():
        n += add(code, week, item, item_file, target, {sid: p}, source="earlier run")
    return n
