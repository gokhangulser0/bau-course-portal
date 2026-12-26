"""Student portal: announcement feed, New badges, overview/standing, What-If, weekly log, class comparison."""
from __future__ import annotations

import time

import altair as alt
import pandas as pd
import streamlit as st

import portal_logic as pl
from portal_logic import fmt_num, safe_html as esc
from qs_core import announcements as annmod
from qs_core import badges
from qs_core import config as cfgmod
from qs_core import exemptions as exmod
from qs_core import letters as lgmod
from qs_core import pins as pinmod
from qs_core import standing as stmod
from qs_core.common import CONFIG_FILE, DB_FILE, PINS_FILE, clean_id, clean_section

from . import common as ui


# ----------------------------------------------------------------------------- attendance limit
def absence_status(c, rows) -> dict | None:
    """Absences against the course's attendance rule; None when attendance is not mandatory."""
    if not c:
        return None
    allowed = cfgmod.allowed_absences(c)
    if allowed is None:
        return None
    attended, held = pl.student_attendance(rows)
    absent = held - attended
    left = allowed - absent
    level = "over" if left < 0 else "limit" if left == 0 else "close" if left == 1 else "ok"
    return {"allowed": allowed, "absent": absent, "attended": attended, "held": held, "left": left,
            "level": level, "rule": cfgmod.attendance_rule_text(c)}


def _weeks(n: int) -> str:
    return f"{n} week{'s' if n != 1 else ''}"


def absence_message(a: dict) -> str:
    n, allowed = a["absent"], a["allowed"]
    allow_txt = ("no absences are allowed" if allowed == 0 else
                 f"{allowed} absence{'s are' if allowed != 1 else ' is'} allowed")
    if a["level"] == "over":
        return f"You have missed {_weeks(n)}, and {allow_txt} in this course. Please talk to your instructor."
    if a["level"] == "limit":
        if allowed == 0:
            return "This course allows no absences: missing a week puts you over the attendance limit."
        used = "your only allowed absence" if allowed == 1 else f"all {allowed} allowed absences"
        return f"You have used {used}. One more absence puts you over the attendance limit of this course."
    if a["level"] == "close":
        return f"Only 1 absence left: you have missed {_weeks(n)} and {allow_txt}."
    return f"{n} of {allowed} allowed absences used, {a['left']} left."


def absence_card(a: dict) -> str:
    pct = 100 if a["allowed"] == 0 else min(100, round(100 * a["absent"] / a["allowed"]))
    if a["allowed"] == 0 and a["absent"] == 0:
        pct = 0
    rate = f" · attended {a['attended']} of {a['held']} weeks held" if a["held"] else ""
    return (f'<div class="att-card att-{a["level"]}"><div class="att-head"><span>Attendance limit</span>'
            f'<span class="att-count">{a["absent"]} / {a["allowed"]} absences</span></div>'
            f'<div class="att-bar"><div style="width:{pct}%"></div></div>'
            f'<div class="att-msg">{esc(absence_message(a))}</div>'
            f'<div class="att-rule">{esc(a["rule"])}{rate}</div></div>')


# ----------------------------------------------------------------------------- letter grade estimate
def weighted_average(c, sid, df_db, tables) -> float | None:
    """The student's weighted average over the graded part (0-100), as on the Overview."""
    rows = course_rows(df_db, sid, c["code"])
    q = pl.student_quiz_scores(rows)
    section = pl.student_section(rows) if not rows.empty else ""
    held = pl.held_quizzes(df_db, c["code"], section) | set(q) if section else set(q)
    res = stmod.compute(c, sid, q, held, tables, attendance=pl.student_attendance(rows),
                        exempt_grade=exmod.grades_from_tables(c, tables).get(sid))
    earned, base = stmod.totals(res)
    return 100.0 * earned / base if base else None


@st.cache_data(ttl=600, show_spinner=False)
def _class_averages(code, stamp, _c, _df_db, _tables) -> list[float]:
    """Weighted averages of every student of the course (for the T-score). `stamp` keys the cache to the data."""
    ids = sorted(set(_df_db.loc[_df_db["course_code"] == code, "student_id"])) if not _df_db.empty else []
    out = []
    for sid in ids:
        v = weighted_average(_c, sid, _df_db, _tables)
        if v is not None:
            out.append(round(v, 4))
    return out


def class_stats(c, df_db, tables):
    lg = c.get("letter_grade") or {}
    if lg.get("method") != "tscore":
        return None
    stamp = (ui.mtime(DB_FILE), ui.mtime(CONFIG_FILE),
             tuple(sorted((k, ui.mtime(k)) for k in tables)))
    return lgmod.class_stats(_class_averages(c["code"], stamp, c, df_db, tables))


def letter_card(est: dict, score: float, absence: dict | None) -> str:
    if est["method"] == "tscore":
        basis = f"T-score {est['value']:.1f} from your weighted average {score:.1f} and the class average"
    else:
        basis = f"from your weighted average so far: {score:.1f} / 100"
    nxt = ""
    if est["next"]:
        up, _need = est["next"]
        nxt = (f"<div class='att-rule'>Next letter {esc(up)}: about {est['gap']:.1f} more point"
               f"{'s' if round(est['gap'], 1) != 1 else ''} of weighted average.</div>")
    warn = ""
    if absence and absence["level"] == "over":
        warn = ("<div class='att-msg'><b>You are over the attendance limit of this course, which can lead to a "
                "failing grade whatever the scores.</b></div>")
    fb = (" The class is still too small for the curve, so fixed ranges are used." if est["fallback"] else "")
    return (f'<div class="att-card att-letter"><div class="att-head"><span>Letter grade estimate</span>'
            f'<span class="att-count">{esc(est["letter"])} <small>· GPA {est["gpa"]:.2f}</small></span></div>'
            f'<div class="att-msg">{esc(basis)}.</div>{nxt}{warn}'
            f'<div class="att-rule">Only an estimate from the graded part so far.{fb} Final letter grades are '
            f'decided by the course instructor at the end of the term.</div></div>')


# ----------------------------------------------------------------------------- charts
def trend_chart(frame):
    return (
        alt.Chart(frame).mark_line(point=True)
        .encode(
            x=alt.X("quiz_n:O", title="Quiz"),
            y=alt.Y("score:Q", title="Score", scale=alt.Scale(domain=[0, 100])),
            color=alt.Color("series:N", title=None),
            tooltip=[alt.Tooltip("quiz_n:O", title="Quiz"), alt.Tooltip("series:N", title=""),
                     alt.Tooltip("score:Q", title="Score")],
        ).properties(height=260)
    )


def hist_chart(hist):
    return (
        alt.Chart(hist).mark_bar()
        .encode(
            x=alt.X("bin:N", sort=list(hist["bin"]), title="Score range"),
            y=alt.Y("count:Q", title="Students"),
            color=alt.condition("datum.mine", alt.value("#ff7f0e"), alt.value("#4c78a8")),
            tooltip=[alt.Tooltip("bin:N", title="Range"), alt.Tooltip("count:Q", title="Students")],
        ).properties(height=240)
    )


# ----------------------------------------------------------------------------- feed
def feed_html(items) -> str:
    if not items:
        return ""
    parts = []
    for a in items:
        new = badges.announcement_recent(a)
        when = (a.get("updated_at") or a.get("created_at") or "")[:16].replace("T", " ")
        parts.append(
            f'<div class="feed-item"><div class="t">{esc(a["title"])}{ui.NEW_BADGE if new else ""}</div>'
            f'<div class="m">{esc(annmod.scope_label(a))} · {esc(when)}</div>'
            f'<div class="b">{esc(a["body"])}</div></div>')
    return '<div class="feed">' + "".join(parts) + "</div>"


def show_feed(items, title="Announcements"):
    if items:
        st.markdown(f"#### {title}")
        st.markdown(feed_html(items), unsafe_allow_html=True)


# ----------------------------------------------------------------------------- per-course data
def course_rows(df, sid, course):
    if df.empty:
        return pd.DataFrame()
    return df[(df["student_id"] == sid) & (df["course_code"] == course)]


def find_enrolments(cfg, df_all, sid):
    """[(course, section, name)] from the portal database and every course workbook."""
    found = {}
    if not df_all.empty:
        m = df_all[df_all["student_id"] == sid]
        for course, g in m.groupby("course_code"):
            found[course] = [pl.student_section(g), g.iloc[0]["full_name"]]
    ros = ui.roster_sheet()
    if not ros.empty:
        for r in ros[ros["student_id"] == sid].to_dict("records"):
            cur = found.setdefault(r["course_code"], ["", ""])
            cur[0] = cur[0] or r["section"]
            cur[1] = cur[1] or r["full_name"]
    for code, c in cfg["courses"].items():
        for comp in cfgmod.workbook_components(c):
            row = stmod.student_row(ui.table(comp["workbook"]), sid)
            if row:
                cur = found.setdefault(code, ["", ""])
                cur[0] = cur[0] or clean_section(row.get("Section"))
                cur[1] = cur[1] or str(row.get("Full Name") or "")
    # only courses that exist in the configuration (a removed course may still have rows in the database)
    return [(c, s, n) for c, (s, n) in sorted(found.items()) if c in cfg["courses"]]


def record_items(course_code, c, sid, rows, status_rows, tables, updates):
    """[(label, group)] for every record of this student updated within the last badges.NEW_DAYS days."""
    out = []
    if not rows.empty:
        # A row with a quiz score reports the quiz; only attendance-only rows report attendance
        att_only = rows[rows["quiz_score_num"].isna()] if "quiz_score_num" in rows else rows
        for wk, g in sorted(att_only.groupby("week_no"), key=lambda x: x[0], reverse=True):
            if any(badges.is_recent(v) for v in g.get("updated_at", [])):
                out.append((f"{course_code} · Week {int(wk)} attendance", f"week:{int(wk)}"))
        graded = rows[rows["quiz_n"].notna() & rows["quiz_score_num"].notna()].sort_values("quiz_n", ascending=False)
        for _, r in graded.iterrows():
            if badges.is_recent(r.get("updated_at")):
                q = int(r["quiz_n"])
                out.append((f"{course_code} · Quiz {q} score and feedback", f"quiz:{q}"))
    for rec in (status_rows.to_dict("records") if not status_rows.empty else []):
        if badges.is_recent(rec.get("created_at")):
            w = int(rec["week_no"])
            out.append((f"{course_code} · Week {w}: no class", f"week:{w}"))
    if c:
        for comp in cfgmod.workbook_components(c):
            row = stmod.student_row(tables.get(comp["workbook"]), sid) or {}
            for col in reversed(cfgmod.item_columns(comp)):
                if stmod.to_number(row.get(col)) is None:
                    continue
                ts = badges.item_updated(updates, course_code, col, sid)
                if ts and badges.is_recent(ts):
                    out.append((f"{course_code} · {col}", f"item:{comp['key']}:{col}"))
    return out


# ----------------------------------------------------------------------------- cards
def class_week_card(item, section, stats, course, open_feedback, new_groups):
    chip = ('<span class="chip chip-present">Present</span>' if item["attendance"] == "+"
            else '<span class="chip chip-exempt">Exempt from the lab</span>' if item["attendance"] == exmod.EX_MARK
            else '<span class="chip chip-absent">Absent</span>')
    attended = item["attended_section"]
    visit = ""
    if item["attendance"] == "+" and attended and section and attended != section:
        visit = f'<span class="chip chip-visit">Attended the Section {esc(attended)} session</span>'
    wk_new = f"week:{item['week_no']}" in new_groups
    n_q = len(item["quizzes"])
    nq = f' <span class="muted">· {n_q} quizzes</span>' if n_q > 1 else ""
    quiz_html, can_open = [], open_feedback
    for r in item["quizzes"]:
        q = int(r["quiz_n"])
        bits = [f'<span class="quiz-name">Quiz {q}</span>',
                f'<span class="score">{esc(fmt_num(r["quiz_score_num"]))} / 100</span>']
        if f"quiz:{q}" in new_groups:
            bits.append(ui.NEW_BADGE)
        st_ = stats.get((course, q))
        if st_:
            bits.append(f'<span class="muted">Class average: <b>{st_["mean"]:.1f}</b> / 100</span>')
        fb = r.get("feedback")
        fb_html = ""
        if pd.notna(fb) and str(fb).strip():
            op = " open" if can_open else ""
            can_open = False
            fb_html = (f'<details{op}><summary>Instructor feedback</summary>'
                       f'<div class="fb">{esc(fb)}</div></details>')
        quiz_html.append(f'<div class="quiz-row"><div class="row">{"".join(bits)}</div>{fb_html}</div>')
    if not quiz_html:
        quiz_html = ['<div class="row"><span class="muted">No quiz evaluated this week.</span></div>']
    return (f'<div class="week-card"><div class="head"><span>{esc(item["label"])}{nq}'
            f'{ui.NEW_BADGE if wk_new else ""}</span>'
            f'<span>{chip} {visit}</span></div>{"".join(quiz_html)}</div>')


def no_class_card(item, new_groups):
    note = str(item["row"].get("note") or "").strip()
    note_html = f'<div class="note"><b>Instructor note:</b> {esc(note)}</div>' if note else ""
    badge = ui.NEW_BADGE if f"week:{item['week_no']}" in new_groups else ""
    return (f'<div class="week-card"><div class="head"><span>{esc(item["label"])}{badge}</span>'
            f'<span class="chip chip-noclass">No class this week</span></div>'
            f'<div class="muted" style="margin-top:6px">This week does not count as an absence.</div>'
            f'{note_html}</div>')


# ----------------------------------------------------------------------------- overview


def _ordered(results):
    rank = {n: i for i, n in enumerate(cfgmod.CRITERIA_ORDER)}
    return sorted(results, key=lambda r: rank.get(cfgmod.criterion_of(r.comp) or "", 99))


def _is_new(r, new_groups) -> bool:
    comp = r.comp
    if comp["type"] == "quiz":
        return any(f"quiz:{i.label.split()[-1]}" in new_groups for i in r.items)
    return any(f"item:{comp['key']}:{i.label}" in new_groups for i in r.items)


def criterion_card(r, att, new_groups, show_points: bool) -> str:
    """One evaluation-criterion card: name, weight, score/status, contribution bar, item chips."""
    comp = r.comp
    name = comp["label"]
    w = comp["weight"]
    weight_html = f'<span class="crit-weight">{w:g}%</span>' if w > 0 else \
        '<span class="crit-weight muted">Weight not set</span>'
    n_items = len(r.items)
    n_eval = len(r.evaluated)
    n_held = sum(1 for i in r.items if i.held)
    if r.exempt is not None:
        value = f"{fmt_num(r.exempt)}<small> / 100</small>"
        status = ("graded", "Exempt from the lab · your previous lab grade counts")
    elif comp["type"] == "attendance":
        s = r.items[0].score
        value = f"{s:.0f}%" if s is not None else "—"
        status = ("graded", f"{att[0]} of {att[1]} weeks attended") if s is not None else ("pending", "No weeks recorded yet")
    elif n_items == 1:
        s = r.items[0].score
        value = f"{fmt_num(s)}<small> / 100</small>" if s is not None else "—"
        if s is not None:
            status = ("graded", "Graded")
        elif r.items[0].held:
            status = ("missing", "No score recorded for you")
        else:
            status = ("pending", "Not published yet")
    else:
        value = f"{r.display_avg:.1f}<small> / 100</small>" if r.display_avg is not None else "—"
        if n_held == 0:
            status = ("pending", "Not published yet")
        elif n_held >= n_items:
            status = ("graded", f"Complete · {n_eval} of {n_items} graded")
        else:
            status = ("progress", f"In progress · {n_held} of {n_items} held")
    rule = stmod.rule_text(comp) if comp["type"] in ("quiz", "items") else ""
    bar = ""
    if w > 0 and show_points:
        pct = max(0.0, min(100.0, 100.0 * r.earned / w)) if w else 0
        bar = (f'<div class="crit-bar"><div style="width:{pct:.1f}%"></div></div>'
               f'<div class="crit-pts">+{r.earned:.2f} of {w:.2f} pts</div>')
    chips = ""
    if n_items > 1 and comp["type"] != "quiz" and r.exempt is None:
        parts = []
        for i in reversed(r.items):           # the latest (highest-numbered) item first
            cls = "chip-done" if i.score is not None else ("chip-miss" if i.held else "chip-wait")
            txt = fmt_num(i.score) if i.score is not None else ("0" if i.held else "—")
            nb = " •" if f"item:{comp['key']}:{i.label}" in new_groups else ""
            parts.append(f'<span class="item-chip {cls}" title="{esc(i.label)}">{esc(i.label)}: {txt}{nb}</span>')
        chips = '<div class="crit-chips">' + "".join(parts) + "</div>"
    badge = ui.NEW_BADGE if _is_new(r, new_groups) else ""
    return (f'<div class="crit-card"><div class="crit-head"><span class="crit-name">{esc(name)}{badge}</span>'
            f'{weight_html}</div>'
            f'<div class="crit-value">{value}</div>'
            f'<div class="crit-status st-{status[0]}">{esc(status[1])}</div>'
            f'{f"<div class=crit-rule>{esc(rule.capitalize())}</div>" if rule else ""}'
            f'{bar}{chips}</div>')


def overview_tab(cfg, c, course, sid, section, rows, df_db, stats, tables, new_groups):
    exempt = exmod.grades_from_tables(c, tables).get(sid)
    absence = None if exempt is not None else absence_status(c, rows)
    if exempt is not None:
        st.markdown(f'<div class="att-card att-exempt"><div class="att-head"><span>Lab exemption</span>'
                    f'<span class="att-count">{fmt_num(exempt)} / 100</span></div>'
                    f'<div class="att-msg">You are exempt from the lab part of this course (experiments and the '
                    f'lab final). Your previous lab grade counts for it, and lab attendance is not required.</div>'
                    f'</div>', unsafe_allow_html=True)
    if absence:
        st.markdown(absence_card(absence), unsafe_allow_html=True)
    qscores = pl.student_quiz_scores(rows)
    results = None
    if c and c["components"]:
        held = pl.held_quizzes(df_db, course, section) | set(qscores)
        att = pl.student_attendance(rows)
        results = _ordered(stmod.compute(c, sid, qscores, held, tables, attendance=att, exempt_grade=exempt))
        show = bool(c.get("show_standing"))
        earned, base = stmod.totals(results)
        total_w = sum(r.weight for r in results if r.weight > 0)

        st.markdown("#### Evaluation Criteria")
        st.caption("Every assessment of this course, its weight in the final grade and your current result.")
        st.markdown('<div class="crit-grid">' + "".join(criterion_card(r, att, new_groups, show) for r in results)
                    + "</div>", unsafe_allow_html=True)
        for r in results:
            comp = r.comp
            if comp["type"] not in ("items", "single") or not cfgmod.has_feedback(comp) or r.exempt is not None:
                continue                      # feedback only for Experiment / Lab Report (and quizzes above)
            row = stmod.student_row(tables.get(comp["workbook"]), sid) or {}
            notes = [(i.label, i.score, row.get(cfgmod.feedback_column(i.label))) for i in r.items]
            notes = [(lb, sc, fb) for lb, sc, fb in reversed(notes) if sc is not None or (fb and str(fb).strip()
                                                                                         and str(fb).lower() != "nan")]
            if notes:
                with st.expander(f"{comp['label']} feedback ({len(notes)})"):
                    for lb, sc, fb in notes:
                        score = f"{fmt_num(sc)} / 100" if sc is not None else "No score"
                        text = esc(fb) if fb and str(fb).lower() != "nan" else "No written feedback."
                        st.markdown(f'<div class="fb"><b>{esc(lb)}</b> · {score}<br>{text}</div>',
                                    unsafe_allow_html=True)
        lg = c.get("letter_grade") or {}
        if show and lg.get("enabled") and base:
            est = lgmod.estimate(100.0 * earned / base, lg, class_stats(c, df_db, tables))
            if est:
                st.markdown(letter_card(est, 100.0 * earned / base, absence), unsafe_allow_html=True)
        if show:
            ui.metric_grid([
                ui.metric_card("Current standing", f"{earned:.2f} / {base:.2f} pts",
                               f"From criteria that have started ({base:g}% of the grade)"),
                ui.metric_card("Weighted so far", f"{(100 * earned / base) if base else 0:.1f}%",
                               "Your average over the graded part"),
                ui.metric_card("Total configured weight", f"{total_w:g}%",
                               "Remaining criteria are still to come" if base < total_w else "All criteria have started"),
            ])
        else:
            st.info("Your instructor has not published the overall standing for this course yet. The scores above "
                    "are shown as they are entered.")
    elif c:
        st.info("No evaluation criteria have been published for this course yet.")

    trend = pl.trend_frame(rows, stats, course) if not rows.empty else pd.DataFrame()
    if not trend.empty:
        st.markdown("#### Your Quiz Scores vs. Class Average")
        st.altair_chart(trend_chart(trend), **ui.wide("altair_chart"))

    if results and c.get("show_standing"):
        lg = c.get("letter_grade") or {}
        whatif_block(results, qscores, sid, course,
                     letter=(lg, class_stats(c, df_db, tables)) if lg.get("enabled") else None)


def whatif_block(results, qscores, sid, course, letter=None):
    pending = [r for r in results if r.weight > 0 and r.pending_count > 0 and r.comp["type"] != "attendance"]
    st.markdown("#### What-if Calculator")
    if not pending:
        st.info("Every graded component has been held, so there is nothing left to simulate.")
        return
    assumed = {}
    cols = st.columns(min(3, len(pending)))
    for k, r in enumerate(pending):
        comp = r.comp
        ev = r.evaluated
        default = int(pl.half_up(sum(ev) / len(ev))) if ev else 70
        what = (f"the {r.pending_count} remaining {comp['label'].lower()} item(s)" if comp["type"] != "single"
                else f"the {comp['label'].lower()}")
        with cols[k % len(cols)]:
            assumed[r.key] = st.slider(f"If I score on average ... on {what}:", 0, 100, default,
                                       key=f"whatif_{sid}_{course}_{r.key}")
    res = stmod.what_if(results, assumed)
    cards = []
    for r in pending:
        cur, proj, _mx = res["per"][r.key]
        cards.append(ui.metric_card(f"{r.comp['label']} points", f"{proj:.2f} / {r.weight:.2f}",
                                    f"{proj - cur:+.2f} vs. now"))
    cards.append(ui.metric_card(f"Projected standing ({res['base']:g}% base)",
                                f"{res['projected']:.2f} / {res['base']:.2f}",
                                f"max possible {res['max']:.2f}"))
    if letter and res["base"]:
        est = lgmod.estimate(100.0 * res["projected"] / res["base"], letter[0], letter[1])
        best = lgmod.estimate(100.0 * res["max"] / res["base"], letter[0], letter[1])
        if est:
            cards.append(ui.metric_card("Projected letter (estimate)", f"{est['letter']} · {est['gpa']:.2f}",
                                        f"best possible {best['letter']}" if best else ""))
    ui.metric_grid(cards)
    notes = [f"{r.comp['label']}: {stmod.rule_text(r.comp)}" for r in pending if r.comp["type"] != "single"]
    st.caption(("; ".join(notes) + ". " if notes else "") +
               "A cancelled class does not change the total number of quizzes. "
               "This is an estimate, not an official grade.")


# ----------------------------------------------------------------------------- PIN login
LOCK_AFTER = 5            # wrong PINs for one Student ID ...
LOCK_MINUTES = 15         # ... lock that ID for this long
SESSION_HOURS = 2         # a signed-in browser session expires after this long


@st.cache_resource
def _failures() -> dict:
    """{student_id: [time of each wrong PIN]} shared by every visitor of this portal process."""
    return {}


@st.cache_data(ttl=60, show_spinner=False)
def _pin_data(m):
    return pinmod.load()


def _locked(sid: str) -> bool:
    now = time.time()
    recent = [t for t in _failures().get(sid, []) if t > now - LOCK_MINUTES * 60]
    _failures()[sid] = recent
    return len(recent) >= LOCK_AFTER


def pin_login() -> str:
    """Student ID + PIN form; returns the signed-in Student ID ("" until the student has signed in)."""
    auth = st.session_state.get("auth")
    if auth and time.time() - auth["at"] < SESSION_HOURS * 3600:
        c1, c2 = st.columns([4, 1])
        c1.caption(f"Signed in as {auth['sid']}.")
        if c2.button("Sign out", key="pin_signout"):
            st.session_state.pop("auth", None)
            st.rerun()
        return auth["sid"]
    st.session_state.pop("auth", None)
    with st.form("pin_login", clear_on_submit=False):
        raw = st.text_input("Student ID:", placeholder="e.g. 1111111")
        pin = st.text_input("PIN:", type="password", max_chars=pinmod.PIN_LENGTH,
                            help="The 6-digit PIN you received from your course assistant.")
        go = st.form_submit_button("Sign in", type="primary")
    if not go:
        return ""
    sid = clean_id(raw)
    if not sid or not str(pin).strip():
        st.error("Enter your Student ID and your 6-digit PIN.")
        return ""
    if _locked(sid):
        st.error(f"Too many wrong PINs for this Student ID. Try again in {LOCK_MINUTES} minutes.")
        return ""
    pepper = ui.get_secret("PIN_PEPPER") or ""
    data = _pin_data(ui.mtime(PINS_FILE))
    if not pepper or not data["students"] or data["pepper_check"] != pinmod.pepper_check(pepper):
        st.error("Signing in is not available right now. Please let your course assistant know.")
        return ""
    if pinmod.verify(sid, pin, pepper, data):
        _failures().pop(sid, None)
        st.session_state["auth"] = {"sid": sid, "at": time.time()}
        st.rerun()
    _failures().setdefault(sid, []).append(time.time())
    st.error("Student ID or PIN is incorrect. If you have not received a PIN yet, ask your course assistant.")
    return ""


# ----------------------------------------------------------------------------- main view
def render():
    cfg = ui.config()
    settings = cfg["settings"]
    df_all, df_db, status_df, stats, _hidden = ui.database()
    all_ann = ui.announcements()
    limit = int(settings.get("announcement_feed_size", 5))

    ui.page_header("Student Academic Portal",
                   ("Sign in with your Student ID and PIN" if settings.get("pin_required") else
                    "Enter your Student ID") + " to see your attendance, quiz results, every evaluation criterion "
                   "of your courses and your weighted standing.")
    ui.last_updated_caption()

    if settings.get("pin_required"):
        sid = pin_login()
    else:
        sid = clean_id(st.text_input("Student ID:", placeholder="e.g. 1111111"))
    if not sid:
        show_feed(annmod.relevant(all_ann, None, limit))
        return

    enrol = find_enrolments(cfg, df_all, sid)
    if not enrol:
        st.error("No record found matching this Student ID. Please make sure your ID is entered correctly.")
        show_feed(annmod.relevant(all_ann, None, limit))
        return

    name = next((n for _, _, n in enrol if n), sid)
    updates = badges.load_updates()

    # Records updated within the last NEW_DAYS days get a "New" badge (no browser cookies needed)
    feed = annmod.relevant(all_ann, [(c, s) for c, s, _ in enrol], limit)
    new_labels, new_groups_by_course = [], {}
    for code, sec, _ in enrol:
        c = cfgmod.course(cfg, code)
        rows = course_rows(df_db, sid, code)
        srows = status_df[(status_df["course_code"] == code) & (status_df["section"] == sec)] if sec \
            else pl.empty_status()
        tables = ui.course_tables(c) if c else {}
        items_ = record_items(code, c, sid, rows, srows, tables, updates)
        new_labels += [label for label, _ in items_]
        new_groups_by_course[code] = {group for _, group in items_}

    st.success(f"Welcome, **{name}**!")
    for code, _sec, _ in enrol:
        cc = cfgmod.course(cfg, code)
        if exmod.grades_from_tables(cc, ui.course_tables(cc) if cc else {}).get(sid) is not None:
            continue                          # exempt from the lab: lab attendance does not count
        a = absence_status(cc, course_rows(df_db, sid, code))
        if a and a["level"] in ("limit", "over"):
            st.warning(f"**{code} attendance:** {absence_message(a)}")
    show_feed(feed, "Announcements for you")

    if new_labels:
        lis = "".join(f"<li>{esc(x)}</li>" for x in new_labels[:12])
        more = f"<li>… and {len(new_labels) - 12} more</li>" if len(new_labels) > 12 else ""
        st.markdown(f'<div class="whatsnew"><b>Updated in the last {badges.NEW_DAYS} days</b><ul>{lis}{more}</ul>'
                    f'</div>', unsafe_allow_html=True)

    codes = [c for c, _, _ in enrol]
    course = st.selectbox("Select Enrolled Course:", codes,
                          format_func=lambda x: f"{x} (updated)" if new_groups_by_course.get(x) else x)
    c = cfgmod.course(cfg, course)
    section = next((s for cc, s, _ in enrol if cc == course), "")
    title = f" — {c['title']}" if c and c.get("title") else ""
    st.markdown(f"### Academic Status: `{course}`{title}")
    if section:
        st.markdown(f'<span class="chip chip-reg">Registered section: {esc(section)}</span>',
                    unsafe_allow_html=True)
    rows = course_rows(df_db, sid, course)
    status_rows = status_df[(status_df["course_code"] == course) & (status_df["section"] == section)] \
        if section else pl.empty_status()
    tables = ui.course_tables(c) if c else {}
    new_groups = new_groups_by_course.get(course, set())
    qscores = pl.student_quiz_scores(rows)

    tab_over, tab_log, tab_class = st.tabs(["Overview", "Weekly Log", "Class Comparison"])
    with tab_over:
        overview_tab(cfg, c, course, sid, section, rows, df_db, stats, tables, new_groups)

    with tab_log:
        st.markdown("#### Weekly Attendance & Quiz Log")
        timeline = pl.build_timeline(rows, status_rows, newest_first=settings.get("newest_first", True))
        if not timeline:
            st.info(f"No weekly attendance or quiz records published for `{course}` yet.")
        else:
            opened, parts = False, []
            for item in timeline:
                if item["type"] == "no_class":
                    parts.append(no_class_card(item, new_groups))
                else:
                    has_fb = any(pd.notna(r.get("feedback")) and str(r.get("feedback")).strip() != ""
                                 for r in item["quizzes"])
                    parts.append(class_week_card(item, section, stats, course, has_fb and not opened, new_groups))
                    opened = opened or has_fb
            st.markdown("".join(parts), unsafe_allow_html=True)

    with tab_class:
        st.markdown("#### How did the class do?")
        min_n = int(settings.get("min_class_for_chart", pl.MIN_CLASS_FOR_CHART))
        quizzes = sorted(q for (cc, q), s in stats.items() if cc == course and s["n"] >= min_n)
        if not quizzes:
            st.info("The class distribution will appear here once enough quizzes have been evaluated.")
        else:
            def _qlabel(q):
                w = stats[(course, q)]["week_no"]
                return f"Quiz {q}" + (f" (Week {w})" if w else "")
            q_sel = st.selectbox("Select quiz:", quizzes, index=len(quizzes) - 1, format_func=_qlabel,
                                 key=f"dist_quiz_{sid}_{course}")
            s = stats[(course, q_sel)]
            mine = qscores.get(q_sel)
            hist = pl.histogram(s["scores"])
            hist["mine"] = hist["start"].eq(pl.bin_index(mine) * 10) if mine is not None else False
            ui.metric_grid([
                ui.metric_card("Your score", f"{fmt_num(mine)} / 100" if mine is not None else "N/A"),
                ui.metric_card("Class average", f"{s['mean']:.1f}"),
                ui.metric_card("Class median", fmt_num(s["median"])),
                ui.metric_card("Students evaluated", str(s["n"])),
            ])
            st.altair_chart(hist_chart(hist), **ui.wide("altair_chart"))
            if mine is not None:
                st.caption("The orange bar is the score range you are in.")
