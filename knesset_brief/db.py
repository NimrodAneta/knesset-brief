"""Local database (SQLite).

Every record pulled from the Knesset API is stored as-is in `records`, with a hash so
we can tell when it really changed. `status_history` keeps every status we have seen per
bill / motion / query, which the API itself does not keep.
"""
import hashlib, json, sqlite3, datetime as dt

SCHEMA = """
CREATE TABLE IF NOT EXISTS records(
  entity TEXT, id INTEGER, json TEXT, hash TEXT,
  first_seen TEXT, last_changed TEXT, PRIMARY KEY(entity, id));
CREATE TABLE IF NOT EXISTS status_history(
  entity TEXT, id INTEGER, status_id INTEGER, observed_at TEXT, prev_status_id INTEGER,
  PRIMARY KEY(entity, id, observed_at));
CREATE TABLE IF NOT EXISTS sync_runs(
  entity TEXT, started_at TEXT, finished_at TEXT, ok INTEGER, n INTEGER, since TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS vote_totals(
  vote_id INTEGER PRIMARY KEY, yes INTEGER, no INTEGER, abstain INTEGER, total INTEGER);
CREATE TABLE IF NOT EXISTS documents(
  url TEXT PRIMARY KEY, kind TEXT, text TEXT, status TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS summaries(
  key TEXT PRIMARY KEY, model TEXT, prompt_version TEXT, json TEXT, created_at TEXT);
"""

STATUS_ENTITIES = {"KNS_Bill", "KNS_Agenda", "KNS_Query"}


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def connect(path="knesset.db"):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def upsert(con, entity, row, seen_at=None):
    """Store one API record. Returns 'new', 'changed' or 'same'."""
    seen_at = seen_at or now()
    body = json.dumps(row, ensure_ascii=False, sort_keys=True)
    h = hashlib.sha1(body.encode()).hexdigest()
    old = con.execute("SELECT hash, json FROM records WHERE entity=? AND id=?", (entity, row["Id"])).fetchone()
    if old and old["hash"] == h:
        return "same"
    if old:
        con.execute("UPDATE records SET json=?, hash=?, last_changed=? WHERE entity=? AND id=?",
                    (body, h, seen_at, entity, row["Id"]))
    else:
        con.execute("INSERT INTO records VALUES(?,?,?,?,?,?)", (entity, row["Id"], body, h, seen_at, seen_at))
    if entity in STATUS_ENTITIES:
        prev = json.loads(old["json"]).get("StatusID") if old else None
        if old is None or prev != row.get("StatusID"):
            con.execute("INSERT OR REPLACE INTO status_history VALUES(?,?,?,?,?)",
                        (entity, row["Id"], row.get("StatusID"), seen_at, prev))
    return "changed" if old else "new"


def get(con, entity, id_):
    r = con.execute("SELECT json FROM records WHERE entity=? AND id=?", (entity, id_)).fetchone()
    return json.loads(r["json"]) if r else None


def all_of(con, entity, where="1=1", args=()):
    return [json.loads(r["json"]) for r in con.execute(f"SELECT json FROM records WHERE entity=? AND {where}", (entity, *args))]
