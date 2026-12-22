"""Build the whole website (static HTML) from the local database.

Pages:
  index.html                 the latest day with activity
  day/YYYY-MM-DD.html        one daily brief per day
  archive.html               list of days
  active.html                active bills of the current Knesset, by stage
  bill/<id>.html             one page per bill of the current Knesset
  search.json                index for the search box
"""
import collections, datetime as dt, json, os, shutil
from jinja2 import Environment, FileSystemLoader, select_autoescape
from . import db, events as E
from .brief import heb_date, fallback_card
from .topics import TOPICS, topic_of

HERE = os.path.dirname(__file__)

# Bill status -> stage group shown in "active bills"
STAGE_GROUPS = [
    ("preliminary", "ממתינות לקריאה טרומית", {104, 150},
     "הצעות פרטיות שהונחו ועוד לא הועלו להצבעה טרומית."),
    ("committee", "אושרו בטרומית, ממתינות לוועדה", {106, 142},
     "המליאה אישרה בקריאה טרומית, וועדת הכנסת קובעת איזו ועדה תטפל בהצעה."),
    ("first", "בהכנה לקריאה ראשונה", {101, 108, 109, 167, 111, 141},
     "הוועדה מכינה את הנוסח, או שההצעה מוכנה להצבעה בקריאה ראשונה."),
    ("second", "בהכנה לקריאה שנייה ושלישית", {113, 178, 179, 114, 130, 115, 117, 131},
     "הוועדה דנה בסעיפים ובהסתייגויות, או שההצעה מוכנה להצבעה האחרונה."),
    ("continuity", "דין רציפות", {110, 120, 175, 176, 181, 182},
     "הצעות מהכנסת הקודמת שמבקשים להמשיך בהן מהשלב שבו נעצרו."),
    ("other", "בהליך אחר", {126, 140, 143, 158, 161, 162, 165, 169},
     "פיצול, מיזוג או הסרה מסדר היום."),
]
LEVELS = {104: 0, 150: 0, 106: 1, 142: 1, 101: 1, 108: 1, 109: 1, 167: 1, 111: 2, 141: 2,
          113: 3, 178: 3, 179: 3, 114: 4, 130: 4, 115: 4, 117: 4, 131: 4, 118: 5}
FINAL = {118: "התקבלה בקריאה שלישית", 177: "נעצרה", 122: "מוזגה", 124: "הוסבה להצעה לסדר"}

# Sidebar on the daily page: event stage -> short explanation
DAY_STAGES = [
    ("קריאה טרומית", "ההצבעה הראשונה על הצעה פרטית: האם להעביר אותה לוועדה."),
    ("קריאה ראשונה", "הצבעה על הצעה שהוכנה בוועדה, או על הצעה ממשלתית. אם היא מאושרת, היא חוזרת לוועדה."),
    ("קריאה שנייה ושלישית", "הצבעה על הסעיפים ואחר כך על החוק כולו. אחריה ההצעה הופכת לחוק."),
    ("ועדות", "הוועדות דנות בהצעות לפני כל קריאה, מכינות את הנוסח ומפקחות על הממשלה."),
    ("פרוטוקולים שפורסמו", "תיעוד של דיונים קודמים בוועדות. מתפרסם ימים עד שבועות אחרי הדיון."),
]
GOV_STAGES = [
    ("לפי דיווחים", "פעולות ממשלה שדווחו בתקשורת ועומדות בכללי האימות. זה פתרון ביניים עד שיהיה מקור רשמי."),
    ("החלטות ממשלה", "החלטות שהממשלה מקבלת בישיבותיה, כמו תוכניות, מינויים והקצאת תקציבים."),
    ("תזכירי חוק", "טיוטות של הצעות חוק ממשלתיות, שמתפרסמות להערות הציבור לפני שהן מגיעות לכנסת."),
    ("ועדת השרים לחקיקה", "קובעת את עמדת הממשלה על הצעות חוק, ובהן הצעות פרטיות לפני קריאה טרומית."),
]
GLOSSARY = {
    "קריאה טרומית": "השלב הראשון של הצעה פרטית. המליאה מחליטה אם להעביר את ההצעה לוועדה כדי להכין אותה לקריאה ראשונה. הצעות ממשלתיות לא עוברות שלב זה.",
    "קריאה ראשונה": "המליאה מצביעה על הצעה שהוכנה בוועדה (או על הצעה ממשלתית). אם היא מאושרת, היא חוזרת לוועדה להכנה לקריאה שנייה ושלישית.",
    "קריאה שנייה ושלישית": "בקריאה השנייה מצביעים על כל סעיף ועל ההסתייגויות, ובשלישית על החוק כולו. אחרי הקריאה השלישית ההצעה הופכת לחוק.",
    "הצעה פרטית": "הצעה של חבר כנסת או קבוצת חברי כנסת. לפני הקריאה הטרומית ועדת השרים לחקיקה קובעת את עמדת הממשלה עליה. אחרי שהיא עוברת בטרומית היא נדונה בוועדה הרלוונטית, עוברת קריאה ראשונה, חוזרת לוועדה ומגיעה לקריאה שנייה ושלישית.",
    "הצעה ממשלתית": "הצעה שהממשלה מגישה, בדרך כלל אחרי שתזכיר חוק פורסם להערות הציבור. היא מתחילה ישר בקריאה ראשונה.",
    "הצעת ועדה": "ועדות מסוימות בכנסת רשאיות ליזום חוקים בנושאים שהוגדרו להן, כמו בחירות וחוקי יסוד. ההצעה מתחילה בקריאה ראשונה.",
    "לפי דיווחים": "הפריט לא נלקח ממקור רשמי, אלא ממה שדווח באתרי חדשות. בכנסת הוא מוצג רק עד שהכנסת מפרסמת את המידע הרשמי, ואז הוא מוחלף בו. הוא מוצג רק אם שני כלי תקשורת מקבוצות שונות דיווחו עליו, או אם כלי אחד דיווח על מעשה רשמי של הגוף עצמו. מוצגת רק הפעולה, בלי פרשנות, עם קישורים לכל הכתבות.",
    "מקור אחד": "דווח בכלי תקשורת אחד בלבד, על מעשה רשמי של הגוף עצמו: הודעה שלו, החלטה שפורסמה או צו שנחתם. ידיעות שנשענות על גורמים אנונימיים, הדלפות או הערכות לא מוצגות על סמך מקור אחד.",
    "התקבלה בקריאה שלישית": "הכנסת אישרה את ההצעה סופית, בקריאה השלישית. היא הופכת לחוק ומתפרסמת ברשומות.",
    "נעצרה": "ההליך של ההצעה נעצר, למשל כי המציעים משכו אותה, כי היא לא התקדמה בזמן, או כי הכנסת הקודמת התפזרה בלי שהוחל עליה דין רציפות.",
    "מוזגה": "ההצעה צורפה להצעת חוק אחרת באותו נושא, וההליך ממשיך במסגרת ההצעה המאוחדת.",
    "הוסבה להצעה לסדר": "ההצעה הפכה מהצעת חוק להצעה לסדר היום: דיון במליאה או בוועדה, בלי חקיקה.",
    "בהליך אחר": "ההצעה נמצאת בשלב שאינו אחד משלבי החקיקה הרגילים, למשל בבירור טכני או בהמתנה להחלטה.",
    "מליאה": "ישיבה של כל חברי הכנסת. במליאה מתקיימות ההצבעות על הצעות חוק בכל הקריאות, ועל החלטות כמו הבעת אמון בממשלה.",
    "הסתייגות": "הצעה לשנות את נוסח החוק שנדחתה בוועדה. מי שהגיש אותה רשאי להעלות אותה להצבעה במליאה בקריאה השנייה.",
    "דין רציפות": "החלטה שמאפשרת להמשיך בכנסת חדשה הצעה שעברה קריאה ראשונה בכנסת הקודמת, מהשלב שבו נעצרה.",
    "חוק יסוד": "חוק שעוסק בנושאים חוקתיים, כמו מבנה הרשויות וזכויות יסוד. חלק מחוקי היסוד מחייבים רוב מיוחד כדי לשנות אותם.",
}


from .summarize import clean


def _israel_now():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("Asia/Jerusalem"))
    except Exception:
        return dt.datetime.now()


def latest_summary(con, ev):
    r = con.execute("SELECT json FROM summaries WHERE key LIKE ? ORDER BY created_at DESC LIMIT 1",
                    (f'{ev["kind"]}:{ev["entity_id"]}:{ev["date"]}:%',)).fetchone()
    return clean(json.loads(r["json"])) if r else None


def stage_group(status_id):
    for key, name, ids, _ in STAGE_GROUPS:
        if status_id in ids:
            return key, name
    if status_id in FINAL:
        return "final", FINAL[status_id]
    return "other", "בהליך אחר"


def card_for(con, ev):
    s = latest_summary(con, ev)
    title, summary = fallback_card(ev)
    ai = bool(s and s.get("card"))
    if ai:
        title, summary = s["card"]["title"], s["card"]["summary"]
    f = ev["facts"]
    if ev["kind"] == "bill_vote":
        stage = ev.get("stage", "")
        if stage == "קריאה שנייה ושלישית" and ev.get("passed") and f.get("status_id") == 118:
            result = f'התקבלה · {f["yes"]} בעד, {f["no"]} נגד'
        else:
            result = f'{"אושרה" if ev.get("passed") else "נדחתה"} · {f["yes"]} בעד, {f["no"]} נגד'
        kind = f'הצעה {f["subtype"]}' if f.get("subtype") else ""
        group = stage
        topic = topic_of(con, ev["entity_id"])
        link = f'bill/{ev["entity_id"]}.html'
    elif ev["kind"] == "plenum_session":
        stage, result, kind, group, topic, link = "מליאה", "", "", "מליאה", "", ""
        summary = "הישיבה רשומה במאגר הכנסת, אבל ההצבעות שהתקיימו בה עוד לא פורסמו."
    elif ev["kind"] == "published":
        stage, result, kind, group, topic, link = f["doc_type"], "", "", "פרוטוקולים שפורסמו", "", f["url"]
    elif ev["kind"] == "status_change":
        bill = db.get(con, ev["entity"], ev["entity_id"]) or {}
        sid = bill.get("StatusID")
        key, stage = stage_group(sid)
        group = "קריאה שנייה ושלישית" if key == "final" else stage
        result = "התקבלה סופית" if sid == 118 else ""
        kind = f'הצעה {bill.get("SubTypeDesc")}' if bill.get("SubTypeDesc") else ""
        topic = topic_of(con, ev["entity_id"])
        link = f'bill/{ev["entity_id"]}.html'
        if not ai:
            title = f'{f["name"]}: {f["to"]}'
            summary = f'מצב ההצעה במאגר הכנסת עודכן מ"{f["from"]}" ל"{f["to"]}".'
            if ev.get("reason"):
                summary += " " + ev["reason"][1]
            elif sid in (118,) or key in ("first", "second", "preliminary"):
                summary += " פרטי ההצבעה יתווספו כשהכנסת תפרסם אותם."
    else:
        stage, result, kind, group, topic, link = "הצבעה במליאה", f'{"אושרה" if ev.get("passed") else "לא אושרה"} · {f["yes"]} בעד, {f["no"]} נגד', "", "מליאה", "", ""
    return dict(title=title, summary=summary, ai=ai, stage=stage, result=result, ok=ev.get("passed", True),
                kind=kind, group=group, topic=topic, link=link, notes=ev["notes"], has_detail=bool(s and s.get("detail")),
                importance=ev["importance"])


def grouped_status_cards(con, evs, at_least=3):
    """Many bills reaching the same status on one day become one card with a list; a few stay separate."""
    by = collections.defaultdict(list)
    for e in evs:
        by[(e["facts"]["to"], (e.get("reason") or (None, None))[0])].append(e)
    out = []
    for (to, why), group in by.items():
        if len(group) < at_least:
            out += [card_for(con, e) for e in group]
            continue
        first = card_for(con, group[0])
        reason = group[0].get("reason")
        summary = f'במאגר הכנסת עודכן מצבן של {len(group)} הצעות חוק ל"{to}".'
        if reason:
            summary += " " + reason[1].replace("יוזמי ההצעה", "יוזמי ההצעות").replace("והצעה שכל יוזמיה", "והצעה שכל יוזמיה")
        else:
            summary += " הכנסת לא פרסמה סיבה, והמערכת לא זיהתה סיבה משותפת בנתונים."
        out.append(dict(first, title=f'{len(group)} הצעות חוק: {to}', summary=summary, ai=False, topic="", link="",
                        has_detail=False, bills=[dict(name=e["facts"]["name"], link=f'bill/{e["entity_id"]}.html') for e in group]))
    return out


def days_with_activity(con, knesset):
    dates = set(E.vote_dates(con).values())
    dates |= {p["StartDate"][:10] for p in db.all_of(con, "KNS_PlenumSession", "json_extract(json,'$.KnessetNum')=?", (knesset,))}
    for s in db.all_of(con, "KNS_CommitteeSession", "json_extract(json,'$.KnessetNum')=?", (knesset,)):
        if s.get("StatusDesc") != "מבוטלת":
            dates.add(s["StartDate"][:10])
            for d in s.get("KNS_DocumentCommitteeSession", []):
                if d["GroupTypeID"] in (23, 106, 85):
                    dates.add(d["LastUpdatedDate"][:10])
    from . import news
    dates |= set(news.days(con))
    start = min((b["LastUpdatedDate"][:10] for b in db.all_of(con, "KNS_Bill")), default="2000-01-01")
    today = _israel_now().date().isoformat()
    return sorted(d for d in dates if d and start <= d <= today)


def bill_history(con, bill_id, vote_dates):
    rows = []
    for v in db.all_of(con, "KNS_PlenumVote", "json_extract(json,'$.ItemID')=?", (bill_id,)):
        rows.append((vote_dates[v["Id"]], "vote", v))
    by_day = collections.defaultdict(list)
    for d, _, v in rows:
        by_day[d].append(v)
    hist = []
    for d, vs in by_day.items():
        finals = [v for v in vs if not (v.get("VoteSubject") or "").strip()]
        hist.append({"date": d, "text": f'הצבעות במליאה: {len(vs)}' + (" (כולל הצבעה סופית)" if finals else "")})
    for s in db.all_of(con, "KNS_CommitteeSession"):
        if any(i.get("ItemID") == bill_id for i in s.get("KNS_CmtSessionItem", [])):
            docs = [d for d in s.get("KNS_DocumentCommitteeSession", []) if d["GroupTypeID"] in (23, 106)]
            hist.append({"date": s["StartDate"][:10], "text": "דיון בוועדה" + (" (בוטל)" if s.get("StatusDesc") == "מבוטלת" else ""),
                         "links": [{"label": d["GroupTypeDesc"], "url": d["FilePath"].replace("\\", "/")} for d in docs]})
    return sorted(hist, key=lambda h: h["date"], reverse=True)


def build(con, out="site"):
    knesset = E.current_knesset(con)
    env = Environment(loader=FileSystemLoader(os.path.join(HERE, "templates")), autoescape=select_autoescape(["html"]))
    topics_ready = con.execute("SELECT count(*) FROM sqlite_master WHERE name='topics'").fetchone()[0] and \
        con.execute("SELECT count(*) FROM topics").fetchone()[0] > 0
    env.globals.update(topics_ready=topics_ready, here="",
                       STAGE_LINKS={"קריאה טרומית": "committee", "קריאה ראשונה": "first", "קריאה שנייה ושלישית": "second"},
                       TOPICS=TOPICS, GLOSSARY=GLOSSARY, DAY_STAGES=DAY_STAGES, GOV_STAGES=GOV_STAGES,
                       built=_israel_now().strftime("%d.%m.%Y %H:%M"))
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(f"{out}/day"); os.makedirs(f"{out}/bill"); os.makedirs(f"{out}/assets")
    for f in ("style.css", "app.js"):
        shutil.copy(os.path.join(HERE, "static", f), f"{out}/assets/{f}")

    statuses = {s["Id"]: s["Desc"] for s in db.all_of(con, "KNS_Status")}
    bills = db.all_of(con, "KNS_Bill", "json_extract(json,'$.KnessetNum')=?", (knesset,))
    vdates = E.vote_dates(con)

    # ---- daily pages
    days = days_with_activity(con, knesset)
    archive = []
    for i, day in enumerate(days):
        evs = E.for_day(con, day)
        cards = [card_for(con, e) for e in evs if e["kind"] in ("bill_vote", "plenum_vote", "plenum_session")]
        cards += grouped_status_cards(con, [e for e in evs if e["kind"] == "status_change"])
        sessions = [e for e in evs if e["kind"] == "committee_session" and not e["facts"]["cancelled"]]
        cancelled = [e for e in evs if e["kind"] == "committee_session" and e["facts"]["cancelled"]]
        published = [card_for(con, e) for e in evs if e["kind"] == "published"]
        counts = collections.Counter(c["group"] for c in cards)
        counts["ועדות"] = len(sessions); counts["פרוטוקולים שפורסמו"] = len(published)
        topic_counts = {g: collections.Counter(c["topic"] for c in cards if c["group"] == g) for g in counts}
        intro = day_intro(cards, sessions)
        from . import news
        gov = news.for_day(con, day)
        krep = news.for_day(con, day, "כנסת")
        if krep:
            intro = (intro + " " if intro else "") + f"בתקשורת דווחו {len(krep)} הכרעות בכנסת שעוד לא פורסמו במאגר הרשמי."
        if gov:
            intro = (intro + " " if intro else "") + f"בתקשורת דווחו {len(gov)} פעולות ממשלה שעומדות בכללי האימות."
        ctx = dict(day=day, gov=gov, krep=krep, heb=heb_date(day), cards=cards, sessions=sessions, cancelled=cancelled, published=published,
                   counts=counts, topic_counts=topic_counts, intro=intro,
                   prev=days[i - 1] if i else None, next=days[i + 1] if i + 1 < len(days) else None)
        page = env.get_template("day.html").render(root="../", here=f"{day}.html", **ctx)
        open(f"{out}/day/{day}.html", "w").write(page)
        if cards or sessions or published or gov or krep:
            archive.append(dict(day=day, heb=heb_date(day), intro=intro))
        if i == len(days) - 1:
            open(f"{out}/index.html", "w").write(env.get_template("day.html").render(root="", here="index.html", is_index=True, **ctx))
    open(f"{out}/archive.html", "w").write(env.get_template("archive.html").render(root="", days=list(reversed(archive))))
    from . import news
    gap = [dict(g, heb=heb_date(g["day"])) for g in news.coverage(con)]
    open(f"{out}/coverage.html", "w").write(env.get_template("coverage.html").render(root="", gap=gap))

    # ---- bill pages + active list + search index
    groups = {k: [] for k, *_ in STAGE_GROUPS}
    search = []
    for b in bills:
        key, gname = stage_group(b["StatusID"])
        topic = topic_of(con, b["Id"])
        item = dict(id=b["Id"], name=b["Name"].strip(), num=b.get("PrivateNumber"), status=statuses.get(b["StatusID"], ""),
                    updated=b["LastUpdatedDate"][:10], topic=topic, kind=b.get("SubTypeDesc") or "")
        if key in groups:
            groups[key].append(item)
        inits = E.initiators(con, b["Id"])
        search.append({"i": b["Id"], "n": item["name"], "p": item["num"], "m": ", ".join(inits[:3]), "s": item["status"],
                       "l": LEVELS.get(b["StatusID"], 6 if b["StatusID"] in FINAL else 0)})
        docs = [d for d in db.all_of(con, "KNS_DocumentBill", "json_extract(json,'$.BillID')=?", (b["Id"],))
                if "רקע" not in (d["GroupTypeDesc"] or "")]
        detail = None
        r = con.execute("SELECT json FROM summaries WHERE key LIKE ? ORDER BY created_at DESC LIMIT 1", (f"bill_vote:{b['Id']}:%",)).fetchone()
        if r:
            detail = clean(json.loads(r["json"]))
        open(f"{out}/bill/{b['Id']}.html", "w").write(env.get_template("bill.html").render(
            root="../", b=item, group=gname, initiators=inits, docs=sorted(docs, key=lambda d: d["LastUpdatedDate"]),
            history=bill_history(con, b["Id"], vdates), s=detail or {}, final=b["StatusID"] in FINAL,
            level=LEVELS.get(b["StatusID"], -1)))
    for k in groups:
        groups[k].sort(key=lambda x: x["updated"], reverse=True)
    open(f"{out}/active.html", "w").write(env.get_template("active.html").render(
        root="", groups=[(k, n, d, groups[k]) for k, n, _, d in STAGE_GROUPS]))
    json.dump(search, open(f"{out}/search.json", "w"), ensure_ascii=False, separators=(",", ":"))
    return out, len(days), len(bills)


def day_intro(cards, sessions):
    bits = []
    votes = [c for c in cards if c["group"] in ("קריאה טרומית", "קריאה ראשונה", "קריאה שנייה ושלישית")]
    if votes:
        c = collections.Counter((c["group"], c["ok"]) for c in votes)
        parts = []
        for g in ("קריאה שנייה ושלישית", "קריאה ראשונה", "קריאה טרומית"):
            ok, no = c.get((g, True), 0), c.get((g, False), 0)
            if ok or no:
                p = []
                if ok:
                    p.append(f"{ok} {'אושרה' if ok == 1 else 'אושרו'}")
                if no:
                    p.append(f"{no} {'נדחתה' if no == 1 else 'נדחו'}")
                parts.append(f"{' ו-'.join(p)} ב{g}")
        bits.append(f"{len(votes)} {'הצעת חוק הוצבעה' if len(votes) == 1 else 'הצעות חוק הוצבעו'} במליאה: " + "; ".join(parts) + ".")
    if any(c["stage"] == "מליאה" for c in cards):
        bits.append("התקיימה ישיבת מליאה; ההצבעות בה טרם פורסמו.")
    if sessions:
        bits.append(f"{len(sessions)} {'ישיבת ועדה' if len(sessions) == 1 else 'ישיבות ועדה'}.")
    return " ".join(bits) or "לא נרשמה פעילות במליאה או בוועדות."
