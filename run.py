"""Command line: python run.py sync [--since ISO] | python run.py brief YYYY-MM-DD"""
import argparse
from knesset_brief import db, sync

ap = argparse.ArgumentParser()
ap.add_argument("cmd", choices=["sync", "events", "brief"])
ap.add_argument("day", nargs="?")
ap.add_argument("--since")
ap.add_argument("--db", default="knesset.db")
ap.add_argument("--no-ai", action="store_true")
a = ap.parse_args()
con = db.connect(a.db)
if a.cmd == "sync":
    sync.run(con, a.since)
elif a.cmd == "events":
    from knesset_brief import events
    for e in events.for_day(con, a.day):
        print(e["importance"], e["kind"], "|", e["title"])
elif a.cmd == "brief":
    from knesset_brief import brief
    print(brief.build(con, a.day, use_ai=not a.no_ai))
