# סקירת הכנסת

סקירה יומית של פעילות הכנסת, מבוססת על המאגרים הרשמיים של הכנסת (OData V4) ועל המסמכים שהיא מפרסמת.

## מה יש כאן
- `knesset_brief/sync.py` – משיכה מצטברת של נתונים מהכנסת למסד נתונים מקומי (SQLite).
- `knesset_brief/events.py` – גזירת אירועי היום: הצבעות במליאה, ישיבות ועדה, מסמכים שפורסמו, שינויי סטטוס.
- `knesset_brief/docs.py` – הורדת מסמכים והמרה לטקסט.
- `knesset_brief/prompts.py` – ההוראות לכתיבת הסיכומים (כללי ניטרליות, מבנה הכרטיס). לכל שינוי בהן מעדכנים את `PROMPT_VERSION`.
- `knesset_brief/summarize.py` – איסוף מקורות לכל אירוע, קריאה למודל ובדיקת ציטוטים: טענה שהציטוט שלה לא נמצא במקור נפסלת.
- `knesset_brief/brief.py` + `templates/` – הפקת עמוד הסקירה.

## הרצה
```
pip install -r requirements.txt
python run.py sync --since 2026-11-01T00:00:00Z
python run.py brief 2026-12-09 --no-ai
```
סיכומי AI דורשים משתנה סביבה `ANTHROPIC_API_KEY`. בלעדיו הסקירה נבנית מהנתונים הרשמיים בלבד.
