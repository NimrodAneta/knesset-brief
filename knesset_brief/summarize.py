"""Collect the sources for an event, ask the model for a summary, and check every quote.

Needs ANTHROPIC_API_KEY. Without it the brief still builds from official data only, and says so.
"""
import base64, json, os, re, tempfile
from . import db, docs, protocol
from .prompts import RULES, BILL_TASK, SHORT_TASK, PRELIM_TASK, DECISION_TASK, PROTOCOL_TASK, PROMPT_VERSION

MODEL = os.environ.get("BRIEF_MODEL", "claude-sonnet-5-5")
MAX_WORDS = 30000


def available():
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def _norm(t):
    t = re.sub(r"[׳’'`]", "'", t)
    t = re.sub(r'[״“”"״]', '"', t)
    t = re.sub(r"[–—־]", "-", t)
    return re.sub(r"\s+", " ", t).strip()


def quote_ok(q, sources):
    if not q or not q.get("text"):
        return False
    src = sources.get(q.get("source"), "")
    return _norm(q["text"]) in _norm(src)


def _cut(text, words=MAX_WORDS):
    w = text.split()
    return text if len(w) <= words else " ".join(w[:words]) + "\n[...המסמך קוצר...]"


def legal_advisor_turns(path_or_bytes_text):
    """From a protocol's full text, the names listed under 'ייעוץ משפטי:'."""
    m = re.search(r"ייעוץ משפטי:[ \t]*\n(.*?)\n[ \t]*\n", path_or_bytes_text, re.S)
    return [n.strip() for n in m.group(1).split("\n") if n.strip()] if m else []


def bill_sources(con, ev, as_of=None):
    """S1: bill text with explanatory notes; S2: latest version; S3..: committee protocols (legal advisors + summary of debate)."""
    out, labels = {}, {}
    day = as_of or ev["date"]  # by default only what was published by the day of the event
    bdocs = sorted([d for d in db.all_of(con, "KNS_DocumentBill", "json_extract(json,'$.BillID')=?", (ev["entity_id"],))
                    if d["LastUpdatedDate"][:10] <= ev["date"]], key=lambda d: d["LastUpdatedDate"])  # bill text: as on the event day
    prelim = [d for d in bdocs if "לדיון מוקדם" in d["GroupTypeDesc"] and d["ApplicationDesc"] == "DOC"] or \
             [d for d in bdocs if "לקריאה הראשונה" in d["GroupTypeDesc"]]
    if prelim:
        st, t = docs.get_text(con, prelim[0]["FilePath"])
        if st == "ok":
            out["S1"], labels["S1"] = _cut(t, 4000), f'הצעת החוק כפי שהונחה, כולל דברי ההסבר ({prelim[0]["FilePath"]})'
    latest = [d for d in bdocs if "השנייה והשלישית" in d["GroupTypeDesc"] or "לקריאה הראשונה" in d["GroupTypeDesc"]]
    if latest:
        st, t = docs.get_text(con, latest[-1]["FilePath"])
        if st == "ok":
            out["S2"], labels["S2"] = _cut(t, 3000), f'{latest[-1]["GroupTypeDesc"]} ({latest[-1]["FilePath"]})'
    # committee sessions that had this bill on the agenda, newest first, with a protocol
    sess = [s for s in db.all_of(con, "KNS_CommitteeSession")
            if any(i.get("ItemID") == ev["entity_id"] for i in s.get("KNS_CmtSessionItem", []))]
    n = 3
    for s in sorted(sess, key=lambda s: s["StartDate"], reverse=True):
        if s["StartDate"][:10] > ev["date"]:
            continue  # sessions after the event belong to a later stage
        for d in s.get("KNS_DocumentCommitteeSession", []):
            if d["GroupTypeID"] != 23 or n > 5 or d["LastUpdatedDate"][:10] > day:
                continue
            st, t = docs.get_text(con, d["FilePath"])
            if st != "ok":
                continue
            advisors = legal_advisor_turns(t)
            with tempfile.NamedTemporaryFile(suffix=".docx") as f:
                f.write(docs._download(d["FilePath"])); f.flush()
                turns = protocol.turns(f.name)
            lasts = {a.replace('ד"ר', "").replace("עו\"ד", "").split()[-1] for a in advisors if a.split()}
            is_adv = lambda sp: any(l in sp.split() for l in lasts) and "(" not in sp
            adv = "\n\n".join(f'{x["speaker"]}: {x["text"]}' for x in turns if is_adv(x["speaker"]))
            body = f"[דברי הייעוץ המשפטי לוועדה: {', '.join(advisors)}]\n{_cut(adv, 9000)}" if adv else _cut(t, 9000)
            late = d["LastUpdatedDate"][:10] > ev["date"]
            out[f"S{n}"], labels[f"S{n}"] = body, (f'פרוטוקול {s.get("Number") or ""} מ-{s["StartDate"][:10]}'
                                                  + (f', פורסם {d["LastUpdatedDate"][:10]}, אחרי האירוע' if late else "") + f' ({d["FilePath"]})')
            n += 1
    return out, labels


def _call(system, user_blocks):
    import anthropic
    client = anthropic.Anthropic()
    # streamed, so a long Hebrew analysis is not cut off by a request timeout
    with client.messages.stream(model=MODEL, max_tokens=20000, system=system,
                                messages=[{"role": "user", "content": user_blocks}]) as st:
        msg = st.get_final_message()
    if msg.stop_reason == "max_tokens":
        raise ValueError(f"output cut off at {msg.usage.output_tokens} tokens")
    text = "".join(b.text for b in msg.content if b.type == "text")
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON in the answer: " + text[:200].replace("\n", " "))
    try:
        return json.loads(text[start:end + 1]), msg.usage
    except json.JSONDecodeError as e:
        raise ValueError(f"invalid JSON ({e.msg} at {e.pos}, stop={msg.stop_reason})")


_META = re.compile(r"\bS\d+\b|במקורות|המקורות|קוצר|קטוע|נקטע|המקורות שסופקו|במקורות שסופקו|לא ניתן (היה )?לקבוע|(אינו|אינה|אינם|לא) (מופיע|מופיעה|מופיעים|מצוין|מצוינת|צוין|צוינה) במקורות")


def clean(obj):
    """Remove text about the summarizing work itself: source ids, 'not in the sources' sentences; keep at most 2 short unknowns."""
    def sentences(t):
        parts = re.split(r"(?<=[.!?])\s+", t)
        return " ".join(x for x in parts if not _META.search(x)).strip()

    def walk(x, key=None):
        if isinstance(x, dict):
            return {k: (v if k in ("source", "quote", "quotes", "_meta") else walk(v, k)) for k, v in x.items()}
        if isinstance(x, list):
            if key == "missing":
                return [m for m in (str(i).strip() for i in x) if m and not _META.search(m) and not re.search(r"מבוסס|הניתוח|הסיכום", m) and len(m.split()) <= 16][:2]
            return [walk(i, key) for i in x]
        if isinstance(x, str):
            return sentences(x)
        return x
    return walk(obj)


def _sources_block(sources, labels):
    return "\n\n".join(f"<source id=\"{k}\" title=\"{labels[k]}\">\n{v}\n</source>" for k, v in sources.items())


def _validate(obj, sources):
    """Drop every claim whose quote is not found in its source; return (obj, dropped)."""
    dropped = []

    def walk(x):
        if isinstance(x, dict):
            if "quote" in x and isinstance(x["quote"], dict):
                if not quote_ok(x["quote"], sources):
                    dropped.append(x)
                    return None
            if "quotes" in x and isinstance(x["quotes"], list):
                x["quotes"] = [q for q in x["quotes"] if quote_ok(q, sources) or dropped.append(q)]
            return {k: walk(v) for k, v in x.items()}
        if isinstance(x, list):
            return [y for y in (walk(i) for i in x) if y is not None]
        return x
    return walk(obj), dropped


def summarize(con, ev, cache=True):
    key = f'{ev["kind"]}:{ev["entity_id"]}:{ev["date"]}:{PROMPT_VERSION}'
    r = con.execute("SELECT json FROM summaries WHERE key=?", (key,)).fetchone()
    if r and cache:
        return json.loads(r["json"])
    facts = json.dumps({k: ev[k] for k in ("title", "date", "kind")} | ev["facts"], ensure_ascii=False, indent=1)
    if ev["kind"] == "bill_vote":
        sources, labels = bill_sources(con, ev)
        task = BILL_TASK if ev.get("stage") != "קריאה טרומית" else PRELIM_TASK
        blocks = [{"type": "text", "text": f"{task}\n\nנתונים רשמיים מהמאגר:\n{facts}\n\n{_sources_block(sources, labels)}"}]
    elif ev["kind"] == "committee_session" and any(d["type"] == "החלטות ועדה" for d in ev["facts"]["documents"]):
        urls = [d["url"] for d in ev["facts"]["documents"] if d["type"] == "החלטות ועדה"]
        imgs = [i for u in urls for i in docs.pdf_page_images(u)][:12]  # every decision document of the session
        sources, labels = {}, {}
        blocks = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(i).decode()}} for i in imgs]
        blocks.append({"type": "text", "text": f"{DECISION_TASK}\n\nנתונים רשמיים:\n{facts}"})
    elif ev["kind"] == "published" and ev["facts"]["doc_type"] == "פרוטוקול ועדה":
        st, t = docs.get_text(con, ev["facts"]["url"])
        if st != "ok":
            return {"error": "לא ניתן היה לקרוא את המסמך", "status": st}
        sources, labels = {"S1": _cut(t)}, {"S1": ev["facts"]["url"]}
        blocks = [{"type": "text", "text": f"{PROTOCOL_TASK}\n\nנתונים רשמיים:\n{facts}\n\n{_sources_block(sources, labels)}"}]
    else:
        return None  # official data is enough; no AI text for this event
    con.execute("CREATE TABLE IF NOT EXISTS summary_failures(key TEXT PRIMARY KEY, attempts INT, error TEXT, at TEXT)")
    f = con.execute("SELECT attempts FROM summary_failures WHERE key=?", (key,)).fetchone()
    if f and f[0] >= 2:
        return None
    try:
        out, usage = _call(RULES, blocks)
    except Exception as e:
        con.execute("INSERT INTO summary_failures VALUES(?,1,?,?) ON CONFLICT(key) DO UPDATE SET attempts=attempts+1, error=excluded.error, at=excluded.at",
                    (key, f"{type(e).__name__}: {e}"[:500], db.now()))
        con.commit()
        raise
    out, dropped = _validate(out, sources) if sources else (out, [])
    out = clean(out)
    out["_meta"] = {"model": MODEL, "prompt_version": PROMPT_VERSION, "sources": labels, "dropped_claims": len(dropped),
                    "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens}
    con.execute("INSERT OR REPLACE INTO summaries VALUES(?,?,?,?,?)", (key, MODEL, PROMPT_VERSION, json.dumps(out, ensure_ascii=False), db.now()))
    con.commit()
    return out
