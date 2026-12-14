"""Command line: python run.py sync [--since ISO] | python run.py brief YYYY-MM-DD"""
import argparse
from knesset_brief import db, sync

ap = argparse.ArgumentParser()
ap.add_argument("cmd", choices=["sync", "events", "brief", "site", "topics", "summarize", "news"])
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
elif a.cmd == "site":
    from knesset_brief import site
    print(site.build(con, a.day or "site"))
elif a.cmd == "summarize":
    # AI summaries for the events of the last N days (cached: each event is summarized once)
    import datetime as dt
    from knesset_brief import events, summarize
    if not summarize.available():
        print("summarize: no API key, skipped")
    else:
        n = int(a.day or 3)
        for k in range(n, -1, -1):
            day = (dt.date.today() - dt.timedelta(days=k)).isoformat()
            for ev in events.for_day(con, day):
                try:
                    if summarize.summarize(con, ev):
                        print("summarized", day, ev["title"][:60])
                except Exception as e:  # spend limit, network: the next run retries
                    print("summary failed", day, ev["title"][:60], type(e).__name__, str(e)[:200])
elif a.cmd == "topics":
    from knesset_brief import topics
    topics.classify(con)
elif a.cmd == "news":
    from knesset_brief import news, summarize
    news.fetch(con)
    if summarize.available():
        news.extract(con)
        if news.needs_grouping(con):  # grouping is the costly step: only after new actions, or a failed attempt
            news.cluster(con)
        news.match(con)
        gap = news.coverage(con)
        print(f"news: coverage check: {len(gap)} reported Knesset actions without official data"
              + (f", {sum(1 for g in gap if g['age'] >= 3)} of them 3+ days old" if gap else ""))
    else:
        print("news: no API key, extraction skipped")
