"""Build the daily brief page (Hebrew, RTL) from the day's events and their summaries."""
import datetime as dt, html, json, os
from jinja2 import Environment, FileSystemLoader, select_autoescape
from . import events as E, summarize

HEB_DAYS = ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"]
HEB_MONTHS = ["ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני", "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר"]


def heb_date(day):
    d = dt.date.fromisoformat(day)
    return f"יום {HEB_DAYS[d.weekday()]}, {d.day} ב{HEB_MONTHS[d.month - 1]} {d.year}"


def fallback_card(ev):
    """Card text from official data only (no AI)."""
    f = ev["facts"]
    if ev["kind"] == "bill_vote":
        parts = [f'{f["yes"]} בעד, {f["no"]} נגד' + (f', {f["abstain"]} נמנעו' if f["abstain"] else "") + "."]
        if f.get("reservations"):
            parts.append(f'במהלך הדיון הוצבעו {f["reservations"]} הסתייגויות.')
        if f.get("initiators"):
            parts.append(f'יוזמים: {", ".join(f["initiators"][:3])}' + (f' ועוד {len(f["initiators"]) - 3}' if len(f["initiators"]) > 3 else "") + f' ({f.get("subtype") or ""}).')
        return ev["title"], " ".join(parts)
    if ev["kind"] == "plenum_vote":
        return ev["title"], f'{f["yes"]} בעד, {f["no"]} נגד.'
    if ev["kind"] == "committee_session":
        if f["cancelled"]:
            return ev["title"], "הישיבה בוטלה."
        docs = ", ".join(sorted({d["type"] for d in f["documents"]})) or "טרם פורסמו מסמכים"
        return f'{f["committee"]}: ' + ("; ".join(f["items"]) or "ישיבה"), f"מסמכים: {docs}."
    if ev["kind"] == "published":
        return ev["title"], f'נושאים: {"; ".join(f["items"]) or "לא צוינו"}.'
    return ev["title"], ""


def build(con, day, use_ai=True, out_dir="out"):
    evs = E.for_day(con, day)
    ai_on = use_ai and summarize.available()
    cards, details, more_sessions, published, cancelled = [], [], [], [], []
    tokens = [0, 0]
    ai_errors = []
    for i, ev in enumerate(evs):
        s = None
        if ai_on:
            try:
                s = summarize.summarize(con, ev)
            except Exception as e:  # spend limit reached, network error, bad answer: fall back to official data
                ai_errors.append(f"{ev['title'][:60]}: {type(e).__name__}")
        if s and "_meta" in s:
            tokens[0] += s["_meta"]["input_tokens"]; tokens[1] += s["_meta"]["output_tokens"]
        title, summary = fallback_card(ev)
        ai_card = bool(s and s.get("card"))
        if ai_card:
            title, summary = s["card"]["title"], s["card"]["summary"]
        item = dict(id=f"ev-{ev['entity_id']}", ev=ev, title=title, summary=summary, ai=ai_card, s=s or {},
                    kicker={"bill_vote": " · ".join(x for x in ["חקיקה", ev.get("stage", ""),
                                                         f'הצעה {ev["facts"]["subtype"]}' if ev["facts"].get("subtype") else ""] if x), "plenum_vote": "מליאה · הצבעה",
                            "committee_session": "ועדות · " + ("החלטת ועדה" if ev["importance"] >= 45 else "ישיבה"),
                            "published": "פורסם היום", "status_change": "שינוי סטטוס"}.get(ev["kind"], ""))
        if ev["kind"] == "published":
            published.append(item)
        elif ev["kind"] == "committee_session" and ev["facts"]["cancelled"]:
            cancelled.append(item)
        elif ev["kind"] == "committee_session" and ev["importance"] < 45 and not (s and s.get("card")):
            more_sessions.append(item)
        else:
            cards.append(item)
        if s and s.get("detail"):
            details.append(item)
    env = Environment(loader=FileSystemLoader(os.path.join(os.path.dirname(__file__), "templates")),
                      autoescape=select_autoescape(["html"]))
    import re as _re
    env.tests["search"] = lambda v, pat: bool(_re.search(pat, v or ""))
    page = env.get_template("brief.html").render(
        day=day, heb_date=heb_date(day), cards=cards, details=details, more_sessions=more_sessions,
        published=published, cancelled=cancelled, ai_on=ai_on, tokens=tokens, ai_errors=ai_errors,
        generated=dt.datetime.now().strftime("%d.%m.%Y %H:%M"))
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"brief-{day}.html")
    open(path, "w").write(page)
    return path
