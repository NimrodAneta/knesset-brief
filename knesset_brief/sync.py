"""Pull records from the Knesset OData V4 API into the local database.

Incremental: each entity remembers the time of its last successful pull, and the next pull
asks only for records whose LastUpdatedDate is later (minus a safety overlap). A failed pull
does not move that point forward, so the next run fills the gap.
"""
import collections, datetime as dt
from . import db
from .odata import fetch

OVERLAP = dt.timedelta(hours=6)


def current_knesset(con=None, log=print):
    try:
        rows = fetch("KNS_KnessetDates", filter="IsCurrent eq true")
        return rows[0]["KnessetNum"]
    except Exception as e:
        # Do not let one blocked lookup kill the whole run: the Knesset number
        # is already in the database from previous successful syncs, and the
        # per-entity pulls below each fail (and retry next run) on their own,
        # while the rest of the site can still build and publish.
        if con is not None:
            r = con.execute(
                "SELECT max(json_extract(json, '$.KnessetNum')) FROM records "
                "WHERE entity IN ('KNS_Committee', 'KNS_Bill', 'KNS_PersonToPosition')"
            ).fetchone()
            if r and r[0]:
                log(f"current Knesset lookup failed ({e}); using {r[0]} from the database")
                return int(r[0])
        raise


def _odt(s):
    return s if s.endswith("Z") or "+" in s[10:] else s + "Z"


def plan(knesset, since):
    """What to pull. `since` is an ISO time; LastUpdatedDate filters use it."""
    lu = f"LastUpdatedDate ge {_odt(since)}"
    k = f"KnessetNum eq {knesset}"
    return [
        ("KNS_Status", {}),
        ("KNS_Bill", {"filter": f"{k} and {lu}"}),
        ("KNS_PlenumSession", {"filter": f"{k} and {lu}"}),
        ("KNS_PlenumVote", {"filter": lu}),
        ("KNS_CommitteeSession", {"filter": f"{k} and {lu}",
                                  "expand": "KNS_CmtSessionItem,KNS_DocumentCommitteeSession"}),
        ("KNS_DocumentCommitteeSession", {"filter": lu}),
        ("KNS_DocumentBill", {"filter": lu}),
        ("KNS_Committee", {"filter": k}),
        ("KNS_Agenda", {"filter": f"{k} and {lu}"}),
        ("KNS_Query", {"filter": f"{k} and {lu}"}),
        ("KNS_BillInitiator", {"filter": lu}),
        ("KNS_PersonToPosition", {"filter": k}),  # small table: who is a minister, read whole each run
    ]


def last_ok(con, entity):
    r = con.execute("SELECT max(started_at) s FROM sync_runs WHERE entity=? AND ok=1", (entity,)).fetchone()
    return r["s"]


def run(con, since=None, log=print):
    knesset = current_knesset(con, log)
    started = db.now()
    totals = {}
    for entity, params in plan(knesset, "X"):
        base = since or last_ok(con, entity)
        if base is None:
            base = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).isoformat(timespec="seconds")
        elif not since:
            base = (dt.datetime.fromisoformat(base) - OVERLAP).isoformat(timespec="seconds")
        params = dict(plan(knesset, base))[entity]
        try:
            rows = fetch(entity, **params)
            c = collections.Counter(db.upsert(con, entity, r, started) for r in rows)
            con.execute("INSERT INTO sync_runs VALUES(?,?,?,?,?,?,?)", (entity, started, db.now(), 1, len(rows), base, None))
            totals[entity] = dict(c)
        except Exception as e:  # keep going with other entities; this one retries next run
            con.execute("INSERT INTO sync_runs VALUES(?,?,?,?,?,?,?)", (entity, started, db.now(), 0, 0, base, repr(e)[:500]))
            totals[entity] = {"error": repr(e)[:200]}
        con.commit()
        log(f"{entity}: {totals[entity]}")
    initiators_of_changed(con, log)
    return knesset, totals


def initiators_of_changed(con, log=print):
    """Initiators of bills whose status changed lately, so a stop can be explained."""
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).isoformat()
    ids = [r[0] for r in con.execute("SELECT DISTINCT id FROM status_history WHERE entity='KNS_Bill' AND prev_status_id IS NOT NULL AND observed_at>=?", (since,))]
    have = {r["BillID"] for r in db.all_of(con, "KNS_BillInitiator")}
    missing = [i for i in ids if i not in have]
    for n in range(0, len(missing), 40):
        chunk = ",".join(str(i) for i in missing[n:n + 40])
        try:
            for r in fetch("KNS_BillInitiator", filter=f"BillID in ({chunk})"):
                db.upsert(con, "KNS_BillInitiator", r)
        except Exception as e:
            log(f"initiators: {type(e).__name__}")
            return
    con.commit()
    if missing:
        log(f"initiators: fetched for {len(missing)} bills")


def people(con, ids):
    """Fetch MK names on demand (cached in records)."""
    missing = [i for i in set(ids) if not db.get(con, "KNS_Person", i)]
    for i in range(0, len(missing), 40):
        chunk = ",".join(map(str, missing[i:i + 40]))
        for r in fetch("KNS_Person", filter=f"Id in ({chunk})"):
            db.upsert(con, "KNS_Person", r)
    con.commit()
    return {i: db.get(con, "KNS_Person", i) for i in ids}


def vote_totals(con, vote_id):
    r = con.execute("SELECT * FROM vote_totals WHERE vote_id=?", (vote_id,)).fetchone()
    if r:
        return dict(r)
    res = fetch("KNS_PlenumVoteResult", filter=f"VoteID eq {vote_id}")
    c = collections.Counter(x["ResultDesc"] for x in res)
    row = (vote_id, c.get("בעד", 0), c.get("נגד", 0), c.get("נמנע", 0), len(res))
    con.execute("INSERT OR REPLACE INTO vote_totals VALUES(?,?,?,?,?)", row)
    con.commit()
    return dict(zip(["vote_id", "yes", "no", "abstain", "total"], row))
