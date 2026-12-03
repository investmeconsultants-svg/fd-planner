"""Read the weekly Treasury bill auction results (91, 182, 364 days) and write docs/tbill_auction_live.json.

Main source: the Public Debt Management Office list of auction press releases,
  https://www.treasury.gov.lk/web/result-treasury-bills/section/<year>
Backup source: the Central Bank of Sri Lanka press release PDF (filename pattern below).

Run by GitHub (.github/workflows/update-tbill.yml).  Locally:  python update_tbill_auction.py
The Central Bank publishes each auction as a PDF named
  press_YYYYMMDD_treasury_bill_auction_held_on_D_Month_YYYY_e.pdf
so the script tries the last 35 days.  If nothing new is found, the old reading is kept.
"""
import datetime
import io
import json
import os
import pathlib
import re
import sys
import urllib.request

HERE = pathlib.Path(__file__).parent
OUT = pathlib.Path(os.environ.get("TB_OUT", HERE / "docs" / "tbill_auction_live.json"))
DEBUG = OUT.with_name("tbill_auction_debug.txt")
BASE = os.environ.get("TB_BASE", "https://www.cbsl.gov.lk/sites/default/files/cbslweb_documents/press/pr/")
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
LIST = os.environ.get("TB_LIST", "https://www.treasury.gov.lk/web/result-treasury-bills/section/%d")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
NUM = re.compile(r"(?<![\d.])\d{1,2}\.\d{2}(?![\d.])")


def url_for(d):
    return "%spress_%s_treasury_bill_auction_held_on_%d_%s_%d_e.pdf" % (BASE, d.strftime("%Y%m%d"), d.day, MONTHS[d.month - 1].lower(), d.year)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def pdf_text(data):
    from pypdf import PdfReader
    return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)


def list_candidates(year, dbg):
    """Auction press releases on the Treasury page, newest first: [(date, url)]."""
    try:
        html = fetch(LIST % year).decode("utf-8", "ignore")
    except Exception as e:
        dbg.append("list page %d: %s" % (year, str(e)[:80]))
        return []
    out = []
    hits = list(re.finditer(r'href="([^"]*api/file/[0-9a-fA-F-]{36})"[^>]*>', html))
    for i, m in enumerate(hits):
        lo = hits[i - 1].end() if i else max(0, m.start() - 400)
        close = html.find("</a>", m.end())
        region = re.sub(r"<[^>]+>", " ", html[lo: (close if close > 0 else m.end() + 120)])
        region = re.sub(r"\s+", " ", region)
        ts = list(re.finditer(r"AUCTION\s+HELD\s+(?:ON\s+)?(\d{1,2})\s+([A-Za-z]+)\s+(20\d\d)", region, re.I))
        if not ts:
            continue
        t = ts[-1]
        if "sinhala" in region[t.end():].lower():
            continue
        try:
            d = datetime.date(int(t.group(3)), [x.lower() for x in MONTHS].index(t.group(2).lower()) + 1, int(t.group(1)))
        except Exception:
            continue
        u = m.group(1).replace("http://www.treasury", "https://www.treasury").replace("http://treasury", "https://treasury")
        if (d, u) not in out:
            out.append((d, u))
    dbg.append("list page %d: %d press releases found" % (year, len(out)))
    return out


def parse(text):
    """Return {91: yield, 182: yield, 364: yield} for the current auction, or {}."""
    flat = re.sub(r"[ \t]+", " ", text)
    out, prev = {}, {}
    for mat in (91, 182, 364):
        m = re.search(r"(?<![\d,.])%d(?![\d,.])[\s\S]{0,400}?(LKA\w+)([\s\S]{0,200})" % mat, flat)
        if not m:
            continue
        # keep to this row only: stop at the next maturity row or the Total line
        row = re.split(r"\n\s*(?:91|182|364|Total)\b", m.group(2))[0]
        nums = [float(x) for x in NUM.findall(row)]
        nums = [x for x in nums if 0 < x < 40]
        if nums:
            out[mat] = nums[-2] if len(nums) >= 2 else nums[-1]
            prev[mat] = nums[-1]
    return out, prev


def main():
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        old = json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:
        old = {}
    history = old.get("history", [])
    seen = {h["date"] for h in history}
    dbg = []
    today = now.date()
    cands = list_candidates(today.year, dbg)
    if today.month == 1:
        cands += list_candidates(today.year - 1, dbg)
    tried = set()
    for d, u in cands[:14]:
        if d.isoformat() in seen or d.isoformat() in tried:
            continue
        try:
            cur, prev = parse(pdf_text(fetch(u)))
        except Exception as e:
            dbg.append("%s  %s" % (d, str(e)[:80]))
            continue
        dbg.append("%s  read %s from %s" % (d, cur, u))
        if len(cur) == 3:
            history.append({"date": d.isoformat(), "yields": {str(k): v for k, v in cur.items()}, "source": u})
            seen.add(d.isoformat())
    for back in ([] if cands else range(0, 36 if not history else 12)):
        d = today - datetime.timedelta(days=back)
        if d.weekday() > 4 or d.isoformat() in seen:
            continue
        u = url_for(d)
        try:
            text = pdf_text(fetch(u))
        except Exception as e:
            dbg.append("%s  %s" % (d, str(e)[:80]))
            continue
        cur, prev = parse(text)
        dbg.append("%s  read %s from %s" % (d, cur, u))
        if len(cur) == 3:
            history.append({"date": d.isoformat(), "yields": {str(k): v for k, v in cur.items()}, "source": u})
            seen.add(d.isoformat())
        else:
            dbg.append("    text start: " + re.sub(r"\s+", " ", text)[:200])
    history.sort(key=lambda h: h["date"], reverse=True)
    history = history[:12]
    result = {"fetched_at": now.isoformat(timespec="seconds"), "history": history,
              "latest": history[0] if history else None, "stale": not history or (today - datetime.date.fromisoformat(history[0]["date"])).days > 10}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1), encoding="utf-8")
    DEBUG.write_text("\n".join(dbg[-60:]), encoding="utf-8")
    print("latest:", result["latest"]["date"] if history else "none", result["latest"]["yields"] if history else "")


if __name__ == "__main__":
    sys.exit(main())
