"""Manual push of the portal database after editing grades_database.xlsx by hand.
(thin wrapper around publish.py; the Excel-open check and the pre-push summary are built in)"""
import sys
from datetime import datetime

from publish import run
from qs_core.common import DB_FILE, META_FILE, touch_meta

note = input("📝 Commit note (press Enter for an automatic timestamp): ").strip()
stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
touch_meta()
sys.exit(run([DB_FILE, META_FILE], f"Manual DB update: {note} ({stamp})" if note else f"Manual update: grades_database ({stamp})"))
