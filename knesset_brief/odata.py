"""Small helper for the Knesset OData V4 API: paging, retries, throttling."""
import json, time, urllib.parse, urllib.request, sys

BASE = "https://knesset.gov.il/OdataV4/ParliamentInfo/"


def get(url, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return json.load(r)
        except Exception as e:  # noqa
            if i == tries - 1:
                raise
            time.sleep(2 ** i)


def fetch(entity, **params):
    """Fetch all rows of an entity, following @odata.nextLink."""
    q = urllib.parse.urlencode({f"${k}": v for k, v in params.items()}, quote_via=urllib.parse.quote)
    url = BASE + entity + ("?" + q if q else "")
    rows = []
    while url:
        d = get(url)
        rows += d.get("value", [])
        url = d.get("@odata.nextLink")
        time.sleep(0.5)
    return rows


if __name__ == "__main__":
    ent = sys.argv[1]
    params = dict(a.split("=", 1) for a in sys.argv[2:])
    json.dump(fetch(ent, **params), sys.stdout, ensure_ascii=False, indent=1)
