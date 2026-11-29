"""Publish the homework workbook(s) and the portal configuration (thin wrapper around publish.py)."""
import sys

from publish import run
from qs_core import config as cfgmod
from qs_core.common import CONFIG_FILE

cfg = cfgmod.load()
files = [c["workbook"] for course in cfg["courses"].values() for c in course["components"]
         if c["type"] == "items" and "hw" in (c["key"] + c.get("column_prefix", "")).lower()]
sys.exit(run(files + [CONFIG_FILE], "Update homework records"))
