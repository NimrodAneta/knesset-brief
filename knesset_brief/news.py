"""Government actions as reported in the news.

Interim layer until gov.il can be read directly. Rules (set by the project owner):
1. Distil the action only: no direct or implied interpretation.
2. Report only what is verified: at least two outlets from different owner groups.
3. Outlets from across the political spectrum.
4. Every item links to all its sources; an item with no reliable source is not reported.
5. Concrete actions only: no plans, intentions or reactions; statements only when truly exceptional.
"""
import datetime as dt
import email.utils
import hashlib
import html
import json
import re
import xml.etree.ElementTree as ET

from . import db

UA = "knesset-brief (github.com/NimrodAneta/knesset-brief)"
EXTRACT_MODEL = "claude-haiku-5-5"
CLUSTER_MODEL = "claude-sonnet-5-5"
WINDOW_DAYS = 3

# name, owner group (two outlets of one group count as one source), feed
FEEDS = [
    ("ynet", "ידיעות אחרונות", "https://www.ynet.co.il/Integration/StoryRss2.xml"),
    ("ynet", "ידיעות אחרונות", "https://www.ynet.co.il/Integration/StoryRss1854.xml"),
    ("וואלה", "וואלה", "https://rss.walla.co.il/feed/1"),
    ("מעריב", "מעריב", "https://www.maariv.co.il/rss/rsschadashot"),
    ("ישראל היום", "ישראל היום", "https://www.israelhayom.co.il/rss.xml"),
    ("הארץ", "הארץ", "https://www.haaretz.co.il/srv/htz---all-articles"),
    ("TheMarker", "הארץ", "https://www.themarker.com/srv/tm-all-articles"),
    ("גלובס", "גלובס", "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=2"),
    ("N12", "קשת", "https://rcs.mako.co.il/rss/news-israel.xml"),
    ("N12", "קשת", "https://rcs.mako.co.il/rss/news-military.xml"),
    ("סרוגים", "סרוגים", "https://www.srugim.co.il/feed"),
]

KINDS = ["החלטת ממשלה", "מינוי", "תקנות וצווים", "תקציב וכספים", "הסכם", "מדיניות", "הצהרה חריגה"]


def _clean(s):
    s = re.sub(r"<!\[CDATA\[|\]\]>", "", s or "")
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return re.sub(r"\s+", " ", s).strip()


def _parse(xml):
    out = []
    try:
        root = ET.fromstring(xml)
        for it in root.iter("item"):
            g = lambda t: _clean(it.findtext(t) or "")
            out.append(dict(title=g("title"), summary=g("description")[:500], link=g("link"), date=g("pubDate")))
    except ET.ParseError:
        for it in re.findall(r"<item\b.*?</item>", xml, re.S):
            g = lambda t: _clean((re.search(rf"<{t}>(.*?)</{t}>", it, re.S) or [None, ""])[1])
            out.append(dict(title=g("title"), summary=g("description")[:500], link=g("link"), date=g("pubDate")))
    return out


def _date(s):
    try:
        d = email.utils.parsedate_to_datetime(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone(dt.timedelta(hours=2))).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return None


def setup(con):
    con.executescript("""
    CREATE TABLE IF NOT EXISTS news_items(id TEXT PRIMARY KEY, outlet TEXT, grp TEXT, title TEXT, summary TEXT,
        link TEXT, published TEXT, fetched TEXT, checked INT DEFAULT 0, action TEXT);
    CREATE TABLE IF NOT EXISTS gov_reported(id TEXT PRIMARY KEY, day TEXT, kind TEXT, line TEXT, ref TEXT,
        sources TEXT, created TEXT);
    """)


def fetch(con, log=print):
    import httpx
    setup(con)
    new = 0
    with httpx.Client(headers={"User-Agent": UA}, timeout=20, follow_redirects=True) as c:
        for outlet, grp, url in FEEDS:
            try:
                r = c.get(url)
                r.raise_for_status()
                items = _parse(r.text)
            except Exception as e:  # one outlet down must not stop the others
                log(f"news: {outlet} failed: {type(e).__name__}")
                continue
            for it in items:
                if not it["link"] or not it["title"]:
                    continue
                key = hashlib.sha1(it["link"].encode()).hexdigest()[:16]
                cur = con.execute("INSERT OR IGNORE INTO news_items(id,outlet,grp,title,summary,link,published,fetched) VALUES(?,?,?,?,?,?,?,?)",
                                  (key, outlet, grp, it["title"], it["summary"], it["link"], _date(it["date"]), db.now()))
                new += cur.rowcount
    con.commit()
    log(f"news: {new} new items")


EXTRACT = """לפניך כותרות ותקצירים מאתרי חדשות בישראל. המשימה: לזהות רק פעולות קונקרטיות שהממשלה כבר ביצעה.

"הממשלה" כאן: הממשלה, ראש הממשלה, שרים, משרדי ממשלה ויחידות ממשלתיות (כמו רשות המסים או רשות התחרות).
פעולה קונקרטית שכבר בוצעה, למשל: הממשלה אישרה החלטה; שר חתם על צו או תקנות; מינוי; הקצאת תקציב; שינוי מס או אגרה; חתימה על הסכם; החלטה מנהלית של משרד או רשות; הודעה רשמית על מדיניות שנכנסת לתוקף.

לא פעולה (סמן null):
- כוונות, תוכניות, "צפוי", "שוקל", "מבקש לקדם", הצעות שעוד לא אושרו.
- ביקורת, תגובות, ראיונות, ציוצים, האשמות, מחלוקות.
- הצבעות בכנסת וחקיקה בכנסת (יש לנו אותן ממקור רשמי), החלטות בתי משפט, חקירות משטרה, פעולות צבאיות מבצעיות.
- שיחות ופגישות דיפלומטיות שגרתיות.
- הצהרה, אלא אם היא חריגה באמת: הודעה רשמית של ראש הממשלה או שר על צעד דרמטי (למשל ניתוק יחסים, הכרזת מלחמה, הקדמת בחירות). במקרה כזה kind="הצהרה חריגה".

לכל פעולה כתוב משפט אחד בעברית, בזמן עבר: מי עשה מה. רק העובדה.
- בלי תארים ושמות תואר, בלי סיבות, בלי השלכות, בלי ציטוטים ובלי מילים טעונות ("סערה", "דרמטי", "שערורייתי", "פרס ל...").
- אם הכותרת כוללת פרשנות, השמט אותה והשאר רק את הפעולה. אם אחרי ההשמטה לא נשארת פעולה ברורה, סמן null.
- אל תוסיף פרטים שאינם בכותרת או בתקציר.

kind אחד מ: {kinds}.
ref: מספר החלטת ממשלה או שם מסמך רשמי, רק אם מופיע במפורש בטקסט; אחרת "".

החזר JSON בלבד: {{"items":[{{"i":<מספר>,"action":"..." או null,"kind":"...","ref":""}}]}}

הפריטים:
{items}"""

CLUSTER = """לפניך פעולות ממשלה שחולצו מכתבות באתרי חדשות שונים. קבץ יחד פעולות שמתארות את אותה פעולה עצמה (אותו גורם, אותה פעולה, אותו מושא).
פעולות דומות אבל שונות (למשל שני מינויים שונים, או שתי החלטות שונות של אותה ישיבה) הן קבוצות נפרדות.

לכל קבוצה כתוב line: משפט אחד נייטרלי בזמן עבר, שמכיל רק מה שמשותף לכל המקורות בקבוצה. אם המקורות סותרים זה את זה בפרט מסוים, השמט את הפרט.
kind: הסוג הנפוץ בקבוצה. ref: מספר החלטה או מסמך רשמי רק אם מופיע באחד המקורות.

החזר JSON בלבד: {{"groups":[{{"ids":["..."],"line":"...","kind":"...","ref":""}}]}}

הפעולות:
{items}"""

# words that signal interpretation; a line containing one is not published
LOADED = re.compile(r"סערה|דרמטי|שערורי|חסר תקדים|מבזה|מביש|הזוי|פרס ל|מתקפה על|סוף סוף|לצערנו|למרבה|בניגוד לעמדת|על אף|למרות|בחסות|במחטף|נגד הציבור|לטובת מקורבים")


def _ask(model, prompt, max_tokens=8000):
    import anthropic
    msg = anthropic.Anthropic().messages.create(model=model, max_tokens=max_tokens,
                                                messages=[{"role": "user", "content": prompt}])
    text = "".join(b.text for b in msg.content if b.type == "text")
    s, e = text.find("{"), text.rfind("}")
    if s < 0 or msg.stop_reason == "max_tokens":
        raise ValueError(f"no complete JSON (stop={msg.stop_reason})")
    return json.loads(text[s:e + 1])


def extract(con, log=print):
    since = (dt.date.today() - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    rows = con.execute("SELECT id,title,summary FROM news_items WHERE checked=0 AND published>=? ORDER BY published", (since,)).fetchall()
    found = 0
    for i in range(0, len(rows), 40):
        batch = rows[i:i + 40]
        listing = "\n".join(f"{n}. {r[1]}" + (f" — {r[2][:300]}" if r[2] else "") for n, r in enumerate(batch))
        try:
            out = _ask(EXTRACT_MODEL, EXTRACT.format(kinds=", ".join(KINDS), items=listing))
        except Exception as e:
            log(f"news: extract batch failed: {type(e).__name__}: {str(e)[:150]}")
            continue
        got = {x.get("i"): x for x in out.get("items", []) if isinstance(x, dict)}
        for n, r in enumerate(batch):
            x = got.get(n) or {}
            act = x.get("action")
            if act and x.get("kind") in KINDS and not LOADED.search(act):
                con.execute("UPDATE news_items SET checked=1, action=? WHERE id=?",
                            (json.dumps(dict(action=act, kind=x["kind"], ref=x.get("ref", "")), ensure_ascii=False), r[0]))
                found += 1
            else:
                con.execute("UPDATE news_items SET checked=1 WHERE id=?", (r[0],))
        con.commit()
    log(f"news: checked {len(rows)} items, {found} reported actions")


def cluster(con, log=print):
    since = (dt.date.today() - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    rows = con.execute("SELECT id,outlet,grp,title,link,published,action FROM news_items WHERE action IS NOT NULL AND published>=? ORDER BY published",
                       (since,)).fetchall()
    if len(rows) < 2:
        return
    by_id = {r[0]: r for r in rows}
    listing = "\n".join(f'{r[0]} | {r[1]} | {r[5]} | {json.loads(r[6])["action"]}' for r in rows)
    try:
        out = _ask(CLUSTER_MODEL, CLUSTER.format(items=listing), max_tokens=12000)
    except Exception as e:
        log(f"news: cluster failed: {type(e).__name__}: {str(e)[:150]}")
        return
    con.execute("DELETE FROM gov_reported WHERE day>=?", (since,))
    kept = 0
    for g in out.get("groups", []):
        members = [by_id[i] for i in g.get("ids", []) if i in by_id]
        groups = {m[2] for m in members}
        line = (g.get("line") or "").strip()
        if len(groups) < 2 or not line or LOADED.search(line) or g.get("kind") not in KINDS:
            continue  # rule 2: verified by at least two independent outlets
        first = min(m[5] for m in members)
        sources = [dict(outlet=m[1], title=m[3], link=m[4], at=m[5]) for m in sorted(members, key=lambda m: m[5])]
        key = hashlib.sha1("|".join(sorted(m[0] for m in members)).encode()).hexdigest()[:16]
        con.execute("INSERT OR REPLACE INTO gov_reported VALUES(?,?,?,?,?,?,?)",
                    (key, first[:10], g["kind"], line, g.get("ref", ""), json.dumps(sources, ensure_ascii=False), db.now()))
        kept += 1
    con.commit()
    log(f"news: {kept} verified government actions in the last {WINDOW_DAYS} days")


def for_day(con, day):
    try:
        rows = con.execute("SELECT kind,line,ref,sources FROM gov_reported WHERE day=? ORDER BY kind", (day,)).fetchall()
    except Exception:
        return []
    return [dict(kind=k, line=l, ref=r, sources=json.loads(s)) for k, l, r, s in rows]


def days(con):
    try:
        return [r[0] for r in con.execute("SELECT DISTINCT day FROM gov_reported")]
    except Exception:
        return []
