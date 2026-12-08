"""Course Setup (terms, courses, assessment components) and Roster Sync tabs."""
from __future__ import annotations

import os
import re

import pandas as pd
import streamlit as st

from qs_core import config as cfgmod
from qs_core import dbio
from qs_core import letters as lgmod
from qs_core import excel_io as xio
from qs_core import gitops
from qs_core import roster as rmod
from qs_core import semester_import as semi
from qs_core import termclean
from qs_core.common import CONFIG_FILE, DB_FILE, path

from . import common as ui
from .grading_tabs import show_pre_push

NEW = "New course"
def _new_course_template(term: str) -> dict:
    return {"code": "", "title": "", "term": term, "sections": ["901", "902"], "weeks": 14, "show_standing": True,
            "workbooks": {}, "components": [
                {"label": "Quiz", "type": "quiz", "weight": 20, "count": 9, "rule": "best_n", "best_n": 7},
                {"label": "Homework", "type": "items", "weight": 20, "count": 5, "rule": "all",
                 "column_prefix": "HW #"},
                {"label": "Midterm", "type": "single", "weight": 20, "column": "Midterm"},
                {"label": "Final", "type": "single", "weight": 40, "column": "Final"},
            ]}


def term_block(cfg):
    terms = cfg["terms"] or [cfg.get("active_term") or ""]
    c1, c2, c3 = st.columns([2, 2, 1])
    active = c1.selectbox("Active term", terms,
                          index=terms.index(cfg["active_term"]) if cfg["active_term"] in terms else 0,
                          help="Used for backups, archives and as the default term of new courses.")
    new_term = c2.text_input("Add a term", placeholder="e.g. 2027-2028spring")
    norm = termclean.normalise_term(new_term) if new_term.strip() else ""
    if norm:
        if termclean.valid_term(norm):
            c2.caption(f"Will be saved as {norm}.")
        else:
            c2.caption("Use YYYY-YYYY followed by fall, spring or summer.")
    make_active = c3.checkbox("Make active", value=False, help="Switch the active term to the new term.")
    if c3.button("Save"):
        if norm:
            if not termclean.valid_term(norm):
                st.error("Use the format YYYY-YYYYfall / spring / summer with consecutive years, e.g. 2026-2027fall.")
                return
            if norm not in cfg["terms"]:
                cfg["terms"].append(norm)
            if make_active:
                active = norm
        cfg["active_term"] = active
        cfgmod.save(cfg)
        ui.refresh()
        ui.flash("success", f"Terms saved. Active term: {active}.")
        st.rerun()

    with st.expander("Remove a term entered by mistake"):
        st.caption("Removes the term from the configuration and deletes backups, archives and review queues named "
                   "after it. Spellings such as '2026-2027 spring' and '2026-2027_spring' are treated as the same term.")
        r1, r2 = st.columns([2, 1])
        options = [t for t in cfg["terms"]] + ["(type another spelling)"]
        pick = r1.selectbox("Term to remove", options, key="tc_pick")
        if pick == options[-1]:
            pick = r1.text_input("Term spelling", key="tc_text")
        if pick:
            found = termclean.find(pick)
            r2.metric("Files found", len(found["files"]))
            st.caption(f"In term list: {', '.join(found['terms']) or 'no'} · active: {'yes' if found['active'] else 'no'}"
                       f" · courses using it: {', '.join(found['courses']) or 'none'}")
            if found["files"]:
                st.dataframe(pd.DataFrame({"File": found["files"]}), **ui.wide("dataframe"), hide_index=True,
                             height=min(240, 38 + 35 * len(found["files"])))
            others = [t for t in cfg["terms"] if termclean.normalise_term(t) != termclean.normalise_term(pick)]
            fb = st.selectbox("New active term (if needed)", others or [""], key="tc_fb")
            rm_courses = st.checkbox("Also remove the courses that use this term (their workbooks are deleted, after a "
                                     "backup, and the portal stops listing them)", value=False, key="tc_rmc")
            ok = st.checkbox(f"I want to remove '{pick}' and delete the files listed above", key="tc_ok")
            if st.button("Remove term", disabled=not ok, key="tc_go"):
                try:
                    log = termclean.remove(pick, delete_files=True, remove_courses=rm_courses, fallback_term=fb)
                except Exception as e:  # noqa: BLE001
                    log = [str(e)]
                ui.mark_pending(CONFIG_FILE, DB_FILE)
                ui.refresh()
                ui.flash("success", " ".join(log))
                st.rerun()


def _att_short(c) -> str:
    n = cfgmod.allowed_absences(c)
    return "not mandatory" if n is None else f"max {n} absence{'s' if n != 1 else ''}"


def course_setup_tab(cfg):
    ui.page_header("Courses & Criteria", "Sections, evaluation criteria and weights for each course. These "
                   "settings drive the student profile, standing, What-If, analytics and the generated workbooks.")
    codes = cfgmod.all_courses(cfg)
    top1, top2 = st.columns([3, 2])
    pick = top1.selectbox("Course", [NEW] + codes, index=1 if codes else 0,
                          format_func=lambda x: x if x == NEW else f"{x} · {cfg['courses'][x].get('title', '')} "
                                                                  f"({cfg['courses'][x].get('term', '')})")
    if pick != NEW:
        cc = cfg["courses"][pick]
        top2.markdown(f'<div class="statusline"><span><b>Weights</b> '
                      f'{sum(x["weight"] for x in cc["components"]):g}%</span><span><b>Standing</b> '
                      f'{"shown" if cc.get("show_standing") else "hidden"}</span><span><b>Sections</b> '
                      f'{len(cc["sections"])}</span><span><b>Attendance</b> '
                      f'{_att_short(cc)}</span>'
                      + ('<span><b>Lab exemption</b> on</span>' if cc.get("lab_exemption") else '')
                      + (f'<span><b>Letter estimate</b> on ({"T-score" if cc["letter_grade"]["method"] == "tscore" else "fixed"})'
                         f'</span>' if cc.get("letter_grade", {}).get("enabled") else '<span><b>Letter estimate</b> off</span>')
                      + '</div>', unsafe_allow_html=True)
    c = _new_course_template(cfg.get("active_term", "")) if pick == NEW else cfg["courses"][pick]
    if pick == NEW:
        cfgmod.normalise_course(c, "NEW0000")
    names = ["Course and criteria", "Workbooks", "Terms"] + (["Lab exemptions"] if c.get("lab_exemption") else [])
    tabs = st.tabs(names)
    t_course, t_books, t_terms = tabs[:3]
    if len(tabs) > 3:
        with tabs[3]:
            lab_exemption_panel(cfg, pick, c)
    with t_terms:
        term_block(cfg)
    with t_books:
        if pick == NEW:
            st.caption("Save the new course first.")
        else:
            _workbooks_panel(cfg, pick, c)
    with t_course:
        _course_form(cfg, pick, c)


def _course_form(cfg, pick, c):
    if st.session_state.get("cfg_publish"):
        with st.container(border=True):
            show_pre_push([CONFIG_FILE], st.session_state["cfg_publish"], key="cfg")
            if st.button("Close preview", key="cfg_close"):
                st.session_state.pop("cfg_publish", None)
                st.rerun()
    with st.form(f"course_form_{pick}"):
        a1, a2, a3 = st.columns([1, 2, 1])
        code = a1.text_input("Course code:", value="" if pick == NEW else pick, disabled=pick != NEW,
                             placeholder="e.g. MCH2008").strip().upper()
        title = a2.text_input("Course title:", value=c.get("title", ""))
        terms = cfg["terms"] or [cfg.get("active_term", "")]
        term = a3.selectbox("Term:", terms, index=terms.index(c["term"]) if c.get("term") in terms else 0)
        b1, b2, b3 = st.columns([2, 1, 1])
        sections = b1.text_input("Sections (comma separated):", value=", ".join(c["sections"]))
        weeks = b2.number_input("Teaching weeks:", min_value=1, max_value=20, value=int(c["weeks"]))
        show = b3.checkbox("Show standing to students", value=bool(c.get("show_standing", True)))
        pol = cfgmod.normalise_attendance_policy(c.get("attendance_policy"), int(c["weeks"]))
        modes = list(cfgmod.ATTENDANCE_MODES)
        p1, p2, p3 = st.columns([2, 1, 1])
        att_mode = p1.selectbox("Attendance rule:", modes, index=modes.index(pol["mode"]),
                                format_func=cfgmod.ATTENDANCE_MODES.get,
                                help="Students see how many absences they have left and get a warning near the "
                                     "limit. Not mandatory: no limit and no warning.")
        att_max = p2.number_input("Allowed absences:", min_value=0, max_value=19, value=int(pol["max_absences"]),
                                  help="Used with 'Maximum number of absences'.")
        att_pct = p3.number_input("Minimum attendance (%):", min_value=1.0, max_value=100.0,
                                  value=float(pol["min_percent"]) or 70.0, step=5.0,
                                  help="Used with 'Minimum attendance (%)', counted over the teaching weeks.")
        lab_ex = st.checkbox("Lab exemption: students who already passed the lab part keep their previous lab grade "
                             "(Experiment and Lab Final)", value=bool(c.get("lab_exemption")),
                             help="Creates <CODE>_exemptionlist.xlsx with the whole class. Type the previous lab grade "
                                  "(0-100) in the Exemption Grade column of All Sections for exempt students only.")
        lg = lgmod.normalise(c.get("letter_grade"))
        with st.expander("Letter grade estimate for students" + (" · ON" if lg["enabled"] else " · off"),
                         expanded=False):
            lg_on = st.checkbox("Show students an estimated letter grade in this course", value=lg["enabled"],
                                key=f"lg_on_{pick}",
                                help="Off by default. Shown only together with the standing ('Show standing to "
                                     "students').")
            l1, l2 = st.columns([2, 1])
            methods = list(lgmod.METHODS)
            lg_method = l1.selectbox("Estimate method:", methods, index=methods.index(lg["method"]),
                                     format_func=lgmod.METHODS.get, key=f"lg_m_{pick}")
            lg_min = l2.number_input("Minimum class size for the T-score:", min_value=2, max_value=500,
                                     value=int(lg["min_class"]), key=f"lg_n_{pick}",
                                     help="With fewer students the fixed ranges are used.")
            st.caption("Lowest value for each letter (F is everything below D). Fixed: the student's weighted average "
                       "over the graded part, 0-100. T-score: 50 + 10 x (average - class mean) / class standard "
                       "deviation. Set them to the ranges the course instructor uses in the BAU Grading Tool; the "
                       "defaults are only a starting point.")
            lg_table = st.data_editor(
                pd.DataFrame({"Letter": lgmod.LETTERS[:-1],
                              "GPA": [f"{lgmod.GPA[k]:.2f}" for k in lgmod.LETTERS[:-1]],
                              "Fixed: lowest average": [lg["fixed"][k] for k in lgmod.LETTERS[:-1]],
                              "T-score: lowest T": [lg["tscore"][k] for k in lgmod.LETTERS[:-1]]}),
                disabled=["Letter", "GPA"], hide_index=True, key=f"lg_t_{pick}", **ui.wide("data_editor"))
        st.markdown("**Evaluation criteria** — tick the criteria this course uses and set their weights "
                    "(percent of the final grade).")
        h = st.columns([1.3, 0.7, 1, 0.9, 1.9, 0.8])
        for col, txt in zip(h, ["Criterion", "Used", "Weight (%)", "Items", "Counting rule", "Best N"]):
            col.markdown(f"<div class='section-label' style='margin:0'>{txt}</div>", unsafe_allow_html=True)
        crit_in = {}
        rules = list(cfgmod.RULES)
        for name in cfgmod.CRITERIA_ORDER:
            ex = next((x for x in c["components"] if cfgmod.criterion_of(x) == name), None)
            r = st.columns([1.3, 0.7, 1, 0.9, 1.9, 0.8])
            r[0].markdown(f"**{name}**")
            used = r[1].checkbox(f"Use {name}", value=ex is not None, key=f"cr_use_{pick}_{name}",
                                 label_visibility="collapsed")
            weight = r[2].number_input(f"{name} weight", 0.0, 100.0, float(ex["weight"]) if ex else 0.0, 0.5,
                                       key=f"cr_w_{pick}_{name}", label_visibility="collapsed")
            default_n = (ex.get("count", 1) if ex else {"Quiz": 9, "Homework": 5, "Experiment": 6}.get(name, 1))
            count = r[3].number_input(f"{name} items", 1, 30, int(default_n), 1, key=f"cr_n_{pick}_{name}",
                                      label_visibility="collapsed",
                                      help="How many quizzes / assignments / projects / exams this criterion has.")
            cur_rule = (ex or {}).get("rule", "best_n" if name == "Quiz" else "all")
            rule = r[4].selectbox(f"{name} rule", rules, index=rules.index(cur_rule) if cur_rule in rules else 1,
                                  format_func=cfgmod.RULES.get, key=f"cr_r_{pick}_{name}",
                                  label_visibility="collapsed")
            best = r[5].number_input(f"{name} best N", 1, 30, int((ex or {}).get("best_n") or min(7, count)), 1,
                                     key=f"cr_b_{pick}_{name}", label_visibility="collapsed")
            crit_in[name] = (used, weight, count, rule, best, ex)
        st.caption("Items = 1 stores one score column (e.g. Midterm); more than one creates numbered columns "
                   "(HW #1 … HW #5). Experiment always has a score and a feedback column per experiment "
                   "(Exp #1, Exp #1 FB …). 'Best N' only applies to the 'Best N of M' rule. Each criterion has its "
                   "own course-coded workbook (<CODE>_<criterion>.xlsx, e.g. MCH2015_midterm.xlsx), created when you "
                   "save: one sheet per section, then All Sections, where scores are typed. Quizzes and "
                   "experiments can be graded with Claude.")
        custom = [x for x in c["components"] if cfgmod.criterion_of(x) is None]
        if custom:
            st.caption("Kept unchanged (not one of the standard criteria): "
                       + ", ".join(f"{x['label']} {x['weight']:g}%" for x in custom))
        publish = st.checkbox("Show the pre-push preview after saving", value=True)
        saved = st.form_submit_button("Save course", type="primary")

    if saved:
        if pick == NEW and (not code or code in cfg["courses"]):
            st.error("Enter a new, unique course code." if not code else f"{code} already exists.")
            return
        code = code if pick == NEW else pick
        new = {"code": code, "title": title.strip(), "term": term, "weeks": int(weeks), "show_standing": show,
               "attendance_policy": {"mode": att_mode, "max_absences": int(att_max), "min_percent": float(att_pct)},
               "lab_exemption": bool(lab_ex),
               "letter_grade": {"enabled": bool(lg_on), "method": lg_method, "min_class": int(lg_min),
                                "fixed": dict(zip(lg_table["Letter"], lg_table["Fixed: lowest average"])),
                                "tscore": dict(zip(lg_table["Letter"], lg_table["T-score: lowest T"]))},
               "sections": [s.strip() for s in sections.split(",") if s.strip()],
               "workbooks": {} if pick == NEW else dict(c["workbooks"]),
               "components": [cfgmod.build_criterion(n, code, w, cnt, rl, bn, existing=ex)
                              for n, (u, w, cnt, rl, bn, ex) in crit_in.items() if u]
                             + [dict(x) for x in c["components"] if cfgmod.criterion_of(x) is None]}
        if pick != NEW:
            for k, v in c.items():          # keep settings this form does not edit (e.g. the roster section column)
                new.setdefault(k, v)
        cfgmod.normalise_course(new, code)
        for comp in cfgmod.workbook_components(new):
            if not os.path.exists(path(comp["workbook"])):      # not created yet: use <CODE>_<criterion>.xlsx
                comp["workbook"] = cfgmod.default_workbook(code, comp, new.get("term", ""))
        problems = cfgmod.validate_course(new)
        hard = [p for p in problems if "weights add up" not in p]
        if hard:
            for p in hard:
                st.error(p)
            return
        for p in problems:
            st.warning(p)
        cfg["courses"][code] = new
        cfgmod.save(cfg)
        msg = f"Saved {code}: {cfgmod.weight_summary(new) or 'no weighted components'}."
        if lab_ex and not new["lab_exemption"]:
            msg += " Lab exemption is off: the course has no Experiment or Lab Final criterion."
        ui.mark_pending(CONFIG_FILE)
        wb_error = ""
        try:
            created = rmod.create_missing_workbooks(new)
        except Exception as e:  # noqa: BLE001
            created = []
            wb_error = f" The new workbooks could not be created: {e}"
        if created:
            msg += " Created " + ", ".join(created) + " (one sheet per section, then All Sections)."
            ui.mark_pending(*[f for f in created if f in cfgmod.published_course_files(new)])
        elif any(not os.path.exists(path(f)) for f in cfgmod.course_files(new)):
            msg += (" The criterion workbooks are created as soon as the class list is imported "
                    "(Rosters -> Semester Import).")
        ui.refresh()
        if publish:
            st.session_state["cfg_publish"] = f"Course setup: {code}"
        ui.flash("warning" if wb_error else "success", msg + wb_error)
        st.rerun()

    if pick == NEW:
        return
    for p in cfgmod.validate_course(c):
        st.warning(p)


def lab_exemption_panel(cfg, pick, c):
    """Exemption list of a course with a lab: who is exempt, and writing EXEMPT / EX into the course files."""
    from qs_core import exemptions as exmod
    f = cfgmod.exemption_file(c)
    st.caption(f"Type the previous lab grade (0-100) in the '{exmod.GRADE_COLUMN}' column of All Sections in {f} for "
               "exempt students only, save and close the file, then apply the list here. Exempt students keep that "
               "grade for every experiment and the lab final, are skipped by lab grading runs, never get an "
               "automatic 0, and their lab attendance is recorded as EX (shown as '-'), so the attendance limit "
               "does not apply to them.")
    if not os.path.exists(path(f)):
        st.info(f"{f} does not exist yet. It is created from the class list: Workbooks tab -> Create the missing "
                "workbooks, or import the roster.")
        return
    ex = exmod.grades(c)
    bad = exmod.invalid_entries(c)
    if bad:
        st.warning("These Exemption Grade cells are not a number between 0 and 100 and are ignored:")
        st.dataframe(pd.DataFrame(bad), hide_index=True, **ui.wide("dataframe"))
    if not ex:
        st.info("No exempt students yet: every Exemption Grade cell is empty.")
        return
    names = {s["Student ID"]: s for s in xio.read_students(f)}
    st.markdown(f"**{len(ex)} exempt student{'s' if len(ex) != 1 else ''}**")
    st.dataframe(pd.DataFrame([{"Student ID": sid, "Full Name": names.get(sid, {}).get("Full Name", ""),
                                "Section": names.get(sid, {}).get("Section", ""), exmod.GRADE_COLUMN: g}
                               for sid, g in sorted(ex.items())]), hide_index=True, **ui.wide("dataframe"))
    marks = exmod.plan_marks(c)
    att = exmod.plan_attendance(c)
    todo = [m for m in marks if m["Change"] == exmod.EXEMPT]
    kept = [m for m in marks if m["Change"] != exmod.EXEMPT]
    if kept:
        st.warning(f"{len(kept)} lab cell(s) of exempt students already hold a score; they are kept as they are. The "
                   "exemption grade still counts for the standing and the total grades.")
        st.dataframe(pd.DataFrame(kept).drop(columns=["Change"]), hide_index=True, **ui.wide("dataframe"))
    if not todo and not att["workbook"] and not att["db"]:
        st.success("The course files are up to date with the exemption list.")
        return
    st.markdown(f"To write: EXEMPT in **{len(todo)}** lab cell(s), and EX instead of '-' in **{len(att['workbook'])}** "
                f"attendance cell(s) and **{len(att['db'])}** database record(s).")
    if todo:
        with st.expander("Lab cells"):
            st.dataframe(pd.DataFrame(todo).drop(columns=["Change"]), hide_index=True, **ui.wide("dataframe"))
    if st.button("Apply the exemption list", type="primary", key=f"ex_apply_{pick}"):
        try:
            r = exmod.apply_marks(c)
            pub = [x for x in r["files"] if x in cfgmod.published_course_files(c) or x == DB_FILE]
            ui.mark_pending(*pub, f)
            ui.refresh()
            ui.flash("success", f"Wrote EXEMPT in {r['cells']} cell(s), EX in {r['attendance_cells']} attendance "
                                f"cell(s) and {r['db_rows']} database record(s). Publish to update the portal.")
        except Exception as e:  # noqa: BLE001
            ui.flash("error", str(e))
        st.rerun()


def _workbooks_panel(cfg, pick, c):
    rows = []
    for f in cfgmod.course_files(c):
        exists = os.path.exists(path(f))
        n = len(xio.read_students(f)) if exists else 0
        rows.append({"Workbook": f, "Exists": "Yes" if exists else "No", "Students": n,
                     "Published to portal": "Yes" if f in cfgmod.published_course_files(c) else "No (local only)"})
    st.dataframe(pd.DataFrame(rows), **ui.wide("dataframe"), hide_index=True)
    missing = [r["Workbook"] for r in rows if r["Exists"] == "No"]
    if missing:
        current = rmod.existing_students(c)
        if current:
            st.info(f"{len(missing)} workbook(s) do not exist yet: {', '.join(missing)}. They can be created now "
                    f"from the current class list ({len(current)} students) with the template formatting.")
            if st.button("Create the missing workbooks", key=f"mk_{pick}"):
                try:
                    made = rmod.create_missing_workbooks(c)
                    ui.mark_pending(*[f for f in made if f in cfgmod.published_course_files(c)])
                    ui.flash("success", ("Created " + ", ".join(made) + ".") if made else "Nothing to create.")
                except Exception as e:  # noqa: BLE001
                    ui.flash("error", str(e))
                ui.refresh()
                st.rerun()
        else:
            st.info("Missing workbooks are generated with exact template formatting when you import the class "
                    "roster: " + ", ".join(missing))

    with st.expander("Template workbooks"):
        st.write("New workbooks, sheets, columns and rows clone the formatting of these templates "
                 "(row heights, column widths, borders, fonts, number formats, fills and alignments).")
        for k, name in xio.TEMPLATES.items():
            p = path("templates", name)
            st.write(f"- `templates/{name}` — {'present' if os.path.exists(p) else 'missing'} "
                     f"(cloned from `{xio.TEMPLATE_SOURCES[k]}`)")
        if st.button("Rebuild templates from the base workbooks"):
            made = xio.ensure_templates(force=True)
            ui.flash("success", f"Rebuilt {len(made)} template(s).")
            st.rerun()

    with st.expander("Remove this course"):
        st.write("Removes the course from the configuration and its class list from the portal, so students no "
                 "longer see it. Grade records already in the database stay (archive the term first if it is over).")
        files = [f for f in cfgmod.course_files(c) if os.path.exists(path(f))]
        del_files = st.checkbox(f"Also delete its {len(files)} workbook(s) (a backup is kept)", value=False,
                                key=f"delf_{pick}", disabled=not files)
        ok = st.checkbox(f"I want to remove {pick}", key=f"del_{pick}")
        if st.button("Remove course", disabled=not ok):
            try:
                del cfg["courses"][pick]
                cfgmod.save(cfg)
                n = dbio.drop_roster_courses([pick], term=c.get("term"))
                gone = termclean.delete_course_files(files) if del_files else []
                ui.mark_pending(CONFIG_FILE, DB_FILE)
                ui.refresh()
                ui.flash("success", f"Removed {pick}" + (f", {n} roster row(s)" if n else "")
                         + (f" and {len(gone)} workbook(s)" if gone else "") + ". Publish to update the portal.")
            except Exception as e:  # noqa: BLE001
                ui.flash("error", str(e))
            st.rerun()


# ----------------------------------------------------------------------------- roster
def semester_import_section(cfg):
    st.caption("Reads every university grade-report export in this folder (`Öğretim Elemanı Not Excel Raporu.xlsx`, "
             "`... (1).xlsx`, `... (2).xlsx`, …) or uploaded here, groups the students by course code and creates "
             "or updates `<COURSE>_attendance.xlsx`, `<COURSE>_grades.xlsx` (one worksheet per section, named "
             "exactly after the section) and the roster in `grades_database.xlsx`. Template formatting is cloned "
             "and existing grades and attendance are kept.")
    log = st.session_state.get("semi_log")
    if log:
        st.success("Import finished. Every changed file was backed up first.")
        done = st.session_state.get("semi_changes") or {}
        if done:
            st.markdown("**Changes made**")
            for code_, rows_ in done.items():
                show_changes(code_, rows_)
        for line in log:
            st.write("• " + line)
        with st.container(border=True):
            show_pre_push(gitops.publishable_files(ui.config()), "Semester roster import", key="semi")
        if st.button("Dismiss", key="semi_dismiss"):
            st.session_state.pop("semi_log", None)
            st.session_state.pop("semi_changes", None)
            st.rerun()

    found = semi.find_report_files()
    names = [os.path.relpath(p, path()) for p in found]
    picked = st.multiselect("Report files found in the folder (root and input/rosters/):", names, default=names,
                            key="semi_files")
    ups = st.file_uploader("Or upload report file(s):", type=["xlsx"], accept_multiple_files=True, key="semi_up")
    sources = [(os.path.basename(n), open(path(n), "rb").read()) for n in picked]
    sources += [(u.name, u.getvalue()) for u in (ups or [])]
    if not sources:
        st.caption("Put the exported files into the quiz_system_claude folder (or input/rosters/) and reload, "
                   "or upload them above.")
        return
    o1, o2, o3, o4 = st.columns(4)
    group_col = o1.radio("Section sheets from:", rmod.SECTION_COLUMNS, horizontal=True, key="semi_group")
    terms = cfg["terms"] or [cfg.get("active_term", "")]
    term = o2.selectbox("Term:", terms, index=terms.index(cfg["active_term"]) if cfg["active_term"] in terms else 0,
                        key="semi_term")
    weeks = o3.number_input("Weeks (new courses):", 1, 20, 14, key="semi_weeks")
    quizzes = o4.number_input("Quizzes (new courses):", 1, 30, 9, key="semi_quiz")
    res = semi.read_reports(sources, group_col)
    for name, n, codes in res.files:
        st.caption(f"{name}: {n} student row(s), course(s) {', '.join(codes) or 'none'}.")
    for w in res.warnings:
        st.warning(w)
    if not res.courses:
        return
    prev = pd.DataFrame(semi.preview(cfg, res))
    prev.insert(0, "Import", True)
    edited = st.data_editor(prev, hide_index=True, **ui.wide("data_editor"), key=f"semi_prev_{group_col}",
                            disabled=[c for c in prev.columns if c != "Import"],
                            column_config={"Import": st.column_config.CheckboxColumn(help="Create or update this course")})
    chosen = [r["Course"] for _, r in edited.iterrows() if r["Import"]]
    risky = []
    for code in chosen:
        c = cfgmod.course(cfg, code)
        if not c or not rmod.existing_students(c):
            continue
        d = rmod.diff_roster(c, res.courses[code].students)
        moved = len(d.section_changes)
        if moved and moved >= max(5, 0.3 * len(res.courses[code].students)):
            risky.append(code)
            st.error(f"{code}: {moved} of {len(res.courses[code].students)} students would move to another section "
                     f"sheet (sheets now: {', '.join(c['sections'])}; from '{group_col}': "
                     f"{', '.join(res.courses[code].sections)}). Sections 900 and above are lab / problem-session "
                     f"sections, 1, 2, ... lecture sections: check 'Section sheets from'.")
    remove = st.checkbox("Remove students who are no longer on the report", value=False, key="semi_remove",
                         help="Off by default: dropped students keep their rows and records.")
    diffs = {}
    for code in chosen:
        c = cfgmod.course(cfg, code)
        if c and rmod.existing_students(c):
            diffs[code] = change_rows(rmod.diff_roster(c, res.courses[code].students), remove)
    if diffs:
        st.markdown("**What will change** (existing courses)")
        for code, rows in diffs.items():
            show_changes(code, rows, expanded=len(rows) <= 40)
    ok_move = True
    if risky:
        ok_move = st.checkbox(f"Yes, move the students of {', '.join(risky)} to the new section sheets",
                              value=False, key="semi_move_ok")
    if st.button(f"Generate / update workbooks for {len(chosen)} course(s)", type="primary",
                 disabled=not chosen or not ok_move):
        with st.spinner("Creating and updating workbooks..."):
            try:
                st.session_state["semi_log"] = semi.apply(cfg, res, chosen, term, group_col, int(weeks),
                                                          int(quizzes), remove_dropped=remove)
                st.session_state["semi_changes"] = diffs
                ui.mark_pending(*gitops.publishable_files(cfg))
            except Exception as e:  # noqa: BLE001
                st.session_state["semi_log"] = [f"Import failed: {e}"]
        ui.refresh()
        st.rerun()


def roster_tab(cfg):
    ui.page_header("Rosters", "Start-of-semester import from the university grade report, and roster updates "
                   "during the semester. Existing grades and attendance are always kept.")
    semester_import_section(cfg)
    st.divider()
    # Secondary path, collapsed by default: any other roster file (one file per section, generic headers)
    if st.toggle("Manual roster sync (other roster files)", value=bool(st.session_state.get("roster_log")),
                 key="ro_manual", help="For roster files that are not the university grade-report export."):
        _roster_sync(cfg)
    st.divider()
    student_pins_section(cfg)


def _secrets_file() -> str:
    return path(".streamlit", "secrets.toml")


def _create_pepper() -> str:
    """A new PIN key, appended to .streamlit/secrets.toml on this computer (and used by this process at once)."""
    import secrets as _secrets
    key = _secrets.token_hex(32)
    os.makedirs(os.path.dirname(_secrets_file()), exist_ok=True)
    with open(_secrets_file(), "a", encoding="utf-8") as fh:
        fh.write(f'\n# Student PIN key: the same line must be in the Streamlit Cloud secrets\nPIN_PEPPER = "{key}"\n')
    os.environ["PIN_PEPPER"] = key
    return key


def student_pins_section(cfg):
    """One PIN per student over all courses, for the portal login (off until 'Require a PIN' is ticked)."""
    from qs_core import pins as pinmod
    from qs_core.common import PIN_EXPORT_DIR, PINS_FILE
    st.markdown("#### Student PINs (portal login)")
    st.caption("Each student gets one 6-digit PIN, whatever the number of courses they take with you, and keeps it in "
               "later terms. 'Generate' only creates PINs for students who do not have one yet; 'Reset' replaces a "
               "PIN. The portal stores only salted hashes (portal_data/student_pins.json); the PINs themselves are "
               "only in the lists saved in local/pins on this computer.")
    pepper = ui.get_secret("PIN_PEPPER") or ""
    data = pinmod.load()
    if not pepper:
        st.warning("No PIN key yet. The key (PIN_PEPPER) protects the PINs; it is kept in .streamlit/secrets.toml on "
                   "this computer and must also be added to the Streamlit Cloud secrets.")
        if st.button("Create the PIN key", key="pin_key"):
            _create_pepper()
            ui.flash("success", "PIN key created and saved in .streamlit/secrets.toml.")
            st.rerun()
        return
    if data["students"] and data["pepper_check"] and data["pepper_check"] != pinmod.pepper_check(pepper):
        st.error("The PIN key in .streamlit/secrets.toml is not the one the existing PINs were made with. Restore the "
                 "original PIN_PEPPER line; nothing can be generated until then.")
        return
    with st.expander("PIN key for Streamlit Cloud"):
        st.write("Streamlit Cloud -> your app -> Settings -> Secrets: add this line once (keep the other lines), "
                 "save, and the app restarts. Never share it.")
        st.code(f'PIN_PEPPER = "{pepper}"', language="toml")
    people = pinmod.all_students(cfg)
    miss = [s for s in people if s not in data["students"]]
    ui.metric_grid([ui.metric_card("Students", str(len(people)), "over every course, each once"),
                    ui.metric_card("With a PIN", str(len(people) - len(miss)), ""),
                    ui.metric_card("Without a PIN", str(len(miss)), "new students get one with Generate")])

    def _done(res, what):
        ui.mark_pending(PINS_FILE)
        st.session_state["pin_last"] = res
        ui.flash("success", f"{what}: {len(res['pins'])} PIN(s), saved in {res['file']}. Publish to update the portal.")
        st.rerun()

    g1, g2 = st.columns([1, 2])
    action = None
    if g1.button(f"Generate PINs for {len(miss)} student(s)", type="primary", disabled=not miss, key="pin_gen"):
        action = ("Generated", None)
    with g2:
        who = st.multiselect("Reset the PIN of:", [s for s in people if s in data["students"]], key="pin_reset_ids",
                             format_func=lambda s: f"{s} · {people[s]['Full Name']}")
        if st.button("Reset PIN", disabled=not who, key="pin_reset"):
            action = ("Reset", who)
    if action:
        try:
            res = pinmod.generate(cfg, pepper, sids=action[1], reset=action[1] is not None)
        except Exception as e:  # noqa: BLE001
            res = None
            st.error(str(e))
        if res:
            _done(res, action[0])
    last = st.session_state.get("pin_last")
    if last and last.get("file") and os.path.exists(path(last["file"])):
        st.dataframe(pd.DataFrame([{"Student ID": s, "Full Name": people.get(s, {}).get("Full Name", ""),
                                    "Courses": people.get(s, {}).get("Courses", ""), "PIN": p}
                                   for s, p in last["pins"].items()]), hide_index=True, **ui.wide("dataframe"))
    folder = path(PIN_EXPORT_DIR)
    files = sorted((f for f in os.listdir(folder) if f.endswith(".xlsx")), reverse=True) if os.path.isdir(folder) else []
    if files:
        pick = st.selectbox("PIN lists on this computer:", files, key="pin_file")
        with open(os.path.join(folder, pick), "rb") as fh:
            st.download_button(f"Download {pick}", fh.read(), file_name=pick, key="pin_dl",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    st.markdown("##### Portal login")
    req = bool(cfg["settings"].get("pin_required"))
    on = st.toggle("Require a PIN on the student portal", value=req, key="pin_required",
                   help="Off: students open their page with the Student ID only (as now).")
    if on and miss:
        st.warning(f"{len(miss)} student(s) have no PIN yet and could not sign in.")
    if on != req:
        cfg["settings"]["pin_required"] = bool(on)
        cfgmod.save(cfg)
        ui.mark_pending(CONFIG_FILE)
        ui.refresh()
        ui.flash("success", f"PIN login {'required' if on else 'turned off'}. Publish to update the portal"
                 + (" (the PIN_PEPPER line must already be in the Streamlit Cloud secrets)." if on else "."))
        st.rerun()


def change_rows(d, remove_dropped: bool | None = None) -> list[dict]:
    """One table of roster changes: who joined, who dropped, who changed section, whose name was corrected."""
    rows = []
    for x in d.added:
        rows.append({"Change": "New student", "Student ID": x.get("Student ID", ""), "Full Name": x.get("Full Name", ""),
                     "Details": f"Section {x.get('Section', '')}"})
    for x in d.dropped:
        what = ("row removed" if remove_dropped else "row kept (not removed)") if remove_dropped is not None \
            else "no longer on the report"
        rows.append({"Change": "Dropped", "Student ID": x.get("Student ID", ""), "Full Name": x.get("Full Name", ""),
                     "Details": f"Section {x.get('Section', '')}, {what}"})
    for x in d.section_changes:
        rows.append({"Change": "Section change", "Student ID": x["Student ID"], "Full Name": x["Full Name"],
                     "Details": f"{x['from']} -> {x['to']}"})
    for x in d.name_changes:
        rows.append({"Change": "Name correction", "Student ID": x.get("Student ID", ""),
                     "Full Name": x.get("new", ""), "Details": f"was '{x.get('old', '')}'"})
    return rows


def show_changes(code: str, rows: list[dict], expanded: bool = True, title: str = "changes") -> None:
    counts = {k: sum(1 for r in rows if r["Change"] == k)
              for k in ("New student", "Dropped", "Section change", "Name correction")}
    label = ", ".join(f"{v} {k.lower()}{'s' if v != 1 else ''}" for k, v in counts.items() if v) or "no changes"
    with st.expander(f"{code}: {label}", expanded=expanded and bool(rows)):
        if rows:
            st.dataframe(pd.DataFrame(rows), hide_index=True, **ui.wide("dataframe"))
        else:
            st.caption(f"The workbooks of {code} already match the report.")


def _roster_sync(cfg):
    st.caption("Upload the class roster exported from the school system (one file with a section column, or one "
             "file per section). The first upload creates every course-coded workbook with the template "
             "formatting; later uploads keep all grades, feedback and attendance and report new students, "
             "dropped students and section changes before anything is written.")
    codes = cfgmod.all_courses(cfg)
    if not codes:
        st.info("Create a course in Course Setup first.")
        return
    if st.session_state.get("roster_log") and st.session_state.get("roster_code") in cfg["courses"]:
        _roster_log(cfg)
    code = st.selectbox("Course:", codes, key="ro_course")
    c = cfg["courses"][code]
    saved_col = c.get("roster_section_column", "Section")
    g1, g2 = st.columns([2, 1])
    group_col = g1.radio("Group students into section sheets by:", rmod.SECTION_COLUMNS,
                         index=rmod.SECTION_COLUMNS.index(saved_col), horizontal=True, key=f"ro_group_{code}",
                         help="The university grade report has both a lecture 'Section' (1, 2, ...) and a 'Lab Section' (900+) column. "
                              "The choice is saved with the course so later roster updates group students the same way.")
    only_course = g2.checkbox("Only import rows for this course", value=True, key=f"ro_only_{code}",
                              help="Uses the course-code column of the file when it has one.")
    files = st.file_uploader("Class roster file(s):", type=["xlsx", "xls", "csv"], accept_multiple_files=True,
                             key=f"ro_files_{code}")
    if not files:
        st.caption("Supported: the university instructor grade report export (sheet 'Worksheet', with "
                   "student number, first name, last name, program, course code, Section and Lab Section "
                   "columns) and generic rosters with English or Turkish headers.")
        return
    results = []
    for f in files:
        opts = ["(from the file)"] + c["sections"]
        guess = next((s for s in c["sections"] if s in f.name), None)
        default = st.selectbox(f"Section for students in **{f.name}** without a section column:", opts,
                               index=opts.index(guess) if guess else 0, key=f"ro_sec_{code}_{f.name}")
        try:
            res = rmod.parse_roster(f.getvalue(), f.name, None if default == opts[0] else default,
                                    section_column=group_col, course_code=code if only_course else None)
        except ValueError as e:
            st.error(f"{f.name}: {e}")
            continue
        mapping = ", ".join(f"{k} ← '{v}'" for k, v in res.mapping.items())
        secs = res.students["Section"].value_counts()
        sec_txt = ", ".join(f"{k} ({v})" for k, v in sorted(secs.items(), key=lambda kv: xio.section_sort_key(kv[0])))
        codes_txt = f" Courses in file: {', '.join(f'{k} ({v})' for k, v in res.course_codes.items())}." \
            if res.course_codes else ""
        st.caption(f"{f.name}: {res.format} · sheet '{res.sheet}', header row {res.header_row}, "
                   f"{len(res.students)} students imported. Columns: {mapping}.{codes_txt} "
                   f"Grouped by '{res.section_column}': {sec_txt or 'none'}.")
        for w in res.warnings:
            st.warning(f"{f.name}: {w}")
        results.append(res)
    roster = rmod.combine(results)
    if roster.empty:
        return
    if (roster["Section"] == "").any():
        st.error("Some students still have no section. Choose a section for that file above.")
        return
    has_books = bool(rmod.existing_students(c))
    if has_books and group_col != saved_col:
        st.warning(f"{code} was set up with students grouped by '{saved_col}'. Grouping by '{group_col}' now "
                   f"would report almost every student as a section change and move their rows (grades and "
                   f"attendance move with them). Switch back unless this is intended.")
    unknown_secs = sorted(set(roster["Section"]) - set(c["sections"]), key=xio.section_sort_key)
    add_secs = False
    if unknown_secs:
        st.warning(f"The roster contains section(s) not defined for {code}: {', '.join(unknown_secs)}. "
                   f"A formatted section sheet is created for each of them.")
        add_secs = st.checkbox("Add the new section(s) to the course configuration", value=True,
                               key=f"ro_addsec_{code}")
    with st.expander(f"Roster preview ({len(roster)} students)"):
        st.dataframe(roster, **ui.wide("dataframe"), hide_index=True)

    d = rmod.diff_roster(c, roster)
    st.markdown("##### Changes before applying")
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("New students", len(d.added))
    m2.metric("Dropped / missing", len(d.dropped))
    m3.metric("Section changes", len(d.section_changes))
    m4.metric("Name corrections", len(d.name_changes))
    m5.metric("Unchanged", d.unchanged)
    if d.missing_files:
        st.info("These workbooks do not exist yet and will be generated from the templates: "
                + ", ".join(d.missing_files))
    if d.added:
        st.markdown("**Newly added students**")
        st.dataframe(pd.DataFrame(d.added), **ui.wide("dataframe"), hide_index=True)
    if d.dropped:
        st.markdown("**Dropped / missing from the roster**")
        st.dataframe(pd.DataFrame(d.dropped), **ui.wide("dataframe"), hide_index=True)
    if d.section_changes:
        st.markdown("**Section changes**")
        st.dataframe(pd.DataFrame([{"Student ID": x["Student ID"], "Full Name": x["Full Name"],
                                    "Change": f"{x['from']} -> {x['to']}"} for x in d.section_changes]),
                     **ui.wide("dataframe"), hide_index=True)
    if d.name_changes:
        st.markdown("**Name corrections**")
        st.dataframe(pd.DataFrame(d.name_changes).rename(columns={"old": "Current name", "new": "Roster name"}),
                     **ui.wide("dataframe"), hide_index=True)
    if not d.has_changes:
        st.success("The workbooks already match this roster.")
        return

    o1, o2, o3 = st.columns(3)
    remove = o1.checkbox("Remove dropped students", value=False,
                         help="Off by default: dropped students keep their rows and records.")
    names = o2.checkbox("Apply name corrections", value=True)
    upd_db = o3.checkbox(f"Update sections/names in {DB_FILE}", value=True)
    confirm = True
    if remove and d.dropped:
        confirm = st.checkbox(f"I confirm deleting {len(d.dropped)} student row(s) (a backup is kept).")
    if st.button("Apply roster changes", type="primary", disabled=not confirm):
        if add_secs or group_col != saved_col:
            if add_secs:
                c["sections"] = sorted(set(c["sections"]) | set(unknown_secs), key=xio.section_sort_key)
            c["roster_section_column"] = group_col
            cfgmod.save(cfg)
        with st.spinner("Updating workbooks..."):
            try:
                log = rmod.apply_roster(c, roster, remove_dropped=remove, update_names=names,
                                        update_database=upd_db)
            except ValueError as e:
                st.error(str(e))
                return
        ui.refresh()
        st.session_state["roster_log"] = log
        ui.mark_pending(*[f for f in cfgmod.published_course_files(c) + [DB_FILE]])
        st.session_state["roster_code"] = code
        if add_secs or group_col != saved_col:
            log.append(f"Saved to the course configuration: grouping by '{group_col}', sections "
                       f"{', '.join(c['sections'])}.")
        st.rerun()


def _roster_log(cfg):
    st.success("Roster applied. Every file was backed up first.")
    for line in st.session_state["roster_log"]:
        st.write("• " + line)
    pub = [f for f in cfgmod.published_course_files(cfg['courses'][st.session_state['roster_code']]) + [DB_FILE] if os.path.exists(path(f))]
    with st.container(border=True):
        show_pre_push(pub, f"Roster sync: {st.session_state['roster_code']}", key="ro")
    if st.button("Dismiss", key="ro_dismiss"):
        st.session_state.pop("roster_log", None)
        st.rerun()
    st.caption("Published files: " + ", ".join(pub) + ". Attendance and grade workbooks stay local "
               "(they are git-ignored).")
