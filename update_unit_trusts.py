"""Read unit trust returns from dealer websites and write docs/unit_trusts_live.json.

Run by GitHub every hour (.github/workflows/update-unit-trusts.yml).  Locally:  python update_unit_trusts.py
A fund that cannot be read keeps its last good return and is marked stale.
The return is the first percentage that follows the fund name on the page, before the next fund name.
"""
import datetime
import json
import os
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).parent
SOURCES = pathlib.Path(os.environ.get("UT_SOURCES", HERE / "unit_trust_sources.json"))
OUT = pathlib.Path(os.environ.get("UT_OUT", HERE / "docs" / "unit_trusts_live.json"))
DEBUG = OUT.with_name("unit_trusts_debug.txt")
PCT = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d{1,2})?)\s*%")
BASIS = [
    (re.compile(r"non[\s-]*annuali[sz]ed", re.I), "non-annualized year to date"),
    (re.compile(r"annuali[sz]ed\s+(?:ytd|year)", re.I), "annualized year to date"),
    (re.compile(r"(?:last|past)\s+30\s+days?|30[\s-]*day", re.I), "30-day annualized"),
    (re.compile(r"7[\s-]*day", re.I), "7-day current yield"),
    (re.compile(r"annuali[sz]ed", re.I), "annualized"),
]
DATE = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](20\d\d)|(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(20\d\d)", re.I)
MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}


def iso_date(text):
    m = DATE.search(text)
    if not m:
        return ""
    try:
        if m.group(1):
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        else:
            d, mo, y = int(m.group(4)), MONTHS[m.group(5)[:3].lower()], int(m.group(6))
        return datetime.date(y, mo, d).isoformat()
    except Exception:
        return ""


def read_funds(text, funds):
    """Return {key: (return, basis, as_at)} for the funds found in the page text."""
    spans = []
    for f in funds:
        for m in re.finditer(f["match"], text, re.I):
            spans.append((m.start(), m.end(), f))
    spans.sort(key=lambda s: s[0])
    found = {}
    for i, (a, b, f) in enumerate(spans):
        end = spans[i + 1][0] if i + 1 < len(spans) else len(text)
        seg = text[b:min(end, b + 500)]
        if f["key"] in found:
            continue
        m = PCT.search(seg)
        if not m:
            continue
        val = float(m.group(1))
        if not 0 < val < 40:
            continue
        basis = f.get("basis", "")
        for pat, name in ([] if f.get("force_basis") else BASIS):
            if pat.search(seg):
                basis = name
                break
        found[f["key"]] = (val, basis, iso_date(seg))
    return found


def page_text(browser, url, notes):
    page = browser.new_page(
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        viewport={"width": 1366, "height": 900}, locale="en-GB")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        page.wait_for_timeout(3000)
        for y in (800, 1600, 2400):  # scroll so lazy fund cards load
            page.mouse.wheel(0, y)
            page.wait_for_timeout(500)
        return page.evaluate("() => document.body.innerText")
    except Exception as e:
        notes.append("  %s failed to load: %s" % (url, str(e)[:100]))
        return ""
    finally:
        page.close()


def main():
    from playwright.sync_api import sync_playwright
    pages = json.loads(SOURCES.read_text(encoding="utf-8"))["pages"]
    try:
        old = json.loads(OUT.read_text(encoding="utf-8")).get("funds", {})
    except Exception:
        old = {}
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    result, dbg = {}, []
    with sync_playwright() as p:
        br = p.chromium.launch(headless=True)
        started = datetime.datetime.now()
        for pg in pages:
            over = (datetime.datetime.now() - started).total_seconds() > 420
            want = {f["dealer"] + "|" + f["key"]: f for f in pg["funds"]}
            want = {k: f for k, f in want.items() if not (k in result and result[k].get("return") is not None and not result[k].get("stale"))}
            if not want:
                continue
            got, notes = {}, []
            for url in ([] if over else pg["urls"]):
                try:
                    text = page_text(br, url, notes)
                    found = read_funds(text, list(want.values()))
                except Exception as e:
                    notes.append("  %s error: %s" % (url, str(e)[:100]))
                    continue
                notes.append("  %s: %d characters, read %s" % (url, len(text), ", ".join(found) or "nothing"))
                if not found:
                    notes.append("    start: " + re.sub(r"\s+", " ", text)[:200])
                for key, v in found.items():
                    got[pg["funds"][0]["dealer"] + "|" + key] = v
                if all(k in got for k in want):
                    break
            if over:
                notes.append("  skipped: time limit reached, old reads kept")
            dbg.append("== " + ", ".join(want) + " ==")
            dbg += notes
            for k, f in want.items():
                prev = old.get(k, {})
                if k in got:
                    val, basis, as_at = got[k]
                    result[k] = {"return": val, "basis": basis, "as_at": as_at, "read_at": now, "stale": False}
                    print("%-45s %.2f%% (%s)" % (k, val, basis))
                elif prev.get("return") is not None:
                    result[k] = dict(prev, stale=True)
                    print("%-45s old read kept" % k)
                else:
                    result.setdefault(k, {"return": None, "stale": False})
                    print("%-45s -" % k)
        br.close()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"fetched_at": now, "funds": result}, indent=1), encoding="utf-8")
    DEBUG.write_text("\n".join(dbg), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
