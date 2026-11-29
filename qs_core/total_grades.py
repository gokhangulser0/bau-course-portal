"""End-of-term grade sheet for the course instructor: <CODE>_totalgrades.xlsx.

One workbook per course, saved in the term's workbook folder. Layout:
  * one sheet per section (ascending), then "All Sections";
  * columns: Student ID, Full Name, (Section in All Sections), then per criterion in the configured order
      Quiz 1 .. Quiz n, Q_avg        (every quiz score is listed; Q_avg follows the counting rule, e.g. best 7 of 9)
      HW 1 .. HW n, HW_avg           (Exp 1 .. n, Exp_avg / Project 1 .. n, Project_avg likewise)
      Midterm, Final                 (single scores)
      Attendance (%)                 (only when attendance is a weighted criterion)
    and Weighted Grade = sum of weight x criterion score / 100 (a missing score counts as 0);
  * scores are values in All Sections; the averages and the weighted grade are Excel formulas there, so a score
    corrected in All Sections updates them. Section sheets only show All Sections (link formulas by Student ID).

Sources: quiz scores from grades_database.xlsx (cancelled weeks removed), every other criterion from its own
course workbook, attendance from the database. Formatting comes from the component workbook template.
"""
from __future__ import annotations

import os
from copy import copy

import openpyxl
import pandas as pd
from openpyxl.utils import get_column_letter

import portal_logic as pl
from . import backup as bk
from . import config as cfgmod
from . import excel_io as xio
from . import exemptions as exmod
from . import standing as stmod
from .common import DB_FILE, STATUS_FILE, clean_id, clean_section, ensure_writable, path, to_number

WEIGHTED = "Weighted Grade"
ATTENDANCE = "Attendance"          # weeks attended / weeks held, e.g. "7/9"
STATUS = "Status"                  # "NA" = over the absence limit, "EXEMPT" = lab exemption, "-" otherwise
TAIL = [WEIGHTED, ATTENDANCE, STATUS]
_PREFIX = {"quiz": "Quiz", "homework": "HW", "experiment": "Exp", "project": "Project"}
_AVG = {"quiz": "Q_avg", "homework": "HW_avg", "experiment": "Exp_avg", "project": "Project_avg"}


def file_name(course: dict) -> str:
    return cfgmod.in_workbook_dir(course.get("term", ""), f"{course['code']}_totalgrades.xlsx")


def _key(comp: dict) -> str:
    return (cfgmod.criterion_of(comp) or comp.get("label") or comp["key"]).strip().lower()


def columns(course: dict) -> list[dict]:
    """[{"header", "kind": score|avg|single|attendance, "comp", "source"}] in the order of the sheet."""
    out = []
    for comp in course["components"]:
        t, k = comp["type"], _key(comp)
        if t in ("quiz", "items"):
            prefix = _PREFIX.get(k, comp.get("label") or comp["key"])
            sources = ([f"Quiz {i}" for i in range(1, comp["count"] + 1)] if t == "quiz"
                       else cfgmod.item_columns(comp))
            for i, src in enumerate(sources, start=1):
                out.append({"header": f"{prefix} {i}", "kind": "score", "comp": comp, "source": src})
            out.append({"header": _AVG.get(k, f"{prefix}_avg"), "kind": "avg", "comp": comp, "source": None})
        elif t == "single":
            out.append({"header": comp.get("label") or comp["column"], "kind": "single", "comp": comp,
                        "source": comp["column"]})
        elif t == "attendance" and comp["weight"] > 0:
            out.append({"header": "Attendance (%)", "kind": "attendance", "comp": comp, "source": None})
    return out


# ----------------------------------------------------------------------------- data
def _students(course: dict, rows: pd.DataFrame) -> list[dict]:
    from . import roster as rmod
    found = dict(rmod.existing_students(course))
    if not rows.empty:
        for sid, g in rows.groupby("student_id"):
            if sid and sid not in found:
                name = next((str(n).strip() for n in g["full_name"] if str(n).strip() and str(n) != "nan"), "")
                found[sid] = {xio.ID_HEADER: sid, xio.NAME_HEADER: name,
                              xio.SECTION_HEADER: pl.student_section(g)}
    return list(found.values())


def gather(course: dict) -> tuple[list[dict], list[dict]]:
    """(columns, students) where each student is {"Student ID", "Full Name", "Section", "values": {header: v}}."""
    code = course["code"]
    df = pl.load_database(path(DB_FILE))
    if not df.empty:
        df, _ = pl.apply_status(df, pl.load_status(path(STATUS_FILE)))
        df = df[df["course_code"] == code]
    rows = df if not df.empty else pd.DataFrame(columns=["student_id", "full_name", "section"])
    cols = columns(course)
    tables = {comp["workbook"]: xio.read_table(comp["workbook"]) for comp in cfgmod.workbook_components(course)}
    exempt = exmod.grades(course)
    students = []
    for s in _students(course, rows):
        sid = clean_id(s.get(xio.ID_HEADER))
        mine = rows[rows["student_id"] == sid] if not rows.empty else rows
        quiz = pl.student_quiz_scores(mine) if not mine.empty else {}
        att = pl.student_attendance(mine) if not mine.empty else (0, 0)
        vals = {}
        ex = exempt.get(sid)
        for c in cols:
            comp = c["comp"]
            if ex is not None and exmod.is_lab(comp):
                # exempt from the lab: every lab item shows EXEMPT, a single lab score (Lab Final) the old grade
                vals[c["header"]] = exmod.EXEMPT if c["kind"] == "score" else (ex if c["kind"] == "single" else None)
                continue
            if c["kind"] == "score" and comp["type"] == "quiz":
                vals[c["header"]] = quiz.get(int(c["source"].split()[-1]))
            elif c["kind"] in ("score", "single"):
                row = stmod.student_row(tables.get(comp["workbook"]), sid) or {}
                vals[c["header"]] = to_number(row.get(c["source"]))
            elif c["kind"] == "attendance":
                vals[c["header"]] = round(100.0 * att[0] / att[1], 2) if att[1] else None
        students.append({xio.ID_HEADER: sid, xio.NAME_HEADER: s.get(xio.NAME_HEADER) or "",
                         xio.SECTION_HEADER: clean_section(s.get(xio.SECTION_HEADER)), "values": vals,
                         "attendance": att, "exempt": ex,
                         "status": exmod.EXEMPT if ex is not None else status(course, att)})
    return cols, students


def status(course: dict, att: tuple[int, int]) -> str:
    """NA when the student missed more weeks than the course allows; "-" otherwise (also when attendance is not
    mandatory). Cancelled weeks are not held weeks, so they never count as absences."""
    allowed = cfgmod.allowed_absences(course)
    if allowed is None:
        return "-"
    return "NA" if att[1] - att[0] > allowed else "-"


def attendance_text(att: tuple[int, int], exempt: float | None = None) -> str:
    return "-" if exempt is not None else f"{att[0]}/{att[1]}"


def python_grade(course: dict, cols: list[dict], values: dict, exempt: float | None = None) -> tuple[dict, float]:
    """The same numbers the Excel formulas produce: ({avg header: value}, weighted grade)."""
    avgs, total = {}, 0.0
    for comp in course["components"]:
        mine = [c for c in cols if c["comp"] is comp]
        if not mine:
            continue
        if exempt is not None and exmod.is_lab(comp):
            if comp["type"] in ("quiz", "items"):
                avgs[mine[-1]["header"]] = exempt
            total += comp["weight"] * exempt / 100.0
            continue
        if comp["type"] in ("quiz", "items"):
            scores = [values.get(c["header"]) for c in mine if c["kind"] == "score"]
            got = [float(v) for v in scores if v is not None]
            if not got:
                avg = None
            elif comp.get("rule") == "best_n":
                avg = sum(sorted(got, reverse=True)[:comp["best_n"]]) / comp["best_n"]
            elif comp.get("rule") == "evaluated":
                avg = sum(got) / len(got)
            else:
                avg = sum(got) / comp["count"]
            avgs[mine[-1]["header"]] = avg
        else:
            avg = values.get(mine[0]["header"])
        total += comp["weight"] * (avg or 0.0) / 100.0
    return avgs, round(total, 2)


# ----------------------------------------------------------------------------- formulas
def _avg_formula(comp: dict, first: str, last: str, r: int) -> str:
    rng = f"{first}{r}:{last}{r}"
    rule = comp.get("rule", "all")
    if rule == "best_n":
        k = int(comp["best_n"])
        top = "+".join(f"IFERROR(LARGE({rng},{i}),0)" for i in range(1, k + 1))
        return f'=IF(COUNT({rng})=0,"",({top})/{k})'
    if rule == "evaluated":
        return f'=IF(COUNT({rng})=0,"",AVERAGE({rng}))'
    return f'=IF(COUNT({rng})=0,"",SUM({rng})/{int(comp["count"])})'


def _weighted_formula(course: dict, cols: list[dict], col_of: dict, r: int) -> str:
    parts = []
    for comp in course["components"]:
        mine = [c for c in cols if c["comp"] is comp]
        if not mine or comp["weight"] <= 0:
            continue
        ref = next((c for c in mine if c["kind"] in ("avg", "single", "attendance")), None)
        if ref:
            parts.append(f"{comp['weight']:g}*N({col_of[ref['header']]}{r})")
    return f"=ROUND(({'+'.join(parts) or '0'})/100,2)"


# ----------------------------------------------------------------------------- workbook
def _bold(cell) -> None:
    f = copy(cell.font)
    f.bold = True
    cell.font = f


def _status_fill(ws, col: int, last_row: int) -> None:
    """Red cell when Status is NA, green when EXEMPT. Rules rather than fixed fills, so the colour follows the
    value (the section sheets show All Sections through link formulas)."""
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Font, PatternFill
    letter = get_column_letter(col)
    ws.conditional_formatting.add(
        f"{letter}2:{letter}{last_row}",
        FormulaRule(formula=[f'{letter}2="NA"'], stopIfTrue=True,
                    fill=PatternFill(start_color="FFF4B6B6", end_color="FFF4B6B6", fill_type="solid"),
                    font=Font(color="FF9C0006", bold=True)))
    ws.conditional_formatting.add(
        f"{letter}2:{letter}{last_row}",
        FormulaRule(formula=[f'{letter}2="{exmod.EXEMPT}"'], stopIfTrue=True,
                    fill=PatternFill(start_color="FFC6EFCE", end_color="FFC6EFCE", fill_type="solid"),
                    font=Font(color="FF006100", bold=True)))


def _print_setup(ws) -> None:
    """Landscape, every column on one page width, header row repeated on each printed page."""
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "1:1"


def build(course: dict) -> dict:
    """Write <term>_workbooks/<CODE>_totalgrades.xlsx. Returns {"file", "students", "sections", "preview"}."""
    cols, students = gather(course)
    if not students:
        raise ValueError(f"{course['code']} has no students yet. Import the class list first.")
    dest = file_name(course)
    dest_abs = path(dest)
    os.makedirs(os.path.dirname(dest_abs) or ".", exist_ok=True)
    ensure_writable(dest_abs)
    if os.path.exists(dest_abs):
        bk.backup_file(dest_abs, term=course.get("term"), course=course["code"])

    sec_prof, all_prof, tpl = xio._profiles("component")
    all_prof = all_prof or sec_prof
    wb = openpyxl.load_workbook(tpl)                   # keeps the theme and default fonts of the templates
    old = list(wb.worksheets)
    for i, ws in enumerate(old):
        ws.title = f"__template_{i}"

    sections = sorted({s[xio.SECTION_HEADER] for s in students if s[xio.SECTION_HEADER]}
                      | set(course["sections"]), key=xio.section_sort_key)
    order = {s: i for i, s in enumerate(sections)}
    students.sort(key=lambda s: (order.get(s[xio.SECTION_HEADER], 99), s[xio.ID_HEADER]))
    for sec in sections:
        wb.create_sheet(sec)
    aw = wb.create_sheet(xio.ALL_SECTIONS)

    def header_row(ws, prof, fixed):
        heads = fixed + [c["header"] for c in cols] + TAIL
        for ci, h in enumerate(heads, start=1):
            cell = ws.cell(1, ci, h)
            kind = xio.classify(h) if h in fixed else "score"
            prof.header_style[kind].apply(cell)
            width = prof.width_for(h) if h in fixed else max(10.5, len(h) + 3.0)   # fits "EXEMPT"
            xio.set_column_width(ws, ci, width)
        if prof.header_height:
            ws.row_dimensions[1].height = prof.header_height
        return heads

    def style_row(ws, prof, heads, r):
        for ci, h in enumerate(heads, start=1):
            kind = xio.classify(h) if ci <= 3 and xio.classify(h) in xio.FIXED_KINDS else "score"
            cell = ws.cell(r, ci)
            prof.data_style[kind].apply(cell)
            if h in (ATTENDANCE, STATUS):
                cell.number_format = "@"
            elif kind == "score":
                cell.number_format = "0.00" if h == WEIGHTED or h.endswith("_avg") else "0.##"
                if h == WEIGHTED or h.endswith("_avg"):
                    _bold(cell)
        if prof.data_height:
            ws.row_dimensions[r].height = prof.data_height

    # All Sections: values + formulas
    a_fixed = [xio.ID_HEADER, xio.NAME_HEADER, xio.SECTION_HEADER]
    a_heads = header_row(aw, all_prof, a_fixed)
    col_of = {h: get_column_letter(i) for i, h in enumerate(a_heads, start=1)}
    preview = []
    for r, s in enumerate(students, start=2):
        style_row(aw, all_prof, a_heads, r)
        aw.cell(r, 1, s[xio.ID_HEADER])
        aw.cell(r, 2, s[xio.NAME_HEADER])
        aw.cell(r, 3, s[xio.SECTION_HEADER])
        for c in cols:
            ci = a_heads.index(c["header"]) + 1
            if c["kind"] == "avg" and s["exempt"] is not None and exmod.is_lab(c["comp"]):
                aw.cell(r, ci, s["exempt"])                 # previous lab grade of an exempt student
            elif c["kind"] == "avg":
                scores = [x for x in cols if x["comp"] is c["comp"] and x["kind"] == "score"]
                aw.cell(r, ci, _avg_formula(c["comp"], col_of[scores[0]["header"]], col_of[scores[-1]["header"]], r))
            else:
                aw.cell(r, ci, s["values"].get(c["header"]))
        aw.cell(r, a_heads.index(WEIGHTED) + 1, _weighted_formula(course, cols, col_of, r))
        aw.cell(r, a_heads.index(ATTENDANCE) + 1, attendance_text(s["attendance"], s["exempt"]))
        aw.cell(r, a_heads.index(STATUS) + 1, s["status"])
        avgs, grade = python_grade(course, cols, s["values"], s["exempt"])
        preview.append({"Student ID": s[xio.ID_HEADER], "Full Name": s[xio.NAME_HEADER],
                        "Section": s[xio.SECTION_HEADER], **s["values"], **avgs, WEIGHTED: grade,
                        ATTENDANCE: attendance_text(s["attendance"], s["exempt"]), STATUS: s["status"]})
    aw.freeze_panes = "D2"
    _status_fill(aw, a_heads.index(STATUS) + 1, len(students) + 1)
    _print_setup(aw)
    aw.auto_filter.ref = f"A1:{get_column_letter(len(a_heads))}{len(students) + 1}"

    # Section sheets: ID and name, every other column follows All Sections
    for sec in sections:
        ws = wb[sec]
        s_heads = header_row(ws, sec_prof, [xio.ID_HEADER, xio.NAME_HEADER])
        mine = [s for s in students if s[xio.SECTION_HEADER] == sec]
        for r, s in enumerate(mine, start=2):
            style_row(ws, sec_prof, s_heads, r)
            ws.cell(r, 1, s[xio.ID_HEADER])
            ws.cell(r, 2, s[xio.NAME_HEADER])
            for ci, h in enumerate(s_heads[2:], start=3):
                ws.cell(r, ci, xio._link_formula(col_of[h], "A", "A", r))
        ws.freeze_panes = "C2"
        _status_fill(ws, s_heads.index(STATUS) + 1, max(len(mine), 1) + 1)
        _print_setup(ws)
        if mine:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(s_heads))}{len(mine) + 1}"
    for ws in old:
        wb.remove(ws)
    try:
        wb.calculation.fullCalcOnLoad = True
    except AttributeError:
        pass
    wb.save(dest_abs)
    return {"file": dest, "students": len(students), "sections": sections, "preview": preview,
            "columns": [c["header"] for c in cols] + TAIL,
            "failed_attendance": sum(1 for s in students if s["status"] == "NA"),
            "exempt": sum(1 for s in students if s["status"] == exmod.EXEMPT),
            "attendance_rule": cfgmod.attendance_rule_text(course)}
