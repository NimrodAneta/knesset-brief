"""Government and Knesset actions as reported in the news.

Kept apart from the official data at every step: own tables, own section on the page, own label.
A reported Knesset action is hidden once the Knesset's official data shows the same event.

Interim layer until gov.il can be read directly. Rules (set by the project owner):
1. Distil the action only: no direct or implied interpretation.
2. Report only what is verified: at least two outlets from different owner groups, or one outlet when the
   report rests on a formal act of the body itself (its own announcement, signed order, published decision),
   with no anonymous sourcing or speculation. Such items are marked as single-source.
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
EXTRACT_MODEL = "claude-sonnet-5-5"
EXTRACT_V = 4  # items checked with an older prompt are checked again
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
    ("i24NEWS", "i24NEWS", "https://www.i24news.tv/he/rss"),
]

GOV_KINDS = ["החלטת ממשלה", "מינוי", "תקנות וצווים", "תקציב וכספים", "הסכם", "מדיניות", "הצהרה חריגה"]
KNESSET_KINDS = ["הצבעה במליאה", "החלטת ועדה", "בחירה בכנסת"]
KINDS = GOV_KINDS + KNESSET_KINDS
MATCH_MODEL = "claude-haiku-5-5"
MATCH_DAYS = 21  # official Knesset data can lag by weeks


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
    cols = [r[1] for r in con.execute("PRAGMA table_info(gov_reported)")]
    if "branch" not in cols:
        con.execute("ALTER TABLE gov_reported ADD COLUMN branch TEXT DEFAULT 'ממשלה'")
    if "official" not in cols:
        con.execute("ALTER TABLE gov_reported ADD COLUMN official TEXT DEFAULT ''")
    if "verified" not in cols:
        con.execute("ALTER TABLE gov_reported ADD COLUMN verified TEXT DEFAULT '2+'")
    if "context" not in cols:
        con.execute("ALTER TABLE gov_reported ADD COLUMN context TEXT DEFAULT '[]'")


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


EXTRACT = """לפניך כותרות ותקצירים מאתרי חדשות בישראל. המשימה: לזהות רק ידיעות שהעיקר שלהן הוא פעולה קונקרטית שכבר בוצעה, של ממשלת ישראל או של הכנסת.

ממשלה: ממשלת ישראל, ראש הממשלה, שרים, משרדי הממשלה, ורשויות מדינה (כמו רשות המסים, רשות התחרות, הפיקוח על הבנקים, הביטוח הלאומי).
כנסת: רק הכרעות פורמליות. הצבעה במליאה (קריאה טרומית, ראשונה, שנייה ושלישית, אמון בממשלה, אישור הרכב ועדות); החלטה של ועדה (אישור הצעה לקריאה, אישור צו, תקנות או העברה תקציבית, דחייה); בחירת יו"ר ועדה או בעל תפקיד בכנסת.
  לא מהכנסת: נאומים, הגשת הצעות חוק, דיונים שלא הסתיימו בהחלטה, עימותים, השבעה, התפטרות מהכנסת והחוק הנורבגי.
לא נחשבים (סמן null): ממשלות וגופים של מדינות אחרות; בתי משפט; המשטרה וצה"ל ופעולותיהם המבצעיות; רשויות מקומיות; חברות פרטיות; מפלגות.

פעולה קונקרטית שכבר בוצעה: החלטה שאושרה, צו או תקנות שנחתמו, מינוי או סיום תפקיד של בעל תפקיד בכיר, הקצאת תקציב, שינוי מס, אגרה או תעריף, חתימה על הסכם, אישור או דחייה של עסקה או בקשה, הנחיה רשמית שפורסמה, צעד דיפלומטי שבוצע (כמו החזרת שגריר).

סמן null גם כאשר:
- זו כוונה, תוכנית, "צפוי", "שוקל", "מבקש", או הצעה שעוד לא אושרה.
- זו ביקורת, תגובה, ראיון, ניתוח, טור דעה, פרופיל או כתבת רקע, גם אם מוזכרת בה פעולה שכבר קרתה קודם. רק ידיעה שמדווחת על הפעולה כחדשה.
- זה טקס, כניסה לתפקיד, פגישת חפיפה או ביקור.
- זו שיחה או פגישה דיפלומטית שגרתית.
- זו הצהרה, אלא אם היא חריגה באמת: הודעה רשמית של ראש הממשלה או שר על צעד דרמטי (ניתוק יחסים, הכרזת מלחמה, הקדמת בחירות). אז kind="הצהרה חריגה".

ניסוח action: משפט אחד בעברית, בזמן עבר: מי עשה מה, למי או במה. רק העובדה.
- בלי שמות תואר, בלי סיבות, בלי השלכות, בלי ציטוטים, בלי מילים טעונות.
- אל תאמץ תיאורים של הכתבה לאנשים, למדינות או לקבוצות (למשל "מדינות עוינות", "קיצוני", "מקורב"). כתוב את השם עצמו. אם הטקסט לא אומר במי מדובר, כתוב בלי התיאור או סמן null.
- כשהמקורות עשויים לתאר את אותה פעולה במילים שנויות במחלוקת (כמו "הדיח" מול "החליף"), בחר את המילה הנייטרלית.
- אל תוסיף פרטים שאינם בכותרת או בתקציר.

kind: לפעולה של הממשלה אחד מ: {gov_kinds}. לפעולה של הכנסת אחד מ: {knesset_kinds}.
ref: מספר החלטת ממשלה או שם מסמך רשמי, רק אם מופיע במפורש; אחרת "".
basis: "רשמי" רק אם הטקסט מציג את הפעולה כמעשה פורמלי של הגוף עצמו שכבר פורסם: הודעה של הגוף, החלטה שפורסמה, צו או מסמך שנחתם, אישור רשמי. אחרת "דיווח": למשל כשהידיעה נשענת על גורמים אנונימיים, הדלפה, "פרסום ראשון", "נודע", "לפי גורמים", או כשלא ברור מה המקור.

החזר JSON בלבד: {{"items":[{{"i":<מספר>,"action":"..." או null,"kind":"...","ref":"","basis":"רשמי" או "דיווח"}}]}}

הפריטים:
{items}"""

CLUSTER = """לפניך פעולות של הממשלה ושל הכנסת שחולצו מכתבות באתרי חדשות שונים. קבץ יחד פעולות שמתארות את אותה פעולה עצמה (אותו גורם, אותה פעולה, אותו מושא), גם אם הן מנוסחות אחרת.
כל מזהה חייב להופיע בדיוק בקבוצה אחת. פעולה שאין לה מקבילה היא קבוצה של מזהה אחד.
כדי לחסוך: כתוב line ו-context רק לקבוצה שיש בה שני אתרים שונים לפחות, או מזהה אחד המסומן "רשמי". לשאר הקבוצות החזר רק ids.
פעולות דומות אבל שונות (למשל שני מינויים שונים, או שתי החלטות שונות של אותה ישיבה) הן קבוצות נפרדות.

החלפה של בעל תפקיד (סיום תפקידו של אחד ומינוי אחר במקומו) היא פעולה אחת: קבץ יחד את הדיווחים על הסיום ועל המינוי.

לכל קבוצה כתוב line: משפט אחד נייטרלי בזמן עבר. כלול פרט שמופיע לפחות במקור אחד בקבוצה, אם אף מקור אחר לא סותר אותו (למשל שם התפקיד המדויק). אם המקורות סותרים זה את זה בפרט מסוים, השמט את הפרט.
kind: הסוג הנפוץ בקבוצה (פעולת ממשלה ופעולת כנסת לעולם לא באותה קבוצה). ref: מספר החלטה או מסמך רשמי רק אם מופיע באחד המקורות.

ב-line: אל תאמץ תיאורים טעונים מהמקורות לאנשים, למדינות או לקבוצות, ובחר במילה הנייטרלית כשהמקורות מתארים את הפעולה במילים שונות.

context: עד שני משפטים קצרים שמסבירים לקורא את הפעולה: מי האנשים (תפקידם הקודם, ניסיונם), מה הגוף או הכלי (מה זה צו מניעה, מה תפקיד הגוף), ומה הרקע המיידי. רק מידע שכתוב במקורות שבקבוצה, לא מהידע שלך.
- בלי מניעים, הערכות, תגובות, ביקורת, תחזיות או "המשמעות היא".
- בלי טענות על אנשים: חשדות, חקירות, פרשיות, מעורבות בפרשה, כתבי אישום. גם אם הן מופיעות במקור.
- בלי ניסוחים דרמטיים כמו "ברגע האחרון".
- לכל משפט צרף quote: קטע של 3 עד 12 מילים שמופיע מילה במילה באחד המקורות, ו-src: המזהה של אותו מקור.
- אם המקורות לא מספקים רקע עובדתי, החזר רשימה ריקה. אל תמלא.

החזר JSON בלבד: {{"groups":[{{"ids":["..."],"line":"...","kind":"...","ref":"","context":[{{"text":"...","quote":"...","src":"..."}}]}}]}}

הפעולות:
{items}"""

# words that signal interpretation; a line containing one is not published
# signs that a report rests on sources rather than a formal act; such an item never stands alone
SPECULATIVE = re.compile(r"פרסום ראשון|נודע|לפי גורמים|גורמים ב|גורם ב|מקורבי|מקורבים|על פי הערכות|ככל הנראה|צפוי|עשוי|ייתכן|שוקל|דיווח:|לפי דיווח|בלעדי")
LOADED = re.compile(r"עוינ|קיצוני|מקורב|סערה|דרמטי|שערורי|חסר תקדים|מבזה|מביש|הזוי|פרס ל|מתקפה על|סוף סוף|לצערנו|למרבה|בניגוד לעמדת|על אף|למרות|בחסות|במחטף|נגד הציבור|לטובת מקורבים")


def _ask(model, prompt, max_tokens=8000):
    import anthropic
    with anthropic.Anthropic().messages.stream(model=model, max_tokens=max_tokens,
                                               messages=[{"role": "user", "content": prompt}]) as st:
        msg = st.get_final_message()
    text = "".join(b.text for b in msg.content if b.type == "text")
    s, e = text.find("{"), text.rfind("}")
    if s < 0 or msg.stop_reason == "max_tokens":
        raise ValueError(f"no complete JSON (stop={msg.stop_reason})")
    return json.loads(text[s:e + 1])


def _flag(con, name, value=None):
    con.execute("CREATE TABLE IF NOT EXISTS news_meta(k TEXT PRIMARY KEY, v TEXT)")
    if value is None:
        r = con.execute("SELECT v FROM news_meta WHERE k=?", (name,)).fetchone()
        return r[0] if r else None
    con.execute("INSERT OR REPLACE INTO news_meta VALUES(?,?)", (name, value))
    con.commit()


def needs_grouping(con):
    return _flag(con, "grouping_pending") != "0"  # unknown counts as pending


def extract(con, log=print):
    since = (dt.date.today() - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    rows = con.execute("SELECT id,title,summary FROM news_items WHERE checked<? AND published>=? ORDER BY published", (EXTRACT_V, since)).fetchall()
    found = 0
    for i in range(0, len(rows), 40):
        batch = rows[i:i + 40]
        listing = "\n".join(f"{n}. {r[1]}" + (f" — {r[2][:300]}" if r[2] else "") for n, r in enumerate(batch))
        try:
            out = _ask(EXTRACT_MODEL, EXTRACT.format(gov_kinds=", ".join(GOV_KINDS), knesset_kinds=", ".join(KNESSET_KINDS), items=listing))
        except Exception as e:
            log(f"news: extract batch failed: {type(e).__name__}: {str(e)[:150]}")
            continue
        got = {x.get("i"): x for x in out.get("items", []) if isinstance(x, dict)}
        for n, r in enumerate(batch):
            x = got.get(n) or {}
            act = x.get("action")
            if act and x.get("kind") in KINDS and not LOADED.search(act):
                basis = "רשמי" if x.get("basis") == "רשמי" and not SPECULATIVE.search(r[1] + " " + (r[2] or "")) else "דיווח"
                con.execute("UPDATE news_items SET checked=?, action=? WHERE id=?",
                            (EXTRACT_V, json.dumps(dict(action=act, kind=x["kind"], ref=x.get("ref", ""), basis=basis), ensure_ascii=False), r[0]))
                found += 1
            else:
                con.execute("UPDATE news_items SET checked=?, action=NULL WHERE id=?", (EXTRACT_V, r[0]))
        con.commit()
    log(f"news: checked {len(rows)} items, {found} reported actions")
    if found:
        _flag(con, "grouping_pending", "1")
    return found


def cluster(con, log=print):
    since = (dt.date.today() - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    rows = con.execute("SELECT id,outlet,grp,title,link,published,action,summary FROM news_items WHERE action IS NOT NULL AND published>=? ORDER BY published",
                       (since,)).fetchall()
    if len(rows) < 2:
        return
    by_id = {r[0]: r for r in rows}
    listing = "\n".join(f'{r[0]} | {r[1]} | {r[5]} | {"רשמי" if json.loads(r[6]).get("basis") == "רשמי" else "דיווח"} | פעולה: {json.loads(r[6])["action"]}\n   מקור: {r[3]}' + (f' — {r[7][:400]}' if r[7] else "") for r in rows)
    try:
        out = _ask(CLUSTER_MODEL, CLUSTER.format(items=listing), max_tokens=20000)
    except Exception as e:
        log(f"news: cluster failed: {type(e).__name__}: {str(e)[:150]}")
        return  # stays pending, so the next run tries again
    con.execute("DELETE FROM gov_reported WHERE day>=?", (since,))
    kept, multi, seen = 0, 0, set()
    for g in out.get("groups", []):
        seen |= set(g.get("ids", []))
        members = [by_id[i] for i in g.get("ids", []) if i in by_id]
        groups = {m[2] for m in members}
        line = (g.get("line") or "").strip()
        formal = any(json.loads(m[6]).get("basis") == "רשמי" for m in members)
        if len(groups) < 2 and not formal:
            continue  # rule 2: two independent outlets, or one report of a formal act
        multi += 1
        if g.get("kind") not in KINDS:  # fall back to the kind most members were given
            import collections
            g["kind"] = collections.Counter(json.loads(m[6])["kind"] for m in members).most_common(1)[0][0]
        if not line or LOADED.search(line) or g.get("kind") not in KINDS:
            log(f"news: dropped verified group ({g.get('kind')}): {line[:80]}")
            continue
        first = min(m[5] for m in members)
        sources = [dict(outlet=m[1], title=m[3], link=m[4], at=m[5]) for m in sorted(members, key=lambda m: m[5])]
        key = hashlib.sha1("|".join(sorted(m[0] for m in members)).encode()).hexdigest()[:16]
        context = _checked_context(g.get("context"), {m[0]: m for m in members})
        branch = "כנסת" if g["kind"] in KNESSET_KINDS else "ממשלה"
        con.execute("INSERT OR REPLACE INTO gov_reported(id,day,kind,line,ref,sources,created,verified,context,branch,official) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (key, first[:10], g["kind"], line, g.get("ref", ""), json.dumps(sources, ensure_ascii=False), db.now(),
                     "2+" if len(groups) >= 2 else "1", json.dumps(context, ensure_ascii=False), branch, ""))
        kept += 1
    con.commit()
    _flag(con, "grouping_pending", "0")
    _flag(con, "official_fp", "")  # new groups: match them against the official data
    missing = len(by_id) - len(seen & set(by_id))
    log(f"news: {len(rows)} actions, {multi} eligible, {kept} published, {missing} ids not grouped")


def _norm(t):
    return re.sub(r"[\"'״׳`]", "", re.sub(r"\s+", " ", t or "")).strip()


# claims about people that a one-line background must never carry
ALLEGATION = re.compile(r"פרשת|פרשה|חשד|נחקר|כתב אישום|מעורבות|הורחק|הודח|ברגע האחרון")


def _checked_context(items, members):
    """Keep a background sentence only if its quote appears word for word in the source it names."""
    out = []
    for c in (items or [])[:2]:
        if not isinstance(c, dict):
            continue
        m = members.get(c.get("src"))
        text, quote = (c.get("text") or "").strip(), _norm(c.get("quote"))
        if not m or not text or len(quote.split()) < 3 or LOADED.search(text) or SPECULATIVE.search(text) or ALLEGATION.search(text):
            continue
        if quote in _norm(f"{m[3]} {m[7] or ''}"):
            out.append(text)
    return out


def for_day(con, day, branch="ממשלה"):
    try:
        rows = con.execute("SELECT kind,line,ref,sources,verified,context FROM gov_reported WHERE day=? AND branch=? AND official=''"
                           " ORDER BY verified DESC, kind", (day, branch)).fetchall()
    except Exception:
        return []
    out = []
    for k, l, r, s, v, c in rows:
        seen, srcs = set(), []
        for x in json.loads(s):  # one link per outlet
            if x["outlet"] not in seen:
                seen.add(x["outlet"]); srcs.append(x)
        ctx = [x for x in json.loads(c or "[]") if not ALLEGATION.search(x)]
        out.append(dict(kind=k, line=l, ref=r, sources=srcs, single=(v == "1"), context=ctx))
    return out


def days(con):
    try:
        return [r[0] for r in con.execute("SELECT DISTINCT day FROM gov_reported WHERE official=''")]
    except Exception:
        return []


# official events that carry an outcome; a session merely scheduled does not replace a reported decision
OUTCOME_KINDS = {"bill_vote", "plenum_vote", "status_change", "published"}

MATCH = """לפניך פעולות של הכנסת כפי שדווחו בתקשורת, ורשימת אירועים מהמאגר הרשמי של הכנסת.
לכל פעולה מדווחת, מצא את האירוע הרשמי שמתעד את אותה הכרעה עצמה (אותה הצבעה, אותה החלטה, אותה בחירה), אם קיים.
התאמה רק כשברור שמדובר באותו דבר. אירוע רשמי באותו נושא שלא מתעד את ההכרעה עצמה אינו התאמה. בספק: "".

החזר JSON בלבד: {{"matches":[{{"id":"...","event":"<מזהה אירוע רשמי או ריק>"}}]}}

פעולות מדווחות:
{reported}

אירועים רשמיים:
{official}"""


def _official_candidates(con, first_day):
    from . import events
    out, d = [], dt.date.fromisoformat(first_day) - dt.timedelta(days=1)
    while d <= dt.date.today():
        for ev in events.for_day(con, d.isoformat()):
            has_outcome = ev["kind"] in OUTCOME_KINDS or (
                ev["kind"] == "committee_session" and any(x["type"] in ("החלטות ועדה", "מסקנות ועדה") for x in ev["facts"].get("documents", [])))
            if not has_outcome:
                continue
            key = f'{ev["kind"]}:{ev["entity_id"]}:{ev["date"]}'
            title = ev["title"]
            if ev["kind"] in ("committee_session", "published"):
                # the agenda says what was discussed, not what was decided: describe it by what its summary found
                r = con.execute("SELECT json FROM summaries WHERE key LIKE ? ORDER BY created_at DESC LIMIT 1", (key + ":%",)).fetchone()
                card = (json.loads(r[0]).get("card") or {}) if r else {}
                if not card.get("title"):
                    continue
                title = f'{ev["facts"].get("committee", "")}: {card["title"]}'
            out.append((key, f'{ev["date"]} | {title[:200]}'))
        d += dt.timedelta(days=1)
    return out


def match(con, log=print):
    """Hide a reported Knesset action once the official data records the same event."""
    since = (dt.date.today() - dt.timedelta(days=MATCH_DAYS)).isoformat()
    try:
        rows = con.execute("SELECT id,day,line FROM gov_reported WHERE branch='כנסת' AND official='' AND day>=?", (since,)).fetchall()
    except Exception:
        return
    if not rows:
        return
    cands = _official_candidates(con, min(r[1] for r in rows))
    fp = hashlib.sha1(("|".join(k for k, _ in cands) + "#" + "|".join(sorted(r[0] for r in rows))).encode()).hexdigest()
    if _flag(con, "official_fp") == fp:
        return  # nothing new on either side since the last check
    if cands:
        try:
            out = _ask(MATCH_MODEL, MATCH.format(reported="\n".join(f"{r[0]} | {r[1]} | {r[2]}" for r in rows),
                                                 official="\n".join(f"{k} | {t}" for k, t in cands[:400])))
            keys = {k for k, _ in cands}
            hit = 0
            for m in out.get("matches", []):
                if m.get("event") in keys:
                    con.execute("UPDATE gov_reported SET official=? WHERE id=?", (m["event"], m.get("id")))
                    hit += 1
            con.commit()
            log(f"news: {hit} reported Knesset actions now covered by official data")
        except Exception as e:
            log(f"news: match failed: {type(e).__name__}: {str(e)[:150]}")
            return
    _flag(con, "official_fp", fp)


def coverage(con):
    """Reported Knesset actions that the official data does not show yet, oldest first."""
    try:
        rows = con.execute("SELECT day,kind,line,sources,verified FROM gov_reported WHERE branch='כנסת' AND official='' ORDER BY day").fetchall()
    except Exception:
        return []
    today = dt.date.today()
    return [dict(day=d, kind=k, line=l, single=(v == "1"), age=(today - dt.date.fromisoformat(d)).days,
                 sources=list({x["outlet"]: x for x in json.loads(s)}.values())) for d, k, l, s, v in rows]
