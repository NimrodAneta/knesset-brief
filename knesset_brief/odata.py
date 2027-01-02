"""Small helper for the Knesset OData V4 API: paging, retries, throttling."""
import json, time, urllib.error, urllib.parse, urllib.request, sys

BASE = "https://knesset.gov.il/OdataV4/ParliamentInfo/"
USER_AGENT = "KnessetBrief/1.0 (+https://nimrodaneta.github.io/knesset-brief/; contact: nimrodaneta@gmail.com)"


def get(url, tries=4):
    for i in range(tries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:300].replace("\n", " ")
            # A WAF/access denial (e.g. the Knesset firewall's 481) will not clear
            # within seconds; fail fast with the reason instead of retrying blindly.
            if e.code not in (408, 429) and e.code < 500:
                raise RuntimeError(f"Knesset OData HTTP {e.code}: {body}") from e
            if i == tries - 1:
                raise RuntimeError(f"Knesset OData HTTP {e.code}: {body}") from e
            time.sleep(2 ** i)
        except Exception:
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
