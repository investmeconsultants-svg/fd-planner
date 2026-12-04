"""Read finance company FD rates (AER paid at maturity) and write docs/v2/finance_live.json.

Run by GitHub every hour (.github/workflows/update-finance.yml).  Locally:  python update_finance.py
If a company cannot be read, its last good rates are kept and marked stale.
"""
import datetime
import json
import os
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).parent
SOURCES = pathlib.Path(os.environ.get("FD_SOURCES", HERE / "finance_sources.json"))
OUT = pathlib.Path(os.environ.get("FD_OUT", HERE / "docs" / "v2" / "finance_live.json"))
DEBUG = OUT.with_name("finance_debug.txt")
WANT = {"1", "3", "6", "9", "12", "13", "15", "18", "24", "25", "30", "36", "48", "60", "100d", "200d"}
AER_HEAD = re.compile(r"a\.?\s?e\.?\s?r|effective", re.I)


def clean(s):
    return " ".join(str(s).split())


def tenure(cell, bare_months=False):
    c = clean(cell).lower()
    m = re.match(r"^0*(\d+)\s*(months?|mths?|mos?)\b", c)
    if m:
        n = int(m.group(1))
        return str(n) if str(n) in WANT else None
    m = re.match(r"^0*(\d+)\s*(years?|yrs?)\b", c)
    if m:
        n = int(m.group(1)) * 12
        return str(n) if str(n) in WANT else None
    m = re.match(r"^0*(\d+)\s*days?\b", c)
    if m:
        k = m.group(1) + "d"
        return k if k in WANT else None
    if bare_months:
        m = re.fullmatch(r"0*(\d+)", c)
        if m and m.group(1) in WANT:
            return m.group(1)
    return None


def number(cell):
    m = re.search(r"(\d+(?:\.\d+)?)", clean(cell))
    if not m:
        return None
    v = float(m.group(1))
    return v if 0.5 <= v <= 25 else None


def tenor_years(k):
    return int(k[:-1]) / 365 if k.endswith("d") else int(k) / 12


def consistent(aer, nom, k, tol=0.12):
    """True if the nominal rate (simple, paid at maturity) gives this AER for this tenure."""
    try:
        t = tenor_years(k)
        return abs(((1 + nom / 100 * t) ** (1 / t) - 1) * 100 - aer) <= tol
    except Exception:
        return False


def nominal_col(cfg):
    """Column holding the nominal rate paid at maturity: normally the one just left of the AER column."""
    if "nom_col" in cfg:
        return cfg["nom_col"]
    col = cfg.get("col", -1)
    return col - 1


def pick(row, col):
    i = col if col >= 0 else len(row) + col
    return row[i] if 0 <= i < len(row) else None


def parse_table(rows, cfg):
    """rows: list of rows (list of cell texts). Returns ({tenure: rate}, problem or None)."""
    out, problem = parse_table_col(rows, cfg, cfg.get("col", -1))
    return out, problem


def parse_nominal(rows, cfg, aer):
    """The company's own nominal rate for each tenure, kept only where it agrees with the AER."""
    ncol = nominal_col(cfg)
    if ncol == cfg.get("col", -1):
        return {}
    nom, _ = parse_table_col(rows, dict(cfg, skip_header_check=True), ncol)
    return {k: v for k, v in nom.items() if k in aer and consistent(aer[k], v, k)}


def parse_table_col(rows, cfg, col):
    bare = cfg.get("bare_months", False)
    header_ok = bool(cfg.get("skip_header_check"))
    out, seen_data = {}, False
    for r in rows:
        if not r:
            continue
        t = tenure(r[0], bare)
        if t is None:
            if not seen_data and not header_ok:
                h = pick(r, col)
                if h and AER_HEAD.search(h):
                    header_ok = True
            continue
        seen_data = True
        cell = pick(r, col)
        v = number(cell) if cell is not None else None
        if v is not None and t not in out:
            out[t] = v
    if out and not header_ok:
        return {}, "the chosen column heading does not say AER"
    return out, None


def parse_text(text, cfg):
    """Fallback for pages that have no <table>: read the visible text line by line.
    A line that starts a period (e.g. 12 Months) opens a row; the % values after it are its cells."""
    lines = [clean(x) for x in re.split(r"[\n\r\t]+", text) if clean(x)]
    start = 0
    if cfg.get("ctx"):
        pat = re.compile(cfg["ctx"], re.I)
        for i, l in enumerate(lines):
            if pat.search(l):
                start = i
                break
        else:
            return {}
    col = cfg.get("text_col", -1)
    rows, cur = [], None
    parse_text.last_nominal = {}
    for l in lines[start:]:
        t = tenure(l, cfg.get("bare_months", False))
        if t is not None and not re.search(r"%", l.split()[0] if l.split() else ""):
            cur = [t, []]
            rows.append(cur)
            vals = re.findall(r"(\d+(?:\.\d+)?)\s*%", l)
            cur[1] += [float(v) for v in vals]
        elif cur is not None and re.search(r"\d\s*%", l):
            cur[1] += [float(v) for v in re.findall(r"(\d+(?:\.\d+)?)\s*%", l)]
        elif cur is not None and re.fullmatch(r"[-\u2013\u2014 ]*|[\d,.]+|rs\.?\s*[\d,]+.*", l, re.I):
            continue
        elif len(rows) >= 3:
            break
    out, nom = {}, {}
    for t, v in rows:
        if v and (-len(v) <= col < len(v)) and 0.5 <= v[col] <= 25 and t not in out:
            out[t] = v[col]
            j = col - 1
            if -len(v) <= j < len(v) and 0.5 <= v[j] <= 25 and consistent(v[col], v[j], t):
                nom[t] = v[j]
    parse_text.last_nominal = nom
    return out


JS = """() => {
  const heads = [...document.querySelectorAll('h1,h2,h3,h4,h5,h6,button,summary,[role=tab],strong,caption,legend')];
  return [...document.querySelectorAll('table')].map(t => {
    let ctx = '';
    for (const h of heads) { if (h.compareDocumentPosition(t) & 4) ctx = (h.innerText || h.textContent || '').trim().slice(0, 100); }
    return {ctx, rows: [...t.querySelectorAll('tr')].map(tr => [...tr.children].map(c => c.innerText || c.textContent || ''))};
  });
}"""


READ_NOMINAL = {}


def read_company(browser, cfg):
    page = browser.new_page(
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        viewport={"width": 1366, "height": 900}, locale="en-GB")
    notes = []
    try:
        page.goto(cfg["url"], wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        try:
            page.wait_for_selector("table", timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(2000)
        tables = page.evaluate(JS)
        pat = re.compile(cfg["ctx"], re.I) if cfg.get("ctx") else None
        tried = [t for t in tables if (not pat or pat.search(clean(t["ctx"])))]
        for t in tried:
            rates, problem = parse_table(t["rows"], cfg)
            if len(rates) >= 3:
                nom = parse_nominal(t["rows"], cfg, rates)
                if cfg.get("extra_ctx"):
                    xp = re.compile(cfg["extra_ctx"], re.I)
                    xcfg = dict(cfg, skip_header_check=True, col=cfg.get("extra_col", cfg.get("col", -1)))
                    for x in tables:
                        if x is t or not xp.search(clean(x["ctx"])):
                            continue
                        xr, _ = parse_table(x["rows"], xcfg)
                        xn = parse_nominal(x["rows"], xcfg, xr)
                        added = [k for k in xr if k not in rates]
                        for k in added:
                            rates[k] = xr[k]
                            if k in xn:
                                nom[k] = xn[k]
                        notes.append("extra table '%s': added tenures %s" % (clean(x["ctx"])[:40], ", ".join(added) or "none"))
                notes.append("nominal read for %d of %d tenures" % (len(nom), len(rates)))
                READ_NOMINAL[cfg["name"]] = nom
                for r in t["rows"][:3]:
                    notes.append("    row: " + " | ".join(clean(c)[:22] for c in r))
                return rates, None, notes
            notes.append("table '%s': %s" % (clean(t["ctx"])[:60], problem or "only %d tenures" % len(rates)))
        if not tried:
            try:
                body = page.evaluate("() => document.body.innerText")
                rates = parse_text(body, cfg)
                if len(rates) >= 3:
                    notes.append("read from page text (no table)")
                    READ_NOMINAL[cfg["name"]] = dict(parse_text.last_nominal)
                    return rates, None, notes
                notes.append("page title: %s; visible text %d characters; start: %s" % (
                    clean(page.title())[:80], len(body), clean(body)[:160]))
            except Exception as e:
                notes.append("text fallback failed: " + str(e)[:80])
            notes.append("no table matched heading '%s' (%d tables on the page)" % (cfg.get("ctx"), len(tables)))
            for t in tables[:4]:
                notes.append("  seen table under: " + clean(t["ctx"])[:60])
        return {}, "No usable rates table found", notes
    except Exception as e:
        return {}, "Page failed to load: " + str(e)[:100], notes
    finally:
        page.close()


def main():
    from playwright.sync_api import sync_playwright
    cfgs = json.loads(SOURCES.read_text(encoding="utf-8"))["companies"]
    try:
        old = json.loads(OUT.read_text(encoding="utf-8")).get("finance", {})
    except Exception:
        old = {}
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    result, dbg = {}, []
    with sync_playwright() as p:
        br = p.chromium.launch(headless=True)
        for cfg in cfgs:
            rates, err, notes = read_company(br, cfg)
            prev = old.get(cfg["name"], {})
            if rates:
                nom = READ_NOMINAL.get(cfg["name"], {})
                entry = {"rates": {k: dict({"rate": v, "basis": "AER"}, **({"nominal": nom[k]} if k in nom else {})) for k, v in rates.items()},
                         "read_at": now, "stale": False, "error": None}
                dbg.append("== %s == ok, %d tenures" % (cfg["name"], len(rates)))
            elif prev.get("rates"):
                entry = {"rates": prev["rates"], "read_at": prev.get("read_at", now), "stale": True, "error": err}
                dbg.append("== %s == FAILED, kept old read: %s" % (cfg["name"], err))
            else:
                entry = {"rates": {}, "read_at": None, "stale": False, "error": err}
                dbg.append("== %s == FAILED: %s" % (cfg["name"], err))
            dbg += ["   " + n for n in notes]
            entry.update(rating=cfg.get("rating", ""), source=cfg["url"])
            result[cfg["name"]] = entry
            print("%-30s %s" % (cfg["name"], ("%d tenures" % len(entry["rates"])) + (" (old)" if entry["stale"] else "") if entry["rates"] else "-"))
        br.close()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"fetched_at": now, "finance": result}, indent=1), encoding="utf-8")
    DEBUG.write_text("\n".join(dbg), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
