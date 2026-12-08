"""Grade & Feedback Revision: edit one existing score/feedback without opening Excel.
Used by the Local Desktop UI and the web Instructor Dashboard. It is a targeted editor (course -> section ->
item -> student), not a roster browser: only the selected student's record for the selected item is shown."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from qs_core import config as cfgmod
from qs_core import revision as rev

from . import common as ui


def render(cfg, key: str = "rev"):
    t_grade, t_att = st.tabs(["Grades and feedback", "Attendance"])
    with t_att:
        attendance_part(cfg, key)
    with t_grade:
        grades_part(cfg, key)
    _publish(key)


def attendance_part(cfg, key: str):
    """Change one student's attendance for one week. Marking present releases a held paper (signature missing)."""
    from qs_core import held as heldmod
    st.caption("Correct one student's attendance for one week (attendance workbook and portal database, stamped "
               "backups first). Papers of students whose signature was missing are graded but held: the student "
               "sees 0 with a 'signature missing' note until you mark them present here, then the held score and "
               "feedback count.")
    codes = cfgmod.all_courses(cfg)
    if not codes:
        st.info("No courses yet.")
        return
    a1, a2, a3, a4 = st.columns([1.1, 0.8, 0.8, 2.3])
    code = a1.selectbox("Course", codes, key=f"{key}_a_course")
    c = cfg["courses"][code]
    section = a2.selectbox("Section", c["sections"] or ["901"], key=f"{key}_a_sec_{code}")
    week = a3.selectbox("Week", rev.attendance_weeks(c), key=f"{key}_a_week_{code}")
    from qs_core import excel_io as xio
    from qs_core.common import path
    import os
    at = c["workbooks"]["attendance"]
    studs = [s for s in (xio.read_students(at) if os.path.exists(path(at)) else []) if s["Section"] == section]
    held_all = heldmod.for_course(code)
    held_ids = {e["student_id"] for e in held_all if int(e["week"]) == int(week)}
    if not studs:
        st.warning(f"No students found for Section {section} in {at}.")
        return
    sid = a4.selectbox("Student", [s["Student ID"] for s in studs], index=None,
                       placeholder="Select the student",
                       format_func=lambda x: next(f"{s['Student ID']} · {s['Full Name']}"
                                                  + (" · held paper" if x in held_ids else "")
                                                  for s in studs if s["Student ID"] == x),
                       key=f"{key}_a_sid_{code}_{section}_{week}")
    if sid:
        cur = rev.current_attendance(c, sid, week)
        mine = heldmod.for_student(code, sid, week)
        shown = cur["db"] or cur["workbook"]
        with st.container(border=True):
            st.markdown(f'<div class="statusline"><span><b>Now</b> '
                        f'{rev.ATT_MARKS.get(shown, shown or "not recorded")}</span>'
                        f'<span><b>Attendance workbook</b> {cur["workbook"] or "—"}</span>'
                        f'<span><b>Database</b> {cur["db"] or "—"} ({cur["rows"]} record(s))</span></div>',
                        unsafe_allow_html=True)
            for e in mine:
                st.info(f"Held paper: {e['item']} = {float(e['score']):g}. It counts as soon as the student is marked "
                        f"present.")
            with st.form(f"{key}_a_form_{code}_{sid}_{week}"):
                mark = st.radio("Attendance", list(rev.ATT_MARKS), format_func=rev.ATT_MARKS.get, horizontal=True,
                                index=0 if shown != "-" else 1)
                reason = st.text_input("Reason (kept in revision_log.json)",
                                       placeholder="e.g. Signed on the wrong line; confirmed in class")
                ok = st.form_submit_button("Save attendance", type="primary")
            if ok:
                try:
                    stud = next(s for s in studs if s["Student ID"] == sid)
                    out = rev.set_attendance(c, sid, int(week), mark, reason, student=stud)
                    ui.mark_pending(*out["files"])
                    ui.refresh()
                    st.session_state[f"{key}_msg"] = f"Attendance revision: {code} Week {week} ({section})"
                    ui.flash("success", " ".join(out["log"]) + " Review the pre-push preview below and confirm.")
                except Exception as e:  # noqa: BLE001
                    ui.flash("error", f"Attendance change failed: {e}")
                st.rerun()
    with st.expander(f"Held papers in {code} ({len(held_all)})"):
        if held_all:
            st.dataframe(pd.DataFrame([{"Week": e["week"], "Item": e["item"], "Student ID": e["student_id"],
                                        "Section": e.get("section", ""), "Held score": str(e["score"]),
                                        "Since": str(e.get("held_at", ""))[:16].replace("T", " ")}
                                       for e in held_all]), hide_index=True, **ui.wide("dataframe"))
        else:
            st.caption("No held papers.")
        if st.button("Look for held papers in earlier grading runs", key=f"{key}_a_backfill_{code}"):
            n = heldmod.backfill_from_queues(c)
            ui.flash("success", f"{n} paper(s) from earlier runs added to the held papers.")
            st.rerun()


def grades_part(cfg, key: str):
    st.caption("Update one student's score (and, for quizzes and experiments, the feedback) after a revision "
               "request. A stamped backup is made "
               "first; the course workbook (formatting unchanged) and, for quizzes, the portal database are updated. "
               "Publish afterwards with the pre-push preview below.")
    codes = cfgmod.all_courses(cfg)
    if not codes:
        st.info("No courses yet.")
        return
    c1, c2, c3, c4 = st.columns([1.1, 0.8, 1.1, 2.2])
    code = c1.selectbox("Course", codes, key=f"{key}_course")
    c = cfg["courses"][code]
    section = c2.selectbox("Section", c["sections"] or ["901"], key=f"{key}_sec_{code}")
    items = rev.items(c)
    if not items:
        st.info("This course has no evaluation criteria yet.")
        return
    labels = [f"{i.criterion} · {i.label}" if i.criterion not in i.label else i.label for i in items]
    idx = c3.selectbox("Item", range(len(items)), format_func=lambda k: labels[k], key=f"{key}_item_{code}")
    item = items[idx]
    studs = rev.students(c, item, section)
    if not studs:
        st.warning(f"No students found for Section {section} in {item.workbook}. Import the roster or create the "
                   f"workbook first.")
        return
    sid = c4.selectbox("Student", [s["Student ID"] for s in studs], index=None,
                       placeholder="Select the student who requested the revision",
                       format_func=lambda x: next(f"{s['Student ID']} · {s['Full Name']}" for s in studs
                                                  if s["Student ID"] == x),
                       key=f"{key}_sid_{code}_{section}")
    if not sid:
        return
    cur = rev.current(c, item, sid)
    with st.container(border=True):
        st.markdown(f'<div class="statusline"><span><b>Current score</b> '
                    f'{cur["score"] if cur["score"] is not None else "not entered"}</span>'
                    f'<span><b>Source</b> {cur["source"] or "—"}</span><span><b>Item</b> {item.label}</span></div>',
                    unsafe_allow_html=True)
        with st.form(f"{key}_form_{code}_{item.label}_{sid}"):
            f1, f2 = st.columns([1, 3])
            score = f1.number_input("New score (0-100)", 0.0, 100.0,
                                    float(cur["score"]) if cur["score"] is not None else 0.0, 0.5)
            clear = f1.checkbox("Clear the score", value=False, help="Leaves the cell empty (e.g. excused).")
            if item.has_feedback:
                fb = f2.text_area("Feedback", cur["feedback"], height=110)
            else:
                fb = ""
                f2.caption(f"{item.criterion} has no written feedback; only the score is stored.")
            reason = st.text_input("Reason (kept in revision_log.json)", placeholder="e.g. Student request; part B "
                                                                                    "re-checked")
            ok = st.form_submit_button("Save revision", type="primary")
        if ok:
            try:
                out = rev.save(c, item, sid, None if clear else score, fb, reason)
                ui.mark_pending(*out["files"])
                ui.refresh()
                st.session_state[f"{key}_msg"] = f"Grade revision: {code} {item.label} ({section})"
                ui.flash("success", " ".join(out["log"]) + " Review the pre-push preview below and confirm.")
            except Exception as e:  # noqa: BLE001
                ui.flash("error", f"Revision failed: {e}")
            st.rerun()
    hist = [h for h in rev.history(code) if h["item"] == item.label and h["student_id"] == sid]
    if hist:
        st.caption("Earlier revisions of this record: " + " · ".join(
            f"{h['at'][:16].replace('T', ' ')} {h['old_score']} -> {h['new_score']}" for h in hist[:5]))


def _publish(key):
    """Pre-push preview for the files changed by revisions in this session."""
    from qs_core import gitops
    from .grading_tabs import show_pre_push
    if not st.session_state.get(f"{key}_msg"):
        return
    pending = ui.pending_files()
    targets = [f for f in gitops.publishable_files(ui.config()) if f in pending]
    st.divider()
    show_pre_push(targets or gitops.publishable_files(ui.config()), st.session_state[f"{key}_msg"],
                  key=f"{key}_push")
