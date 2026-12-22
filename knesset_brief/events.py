"""Derive the events of one day from the local database.

Rules learned from the real data (Dec 2026):
* LastUpdatedDate is NOT an event signal: staff touch old records in bulk. Bills, motions and
  queries count only if they belong to the current Knesset.
* Roll-call votes are stored with the session's start date at 00:00. Their real date is the
  date of the last timed vote recorded before them (votes are numbered in order).
* Votes carry no reading stage. We infer it from the bill's own documents and say so.
* Several votes on one bill on one day (clauses, reservations) are one event.
"""
import collections, datetime as dt, json
from . import db, sync

FINAL = {118: "התקבלה בקריאה שלישית", 177: "נעצרה", 122: "מוזגה עם הצעת חוק אחרת", 124: "הוסבה להצעה לסדר היום"}
DOC_PROTOCOL, DOC_DECISIONS, DOC_CONCLUSIONS = 23, 106, 85
LAW_URL = "https://main.knesset.gov.il/Activity/Legislation/Laws/Pages/LawBill.aspx?t=lawsuggestionssearch&lawitemid={}"


def _d(s):
    return (s or "")[:10]


def _url(p):
    return (p or "").replace("\\", "/")


def current_knesset(con):
    r = con.execute("SELECT max(json_extract(json,'$.KnessetNum')) k FROM records WHERE entity='KNS_Bill'").fetchone()
    return r["k"]


def vote_dates(con):
    """Real date of every plenum vote: never earlier than any vote recorded before it
    in the same session (votes are numbered in the order they were held)."""
    votes = sorted(db.all_of(con, "KNS_PlenumVote"), key=lambda v: v["Id"])
    latest, out = {}, {}
    for v in votes:
        d = max(_d(v["VoteDateTime"]), latest.get(v["SessionID"], ""))
        latest[v["SessionID"]] = d
        out[v["Id"]] = d
    return out


def bill_docs(con, bill_id):
    return [d for d in db.all_of(con, "KNS_DocumentBill", "json_extract(json,'$.BillID')=?", (bill_id,))]


def initiators(con, bill_id):
    rows = db.all_of(con, "KNS_BillInitiator", "json_extract(json,'$.BillID')=?", (bill_id,))
    rows = sorted([r for r in rows if r.get("IsInitiator")], key=lambda r: r.get("Ordinal") or 99)
    names = sync.people(con, [r["PersonID"] for r in rows])
    return [f'{names[r["PersonID"]]["FirstName"]} {names[r["PersonID"]]["LastName"]}' for r in rows if names.get(r["PersonID"])]


def infer_stage(con, bill, votes, day):
    """Which reading a day's votes on a bill belong to. Returns (stage, how)."""
    subj = " ".join(v.get("VoteSubject") or "" for v in votes)
    docs = bill_docs(con, bill["Id"])
    has = lambda kind: any(kind in (d["GroupTypeDesc"] or "") and _d(d["LastUpdatedDate"]) <= day for d in docs)
    if "סעיף" in subj or "הסתייגות" in subj or has("השנייה והשלישית"):
        return "קריאה שנייה ושלישית", "לפי סוג ההצבעות ומסמכי ההצעה"
    if has("לקריאה הראשונה"):
        return "קריאה ראשונה", "מוסק ממסמכי ההצעה"
    return "קריאה טרומית", "מוסק ממסמכי ההצעה"


def plenum_events(con, day, knesset):
    dates = vote_dates(con)
    todays = [v for v in db.all_of(con, "KNS_PlenumVote") if dates[v["Id"]] == day]
    groups = collections.defaultdict(list)
    for v in todays:
        groups[v["ItemID"] or ("t", v["VoteTitle"])].append(v)
    out = []
    for key, vs in groups.items():
        vs.sort(key=lambda v: v["Id"])
        finals = [v for v in vs if not (v.get("VoteSubject") or "").strip()]
        final = finals[-1] if finals else vs[-1]
        tot = sync.vote_totals(con, final["Id"])
        clause_votes = [v for v in vs if (v.get("VoteSubject") or "").startswith("סעיף")]
        reservations = [v for v in vs if "הסתייגות" in (v.get("VoteSubject") or "")]
        bill = db.get(con, "KNS_Bill", key) if isinstance(key, int) else None
        facts = {"votes_count": len(vs), "reservations": len(reservations), "final_vote_id": final["Id"],
                 "yes": tot["yes"], "no": tot["no"], "abstain": tot["abstain"],
                 "final_vote_recorded_at": final["VoteDateTime"],
                 "clause_results": [{"subject": v["VoteSubject"], **sync.vote_totals(con, v["Id"])} for v in clause_votes]}
        notes = []
        imp_override = None
        if final["VoteDateTime"][:10] != day:
            notes.append("ההצבעה הסופית רשומה במאגר בתאריך פתיחת הישיבה; התאריך כאן נקבע לפי סדר רישום ההצבעות.")
        if bill:
            stage, how = infer_stage(con, bill, vs, day)
            passed = tot["yes"] > tot["no"]
            status = bill["StatusID"]
            if stage == "קריאה שנייה ושלישית" and not finals:
                verb = f"הוצבעו {len(vs)} הסתייגויות וסעיפים בקריאה שנייה ושלישית, ללא הצבעה סופית"
                imp_override = 45
            elif stage == "קריאה שנייה ושלישית" and status == 118 and passed:
                verb = "התקבלה בקריאה שנייה ושלישית"
            else:
                verb = f'{"אושרה" if passed else "נדחתה"} ב{stage}'
            if "מוסק" in how:
                notes.append(f"שלב החקיקה {how}.")
            imp = {"קריאה שנייה ושלישית": 100, "קריאה ראשונה": 70, "קריאה טרומית": 50}[stage]
            imp = imp_override or imp
            out.append(dict(kind="bill_vote", importance=imp, date=day, entity="KNS_Bill", entity_id=bill["Id"],
                            title=f'{verb}: {bill["Name"].strip()}', stage=stage, passed=passed,
                            facts={**facts, "bill_name": bill["Name"].strip(), "private_number": bill.get("PrivateNumber"),
                                   "subtype": bill.get("SubTypeDesc"), "status_id": status,
                                   "initiators": initiators(con, bill["Id"])},
                            notes=notes, sources=[{"label": "עמוד ההצעה באתר הכנסת", "url": LAW_URL.format(bill["Id"])}]
                            + [{"label": d["GroupTypeDesc"], "url": _url(d["FilePath"])} for d in bill_docs(con, bill["Id"])
                               if d["ApplicationDesc"] == "PDF" and "רקע" not in d["GroupTypeDesc"]]))
        else:
            title = (final["VoteTitle"] or "").strip()
            no_conf = bool(final.get("IsNoConfidenceInGov")) or "אי אמון" in title
            # a motion of no confidence needs 61 supporters (Basic Law: The Government, s. 28), not a simple majority
            passed = tot["yes"] >= 61 if no_conf else tot["yes"] > tot["no"]
            out.append(dict(kind="plenum_vote", importance=60 if no_conf else 40, date=day, passed=passed,
                            entity="KNS_PlenumVote", entity_id=final["Id"],
                            title=f'{"אושרה" if passed else "לא אושרה"} במליאה: {title}',
                            facts={**facts, "vote_title": title, "no_confidence": no_conf}, notes=notes
                            + (["הבעת אי אמון מחייבת רוב של 61 חברי כנסת לפחות."] if no_conf else []), sources=[]))
    return out


def committee_events(con, day, knesset):
    out = []
    committees = {c["Id"]: c["Name"] for c in db.all_of(con, "KNS_Committee")}
    sessions = db.all_of(con, "KNS_CommitteeSession", "substr(json_extract(json,'$.StartDate'),1,10)=?", (day,))
    for s in sessions:
        name = committees.get(s["CommitteeID"], "ועדה")
        docs = s.get("KNS_DocumentCommitteeSession", [])
        items = [i["Name"].strip() for i in sorted(s.get("KNS_CmtSessionItem", []), key=lambda i: i.get("Ordinal") or 0)]
        dec = [d for d in docs if d["GroupTypeID"] in (DOC_DECISIONS, DOC_CONCLUSIONS)]
        cancelled = s.get("StatusDesc") == "מבוטלת"
        secret = "חסוי" in (s.get("Note") or "")
        out.append(dict(kind="committee_session", importance=5 if cancelled else (45 if dec else 25), date=day,
                        entity="KNS_CommitteeSession", entity_id=s["Id"],
                        title=f'{name}: {"(בוטלה) " if cancelled else ""}{"; ".join(items) or "ללא סדר יום מפורסם"}',
                        facts={"committee": name, "items": items, "start": s["StartDate"], "cancelled": cancelled,
                               "confidential": secret, "status": s.get("StatusDesc"),
                               "documents": [{"type": d["GroupTypeDesc"], "url": _url(d["FilePath"]), "format": d["ApplicationDesc"]} for d in docs]},
                        notes=[], sources=[{"label": d["GroupTypeDesc"], "url": _url(d["FilePath"])} for d in docs]))
    return out


def published_events(con, day, knesset):
    """Protocols / decisions of EARLIER sessions that were published today."""
    out = []
    committees = {c["Id"]: c["Name"] for c in db.all_of(con, "KNS_Committee")}
    for s in db.all_of(con, "KNS_CommitteeSession", "json_extract(json,'$.KnessetNum')=?", (knesset,)):
        if _d(s["StartDate"]) >= day:
            continue
        for d in s.get("KNS_DocumentCommitteeSession", []):
            if d["GroupTypeID"] in (DOC_PROTOCOL, DOC_DECISIONS, DOC_CONCLUSIONS) and _d(d["LastUpdatedDate"]) == day:
                out.append(dict(kind="published", importance=20, date=day, entity="KNS_DocumentCommitteeSession", entity_id=d["Id"],
                                title=f'{d["GroupTypeDesc"]}: {committees.get(s["CommitteeID"], "ועדה")}, ישיבה מ-{_d(s["StartDate"])}',
                                facts={"committee": committees.get(s["CommitteeID"]), "session_id": s["Id"], "session_date": _d(s["StartDate"]),
                                       "doc_type": d["GroupTypeDesc"], "url": _url(d["FilePath"]), "format": d["ApplicationDesc"],
                                       "items": [i["Name"].strip() for i in s.get("KNS_CmtSessionItem", [])]},
                                notes=[], sources=[{"label": d["GroupTypeDesc"], "url": _url(d["FilePath"])}]))
    return out


MINISTER_POSITIONS = {39, 57, 40, 59, 50, 285079, 285080}  # minister, deputy minister, deputy PM


def stop_reason(con, bill_id, day):
    """Why a private bill was stopped, when the data shows it; otherwise None."""
    inits = [r for r in db.all_of(con, "KNS_BillInitiator") if r["BillID"] == bill_id and r.get("IsInitiator")]
    if not inits:
        return None
    def minister(pid):
        return any(p["PersonID"] == pid and p["PositionID"] in MINISTER_POSITIONS and (p.get("StartDate") or "")[:10] <= day
                   for p in _positions(con))
    if all(minister(r["PersonID"]) for r in inits):
        return ("minister", "יוזמי ההצעה מונו לשרים או לסגני שרים. לפי תקנון הכנסת, שר וסגן שר אינם רשאים להציע הצעות חוק פרטיות, "
                            "והצעה שכל יוזמיה מונו לתפקידים כאלה נמחקת.")
    return None


_POS = {}


def _positions(con):
    if "rows" not in _POS:
        _POS["rows"] = db.all_of(con, "KNS_PersonToPosition")
    return _POS["rows"]


def status_events(con, day, knesset, covered):
    """Status changes we observed ourselves (needs at least two syncs)."""
    out = []
    statuses = {s["Id"]: s["Desc"] for s in db.all_of(con, "KNS_Status")}
    for h in con.execute("SELECT * FROM status_history WHERE prev_status_id IS NOT NULL AND substr(observed_at,1,10)=?", (day,)):
        rec = db.get(con, h["entity"], h["id"])
        if not rec or rec.get("KnessetNum") != knesset or (h["entity"], h["id"]) in covered:
            continue
        new = statuses.get(h["status_id"], h["status_id"])
        reason = stop_reason(con, h["id"], day) if h["status_id"] == 177 else None
        out.append(dict(kind="status_change", reason=reason, importance=80 if h["status_id"] in FINAL else 30, date=day,
                        entity=h["entity"], entity_id=h["id"], title=f'{rec["Name"].strip()}: {new}',
                        facts={"from": statuses.get(h["prev_status_id"]), "to": new, "name": rec["Name"].strip()},
                        notes=["התאריך הוא מועד שבו המערכת זיהתה את השינוי, ולא בהכרח מועד ההחלטה."], sources=[]))
    return out


def plenum_session_events(con, day):
    """A plenum session held on the day whose votes are not in the database yet."""
    if any(d == day for d in vote_dates(con).values()):
        return []
    out = []
    for p in db.all_of(con, "KNS_PlenumSession", "substr(json_extract(json,'$.StartDate'),1,10)=?", (day,)):
        out.append(dict(kind="plenum_session", importance=35, date=day, entity="KNS_PlenumSession", entity_id=p["Id"],
                        title=f'התקיימה ישיבת מליאה בשעה {p["StartDate"][11:16]}',
                        facts={"name": p.get("Name")},
                        notes=["תוצאות ההצבעות בישיבה טרם פורסמו במאגר הכנסת. הן יתווספו כשיתפרסמו."], sources=[]))
    return out


def for_day(con, day):
    k = current_knesset(con)
    ev = plenum_events(con, day, k)
    covered = {(e["entity"], e["entity_id"]) for e in ev}
    ev += plenum_session_events(con, day)
    ev += committee_events(con, day, k) + published_events(con, day, k) + status_events(con, day, k, covered)
    return sorted(ev, key=lambda e: -e["importance"])
