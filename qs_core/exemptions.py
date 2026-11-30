"""Lab exemptions: a student who already passed the lab part of a course (Experiment + Lab Final) and takes the
course again may keep the previous lab grade instead of doing the lab again.

* Enabled per course (Courses & Criteria: "Lab exemption"). The list lives in
  <term>_workbooks/<CODE>_exemptionlist.xlsx: the whole class, one sheet per section, then All Sections, where the
  "Exemption Grade" (0-100) is typed for exempt students only. Section sheets follow All Sections.
* An exempt student's lab criteria (every Experiment and the Lab Final) count with the exemption grade.
* Lab workbooks show EXEMPT in the exempt student's lab score cells; lab grading runs skip the student, absent
  zeros are never written for them, and their lab attendance is recorded as EX (not an absence), so the
  attendance limit never applies to them.
"""
from __future__ import annotations

import os

from . import config as cfgmod
from .common import clean_id, path, to_number

GRADE_COLUMN = "Exemption Grade"
EXEMPT = "EXEMPT"          # lab score cells of an exempt student
EX_MARK = "EX"             # attendance mark of an exempt student in a lab session (not an absence)
EXEMPT_FB = "Exempt from the lab: the previous lab grade counts."


def enabled(course: dict | None) -> bool:
    return bool(course) and bool(cfgmod.exemption_file(course))


def component(course: dict) -> dict:
    """Pseudo component that describes the exemption list workbook (one score column, no weight)."""
    return {"label": "Exemption", "key": "exemption", "type": "single", "column": GRADE_COLUMN, "weight": 0.0,
            "workbook": cfgmod.exemption_file(course)}


def is_lab(comp: dict | None) -> bool:
    return bool(comp) and cfgmod.criterion_of(comp) in cfgmod.LAB_CRITERIA


def from_table(table) -> dict:
    """{student_id: grade} from the exemption list table (rows with a number between 0 and 100)."""
    if table is None or getattr(table, "empty", True) or GRADE_COLUMN not in table.columns:
        return {}
    out = {}
    for sid, v in zip(table["Student ID"].map(clean_id), table[GRADE_COLUMN]):
        n = to_number(v)
        if sid and n is not None and 0 <= n <= 100:
            out[sid] = float(n)
    return out


def grades(course: dict | None) -> dict:
    """{student_id: exemption grade} of a course ({} when lab exemption is off or the list is empty)."""
    if not enabled(course):
        return {}
    from . import excel_io as xio
    f = cfgmod.exemption_file(course)
    if not os.path.exists(path(f)):
        return {}
    return from_table(xio.read_table(f))


def grades_from_tables(course: dict | None, tables: dict) -> dict:
    """Same as grades(), from already loaded tables {workbook: DataFrame} (the portal caches them)."""
    if not enabled(course):
        return {}
    return from_table(tables.get(cfgmod.exemption_file(course)))


def invalid_entries(course: dict) -> list[dict]:
    """Exemption Grade cells that are filled but not a number between 0 and 100 (shown as a warning)."""
    if not enabled(course):
        return []
    from . import excel_io as xio
    f = cfgmod.exemption_file(course)
    if not os.path.exists(path(f)):
        return []
    t = xio.read_table(f)
    if t.empty or GRADE_COLUMN not in t.columns:
        return []
    out = []
    for sid, name, v in zip(t["Student ID"].map(clean_id), t.get("Full Name", [""] * len(t)), t[GRADE_COLUMN]):
        if v is None or (isinstance(v, float) and v != v) or str(v).strip() == "":
            continue
        n = to_number(v)
        if n is None or not 0 <= n <= 100:
            out.append({"Student ID": sid, "Full Name": name, "Value": str(v)})
    return out


# ----------------------------------------------------------------------------- lab workbooks
def plan_marks(course: dict) -> list[dict]:
    """EXEMPT cells to write in the lab workbooks for exempt students: only empty or placeholder cells.
    A real score already in a lab cell is never replaced (it is listed with Change = "kept")."""
    from . import excel_io as xio
    ex = grades(course)
    out = []
    if not ex:
        return out
    for comp in cfgmod.lab_components(course):
        wb = comp.get("workbook")
        if not wb or not os.path.exists(path(wb)):
            continue
        t = xio.read_table(wb)
        if t.empty:
            continue
        t = t.assign(_sid=t["Student ID"].map(clean_id)).drop_duplicates("_sid").set_index("_sid")
        for sid, g in ex.items():
            if sid not in t.index:
                continue
            for col in cfgmod.item_columns(comp):
                v = t.at[sid, col] if col in t.columns else None
                txt = "" if v is None or (isinstance(v, float) and v != v) else str(v).strip()
                if txt.upper() == EXEMPT:
                    continue
                kept = to_number(v) is not None and to_number(v) != 0
                out.append({"Student ID": sid, "Full Name": str(t.at[sid, "Full Name"] or "")
                            if "Full Name" in t.columns else "", "Workbook": wb, "Column": col,
                            "Now": txt or "empty", "Change": "kept (has a score)" if kept else "EXEMPT"})
    return out


def plan_attendance(course: dict) -> dict:
    """Lab attendance of exempt students recorded as absent ('-') before the list was filled in:
    {"workbook": {(sid, week_column)}, "db": [row index]} to turn into EX. Present marks stay."""
    from . import excel_io as xio
    from . import dbio
    ex = grades(course)
    out = {"workbook": set(), "db": []}
    if not ex:
        return out
    at = course["workbooks"]["attendance"]
    if os.path.exists(path(at)):
        t = xio.read_table(at)
        if not t.empty:
            for sid, row in zip(t["Student ID"].map(clean_id), t.to_dict("records")):
                if sid in ex:
                    for w in range(1, int(course.get("weeks") or 14) + 1):
                        if str(row.get(f"Week #{w}") or "").strip() == "-":
                            out["workbook"].add((sid, f"Week #{w}"))
    db = dbio.read_records()
    if not db.empty:
        m = ((db["course_code"].astype(str).str.strip() == course["code"])
             & db["student_id"].map(clean_id).isin(ex)
             & db["attendance"].astype(str).str.strip().eq("-"))
        out["db"] = [int(i) for i in db.index[m]]
    return out


def apply_marks(course: dict) -> dict:
    """Write EXEMPT (and the exemption note in feedback columns) for the planned cells, and turn the exempt
    students' lab absences into EX in the attendance workbook and the database. Backed up first."""
    from . import excel_io as xio
    from . import dbio
    from .common import DB_FILE, now_iso
    att = plan_attendance(course)
    rows = [r for r in plan_marks(course) if r["Change"] == EXEMPT]
    by_file: dict = {}
    for r in rows:
        by_file.setdefault(r["Workbook"], {}).setdefault(r["Column"], {})[r["Student ID"]] = EXEMPT
    comps = {c["workbook"]: c for c in cfgmod.lab_components(course)}
    from .common import ensure_writable
    at_file = course["workbooks"]["attendance"]
    ensure_writable(*by_file, *([at_file] if att["workbook"] else []), *([path(DB_FILE)] if att["db"] else []))
    written = 0
    for wb, cols in by_file.items():
        cols = dict(cols)
        comp = comps.get(wb)
        if comp and cfgmod.has_feedback(comp):
            for col, data in list(cols.items()):
                cols[cfgmod.feedback_column(col)] = {sid: EXEMPT_FB for sid in data}
        xio.write_many(wb, cols, term=course.get("term"), course=course["code"])
        written += sum(len(v) for v in cols.values())
    files = sorted(by_file)
    if att["workbook"]:
        cols: dict = {}
        for sid, col in att["workbook"]:
            cols.setdefault(col, {})[sid] = EX_MARK
        xio.write_many(at_file, cols, term=course.get("term"), course=course["code"])
        files.append(at_file)
    if att["db"]:
        db = dbio.read_records()
        db["attendance"] = db["attendance"].astype(object)
        db["updated_at"] = db["updated_at"].astype(object)
        db.loc[att["db"], "attendance"] = EX_MARK
        db.loc[att["db"], "updated_at"] = now_iso()
        dbio.write(records=db, term=course.get("term"))
        files.append(DB_FILE)
    return {"cells": written, "attendance_cells": len(att["workbook"]), "db_rows": len(att["db"]), "files": files}
