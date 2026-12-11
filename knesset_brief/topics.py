"""Topic of each bill: one main topic out of a fixed list, chosen by the model from the bill's name
and explanatory notes. Stored in table `topics`; a bill without a row is 'לא סווג'."""
import json, os, re
from . import db, docs

TOPICS = ["משפט וחוקה", "ביטחון וחוץ", "כלכלה ומסים", "עבודה ורווחה", "בריאות", "חינוך, תרבות וספורט",
          "דת ומדינה", "דיור, תכנון ותחבורה", "סביבה ואנרגיה", "תקשורת וטכנולוגיה", "שלטון מקומי ופנים", "הכנסת והממשלה"]
UNSET = "לא סווג"
MODEL = os.environ.get("TOPIC_MODEL", "claude-haiku-5-5")


def _table(con):
    con.execute("CREATE TABLE IF NOT EXISTS topics(bill_id INTEGER PRIMARY KEY, topic TEXT, model TEXT, created_at TEXT)")


def topic_of(con, bill_id):
    _table(con)
    r = con.execute("SELECT topic FROM topics WHERE bill_id=?", (bill_id,)).fetchone()
    return r["topic"] if r else UNSET


def classify(con, limit=1000, log=print):
    """Classify bills that have no topic yet. Needs ANTHROPIC_API_KEY. Sends bills in batches of 25."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        log("topics: no API key, skipped"); return 0
    import anthropic
    _table(con)
    done = {r["bill_id"] for r in con.execute("SELECT bill_id FROM topics")}
    knesset = con.execute("SELECT max(json_extract(json,'$.KnessetNum')) k FROM records WHERE entity='KNS_Bill'").fetchone()["k"]
    todo = [b for b in db.all_of(con, "KNS_Bill", "json_extract(json,'$.KnessetNum')=?", (knesset,)) if b["Id"] not in done][:limit]
    client, n = anthropic.Anthropic(), 0
    for i in range(0, len(todo), 25):
        batch = todo[i:i + 25]
        lines = []
        for b in batch:
            notes = ""
            d = [x for x in db.all_of(con, "KNS_DocumentBill", "json_extract(json,'$.BillID')=?", (b["Id"],))
                 if "לדיון מוקדם" in (x["GroupTypeDesc"] or "") and x["ApplicationDesc"] == "DOC"]
            if d:
                st, t = docs.get_text(con, d[0]["FilePath"])
                notes = " ".join(docs.explanatory_notes(t).split()[:80]) if st == "ok" else ""
            lines.append(f'{b["Id"]}: {b["Name"].strip()} | {notes}')
        prompt = ("סווג כל הצעת חוק לנושא העיקרי שלה, אחד בלבד, מתוך הרשימה הזו:\n" + "\n".join(TOPICS) +
                  "\n\nהחזר JSON בלבד: {\"<id>\": \"<נושא מהרשימה>\"}\n\n" + "\n".join(lines))
        try:
            msg = client.messages.create(model=MODEL, max_tokens=4000, messages=[{"role": "user", "content": prompt}])
            text = "".join(x.text for x in msg.content if x.type == "text")
            m = re.search(r"\{.*\}", text, re.S)
            if not m:
                raise ValueError(f"no JSON (stop={msg.stop_reason}): " + text[:150].replace("\n", " "))
            out = json.loads(m.group(0))
        except Exception as e:  # one bad batch must not stop the rest
            log(f"topics: batch {i // 25 + 1} failed: {type(e).__name__}: {str(e)[:200]}")
            continue
        for b in batch:
            t = out.get(str(b["Id"]))
            if t in TOPICS:
                con.execute("INSERT OR REPLACE INTO topics VALUES(?,?,?,?)", (b["Id"], t, MODEL, db.now())); n += 1
        con.commit()
    log(f"topics: classified {n}")
    return n
