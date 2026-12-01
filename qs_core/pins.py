"""Student PINs for the portal login.

* One PIN per student, whatever the number of courses: PINs are keyed by Student ID only, so a student taking
  MCH2008 and MCH2015 gets a single PIN, and keeps it in later terms. "Generate missing PINs" never creates a
  second PIN for a student who already has one; only "Reset" replaces a PIN (the old one stops working).
* portal_data/student_pins.json (published, read by the portal) holds per student a random salt and
  PBKDF2-SHA256(pepper + PIN) - never the PIN and never a name. The pepper is a secret key (PIN_PEPPER) kept in
  .streamlit/secrets.toml on this computer and in the Streamlit Cloud secrets; without it the hashes cannot be
  checked or brute-forced, even if the file is read.
* The new PINs are written only to local/pins/student_pins_<time>.xlsx (this computer, not published) to hand out.
* The portal asks for the PIN only when settings.pin_required is on (off by default).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime

from . import config as cfgmod
from .common import PIN_EXPORT_DIR, PINS_FILE, clean_id, clean_section, path, read_json, write_json

ITERATIONS = 120_000
PIN_LENGTH = 6
_WEAK = {"000000", "111111", "222222", "333333", "444444", "555555", "666666", "777777", "888888", "999999",
         "123456", "654321", "012345", "543210", "121212", "123123"}


# ----------------------------------------------------------------------------- store
def load() -> dict:
    data = read_json(PINS_FILE, None) or {}
    data.setdefault("version", 1)
    data.setdefault("pepper_check", "")
    data.setdefault("students", {})
    return data


def save(data: dict) -> None:
    os.makedirs(os.path.dirname(path(PINS_FILE)), exist_ok=True)
    write_json(PINS_FILE, data)


def pepper_check(pepper: str) -> str:
    """A fingerprint of the pepper (not the pepper): tells whether the portal uses the same key as this computer."""
    return hmac.new(pepper.encode(), b"bau-course-portal-pin-check", hashlib.sha256).hexdigest()[:16]


def _hash(pin: str, salt_hex: str, pepper: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", f"{pepper}:{pin}".encode(), bytes.fromhex(salt_hex), ITERATIONS).hex()


def new_pin() -> str:
    while True:
        pin = f"{secrets.randbelow(10 ** PIN_LENGTH):0{PIN_LENGTH}d}"
        if pin not in _WEAK:
            return pin


# ----------------------------------------------------------------------------- students
def all_students(cfg: dict) -> dict:
    """{sid: {"Full Name", "Courses": "MCH2008 (901), MCH2015 (902)"}} over every course of the configuration:
    each student once, with all of their courses."""
    from . import dbio
    from . import roster as rmod
    found: dict = {}

    def add(sid, name, code, sec):
        sid = clean_id(sid)
        if not sid:
            return
        s = found.setdefault(sid, {"Full Name": "", "courses": {}})
        if name and not s["Full Name"]:
            s["Full Name"] = str(name).strip()
        if code:
            s["courses"].setdefault(code, clean_section(sec))

    for code, c in cfg["courses"].items():
        for sid, r in rmod.existing_students(c).items():
            add(sid, r.get("Full Name"), code, r.get("Section"))
    ros = dbio.read_roster()
    for r in ros.to_dict("records"):
        if r["course_code"] in cfg["courses"]:
            add(r["student_id"], r["full_name"], r["course_code"], r["section"])
    return {sid: {"Full Name": s["Full Name"],
                  "Courses": ", ".join(f"{k} ({v})" if v else k for k, v in sorted(s["courses"].items()))}
            for sid, s in sorted(found.items())}


def missing(cfg: dict, data: dict | None = None) -> list[str]:
    data = data or load()
    return [sid for sid in all_students(cfg) if sid not in data["students"]]


# ----------------------------------------------------------------------------- create / reset
def generate(cfg: dict, pepper: str, sids: list[str] | None = None, reset: bool = False) -> dict:
    """Create PINs for the given students (default: every student without one). Without reset, a student who
    already has a PIN is skipped, so nobody ever gets two. Returns {"pins": {sid: pin}, "file": export path}."""
    if not pepper:
        raise ValueError("Create the PIN key first (PIN_PEPPER).")
    data = load()
    check = pepper_check(pepper)
    if data["students"] and data["pepper_check"] and data["pepper_check"] != check:
        raise ValueError("The PIN key on this computer is not the one the existing PINs were made with. "
                         "Restore the original PIN_PEPPER in .streamlit/secrets.toml.")
    data["pepper_check"] = check
    people = all_students(cfg)
    targets = sids if sids is not None else [s for s in people if s not in data["students"]]
    pins = {}
    now = datetime.now().isoformat(timespec="seconds")
    for sid in dict.fromkeys(clean_id(s) for s in targets):
        if not sid or (sid in data["students"] and not reset):
            continue
        pin = new_pin()
        salt = secrets.token_hex(16)
        data["students"][sid] = {"salt": salt, "hash": _hash(pin, salt, pepper), "created": now}
        pins[sid] = pin
    if not pins:
        return {"pins": {}, "file": None}
    save(data)
    return {"pins": pins, "file": export(pins, people)}


def export(pins: dict, people: dict) -> str:
    """local/pins/student_pins_<time>.xlsx: Student ID, Full Name, Courses, PIN (one row per student)."""
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    os.makedirs(path(PIN_EXPORT_DIR), exist_ok=True)
    rel = f"{PIN_EXPORT_DIR}/student_pins_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "PINs"
    heads = ["Student ID", "Full Name", "Courses", "PIN"]
    thin = Side(style="thin", color="FF999999")
    for i, h in enumerate(heads, start=1):
        c = ws.cell(1, i, h)
        c.font = Font(bold=True, name="Times New Roman", size=12)
        c.fill = PatternFill("solid", start_color="FFD9E1F2")
        c.border = Border(top=thin, bottom=thin, left=thin, right=thin)
        c.alignment = Alignment(horizontal="center", vertical="center")
    rows = sorted(pins.items(), key=lambda kv: (people.get(kv[0], {}).get("Full Name", ""), kv[0]))
    for r, (sid, pin) in enumerate(rows, start=2):
        for i, v in enumerate([sid, people.get(sid, {}).get("Full Name", ""),
                               people.get(sid, {}).get("Courses", ""), pin], start=1):
            c = ws.cell(r, i, v)
            c.number_format = "@"
            c.font = Font(name="Times New Roman", size=12, bold=(i == 4))
            c.border = Border(top=thin, bottom=thin, left=thin, right=thin)
            c.alignment = Alignment(horizontal="center" if i != 2 else "left", vertical="center")
    for i, w in enumerate([14, 32, 34, 10], start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    wb.save(path(rel))
    return rel


def remove(sids: list[str]) -> int:
    data = load()
    n = 0
    for sid in sids:
        if data["students"].pop(clean_id(sid), None) is not None:
            n += 1
    if n:
        save(data)
    return n


# ----------------------------------------------------------------------------- check
def verify(sid: str, pin: str, pepper: str, data: dict | None = None) -> bool:
    data = data or load()
    rec = data["students"].get(clean_id(sid))
    pin = str(pin or "").strip()
    if not rec or not pepper or not pin.isdigit() or len(pin) != PIN_LENGTH:
        if rec is None:
            _hash("000000", "00" * 16, pepper or "x")      # same work either way: no timing hint
        return False
    return hmac.compare_digest(_hash(pin, rec["salt"], pepper), rec["hash"])


def has_pin(sid: str, data: dict | None = None) -> bool:
    data = data or load()
    return clean_id(sid) in data["students"]
