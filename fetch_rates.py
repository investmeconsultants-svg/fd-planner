"""Read 1, 3, 6, 9, 12, 24, 36, 48, 60 month and 100/200 day FD rates from bank pages (AER when the page gives one).

Used by app.py:  python fetch_rates.py --one "Bank name"   -> prints JSON for that bank
Standalone:      python fetch_rates.py                    -> reads all banks, writes rates.json + debug_rows.txt
"""
import datetime
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).parent
PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
TENORS = ["1", "3", "6", "9", "12", "13", "15", "18", "24", "25", "30", "36", "48", "60", "100d", "200d"]
LABEL = re.compile(
    r"^\W*(?:fd|f\.d\.|fixed deposits?|term deposits?|term|rdb\s*max\s*fd)?\W*(?<![\d.])(\d{1,3})\s*(days?|months?|mths?|mos?|years?|yrs?)\b", re.I)
BARE = re.compile(r"^\W*(03|06|09|12|24|36|48|60|3|6|9)\W*$")
EXPAND = {"Pan Asia"}   # banks whose tables use merged header cells (colspan)
PAYWORD = re.compile(r"(maturity|monthly|quarterly|bi-?annual|annual|semi)", re.I)
SKIP = re.compile(r"triple|senior|pension|staff|minor|children", re.I)


def tenor_key(n, unit):
    n, u = int(n), unit.lower()
    if u.startswith("d"):
        return {100: "100d", 200: "200d"}.get(n)
    if u.startswith("y"):
        return str(n * 12) if 1 <= n <= 5 else None
    return str(n) if n in (1, 3, 6, 9, 12, 13, 15, 18, 24, 25, 30, 36, 48, 60) else None


OPT = {"prefer": None, "nominal_only": False}


def clean(s):
    return " ".join(str(s).split())


def tenor_years(k):
    return int(k[:-1]) / 365 if k.endswith("d") else int(k) / 12


def consistent(aer, nom, k, tol=0.12):
    """True if the published nominal rate (simple, paid at maturity) gives the published AER for this tenure.
    Guards against picking the wrong column (for example a monthly-payout rate)."""
    try:
        t = tenor_years(k)
        return abs(((1 + nom / 100 * t) ** (1 / t) - 1) * 100 - aer) <= tol
    except Exception:
        return False


def tenure_of(cell, bare_ok=False):
    """Return (tenor key, end_index) for cells like '3 Months', '100 Days', '2 Years', '03'; else (None, 0)."""
    c = clean(cell)
    if len(c) > 60 or SKIP.search(c):
        return None, 0
    m = LABEL.match(c)
    if m:
        k = tenor_key(m.group(1), m.group(2))
        return (k, m.end()) if k else (None, 0)
    if bare_ok and BARE.match(c):
        return str(int(BARE.match(c).group(1))), len(c)
    return None, 0


def explicit_aer(text):
    t = clean(text)
    m = re.search(r"AER\W{0,6}(\d+(?:\.\d+)?)", t, re.I)       # "(AER 9.31)" / "AER: 9.31%"
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*%?\s*\(?\s*(?:AER|effective)", t, re.I)  # "7.64%(AER)"
    if m:
        return float(m.group(1))
    return None


def pcts(text):
    return [float(x) for x in PCT.findall(text)]


def num(text):
    t = clean(text)
    p = pcts(t)
    if p:
        return p[0]
    m = re.fullmatch(r"(\d{1,2}(?:\.\d{1,3})?)", t)
    return float(m.group(1)) if m else None


def role(h):
    h = h.lower()
    if re.search(r"\baer\b|a\.e\.r|effective|annual equivalent", h):
        return "aer"
    if "monthly" in h:
        return "monthly"
    if re.search(r"maturity|end of|at the end|annual", h):
        return "maturity"
    return ""


def pick_from_cells(cells, roles, heads=None):
    """cells: value cells of one tenure row. Returns (rate, basis) or None."""
    no, pf = OPT["nominal_only"], OPT["prefer"]
    if pf and heads:
        for i, c in enumerate(cells):
            h = heads.get(i, "")
            if re.search(pf, h, re.I) and num(c) is not None and not (no and role(h) == "aer"):
                return num(c), ("AER" if role(h) == "aer" else "nominal")
    if not no:
        for c in cells:
            a = explicit_aer(c)
            if a is not None:
                return a, "AER"
        for i, c in enumerate(cells):
            if roles.get(i) == "aer" and num(c) is not None:
                return num(c), "AER"
    for i, c in enumerate(cells):
        if roles.get(i) == "maturity" and num(c) is not None:
            return num(c), "nominal"
    for i, c in enumerate(cells):
        if roles.get(i) in ("monthly", "aer"):
            continue
        if num(c) is not None and (pcts(c) or roles):
            return num(c), "nominal"
    for c in cells:
        if pcts(c):
            return pcts(c)[0], "nominal"
    return None


DESC = re.compile(r"interest payable|payable|maturity|monthly|quarterly|annually", re.I)


def parse_grouped(rows):
    """Tenure shown once, then one sub-row per payment type (NDB style).
    Takes the 'at Maturity' row (never 'Neos'), AER = the 'effective' column when the header has one."""
    out = {}
    head = " ".join(" ".join(r) for r in rows[:2]).lower()
    effective = bool(re.search(r"effective|aer", head))
    cur = None
    for r in rows:
        if not r:
            continue
        ten, _ = tenure_of(r[0])
        if ten is not None and len(r) > 1 and DESC.search(r[1]):
            cur, desc, vals = ten, r[1], r[2:]
        elif cur and (not clean(r[0]) or DESC.search(r[0])):
            if not clean(r[0]) and len(r) > 1:
                desc, vals = r[1], r[2:]
            else:
                desc, vals = r[0], r[1:]
        else:
            cur = None
            continue
        if "maturity" not in desc.lower() or "neos" in desc.lower() or cur in out:
            continue
        p = [x for c in vals for x in pcts(c)]
        if p:
            out[cur] = (p[-1], "AER") if (effective and len(p) >= 2) else (p[0], "nominal")
    return out

def parse_table(rows):
    out = {}
    if any(tenure_of(r[0])[0] and len(r) > 1 and DESC.search(r[1]) for r in rows if r):
        out = parse_grouped(rows)
        if out:
            return out
    flat = " ".join(" ".join(r) for r in rows[:3]).lower()
    bare_ok = bool(re.search(r"\bmonths?\b", flat))
    # --- layout A: tenure labels down the first column
    roles, heads, hdr_done, is_mat = {}, {}, False, {}
    for r in rows:
        if not r:
            continue
        ten, end = tenure_of(r[0], bare_ok)
        if ten is None and len(r) > 1:
            ten, end = tenure_of(r[1], bare_ok)  # label in second column (after a type column)
            vals = r[2:] if ten else []
        else:
            vals = r[1:] if len(r) > 1 else [clean(r[0])[end:]]
        if ten is None:
            if not hdr_done and all(num(c) is None for c in r[1:]):
                roles = {i - 1: role(c) for i, c in enumerate(r) if i > 0}
                heads = {i - 1: c for i, c in enumerate(r) if i > 0}
            continue
        hdr_done = True
        mat_row = "maturity" in clean(r[0]).lower()
        if ten in out and not (mat_row and not is_mat.get(ten)):
            continue  # first row wins, unless a later "at maturity" row replaces a monthly-paid one
        got = pick_from_cells(vals, roles, heads)
        if got:
            out[ten] = got
            is_mat[ten] = mat_row
    if out:
        return out
    # --- layout B: tenures across a header row, rates in rows below
    for hi, r in enumerate(rows):
        cols = {}
        for i, c in enumerate(r):
            t, _ = tenure_of(c, bare_ok)
            if t and clean(c) and i > 0 or (t and i == 0 and len(r) > 2):
                cols[i] = t
        if len(cols) < 2:
            continue
        body = []
        for r2 in rows[hi + 1:]:
            if sum(1 for i in cols if i < len(r2) and tenure_of(r2[i], bare_ok)[0]) >= 2:
                break
            body.append(r2)
        pay = {}
        for r2 in body:
            if not clean(r2[0] if r2 else "") and sum(1 for c in r2[1:] if PAYWORD.match(clean(c))) >= 2:
                pay = {i: clean(c).lower() for i, c in enumerate(r2)}
                break
        best = {}
        for i, t in cols.items():
            if t not in best or (pay.get(i, "").startswith("maturity") and not pay.get(best[t], "").startswith("maturity")):
                best[t] = i
        for ten, ten_i in best.items():
            if ten in out:
                continue
            aer = mat = first = pref = None
            no, pf = OPT["nominal_only"], OPT["prefer"]
            for r2 in body:
                if ten_i >= len(r2):
                    continue
                cell, lab = r2[ten_i], (r2[0] if r2 else "").lower()
                e = None if no else explicit_aer(cell)
                v = num(cell)
                if pf and v is not None and re.search(pf, lab, re.I) and not (no and role(lab) == "aer"):
                    pref = pref if pref is not None else v
                if e is not None:
                    aer = aer or e
                elif v is not None:
                    if role(lab) == "aer":
                        if not no:
                            aer = aer or v
                    elif "monthly" in lab:
                        continue
                    elif "maturity" in lab:
                        mat = mat or v
                    else:
                        first = first or v
            if pref is not None:
                out[ten] = (pref, "AER" if role((pf or "")) == "aer" else "nominal")
            elif aer is not None:
                out[ten] = (aer, "AER")
            elif mat is not None or first is not None:
                out[ten] = (mat if mat is not None else first, "nominal")
        if out:
            return out
    return out


def parse_page(tables, lines, bank=None):
    OPT["prefer"] = (bank or {}).get("prefer")
    OPT["nominal_only"] = bool((bank or {}).get("nominal_only"))
    """tables: list of tables (list of rows (list of cell text)); lines: body text lines."""
    result = {}
    for t in tables:
        for ten, v in parse_table(t).items():
            result.setdefault(ten, v)
    if len(result) < 3:
        rows = [re.split(r"\t|\s{2,}", clean_line(l)) for l in lines]
        for ten, v in parse_table([r for r in rows if r]).items():
            result.setdefault(ten, v)
    if not result:
        for ten, v in parse_table(rows_from_vertical(lines)).items():
            result.setdefault(ten, v)
    return result


def rows_from_vertical(lines):
    """For pages that are not <table> tags: each cell comes out on its own text line
    ('1 Month (LKR)', '8.00', '8.30', ...). Rebuild rows: a text line starts a row, number lines join it."""
    toks = [clean(l) for l in lines if clean(l)]
    rows, cur = [], None
    for t in toks:
        if num(t) is not None and cur is not None:
            cur.append(t)
        else:
            if cur is not None:
                rows.append(cur)
            cur = [t]
    if cur is not None:
        rows.append(cur)
    out, pend, hdr_added = [], [], False
    for r in rows:
        if len(r) == 1:
            if tenure_of(r[0])[0] is None:
                pend.append(r[0])
            continue
        if not hdr_added and tenure_of(r[0])[0] and len(pend) >= len(r) - 1:
            out.append([""] + pend[-(len(r) - 1):])  # column headings sit just above the first data row
            hdr_added = True
        out.append(r)
    return out


def clean_line(l):
    return l.strip()


JS = """(expand) => {
  const heads = [...document.querySelectorAll('h1,h2,h3,h4,h5,h6,button,summary,[role=tab],strong,caption,legend')];
  const tables = [...document.querySelectorAll('table')].map(t => {
    let ctx = '';
    for (const h of heads) { if (h.compareDocumentPosition(t) & 4) ctx = (h.innerText || h.textContent || '').trim().slice(0, 80); }
    return {ctx, rows: [...t.querySelectorAll('tr')].map(tr => [...tr.children].flatMap(c => { const x = c.innerText || c.textContent || ''; return expand ? Array(c.colSpan || 1).fill(x) : [x]; }))};
  });
  return {tables, text: document.body.innerText};
}"""


UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"


def read_all_frames(page, expand):
    """Read the page and any frames inside it (some banks put their rates table in an iframe)."""
    res = page.evaluate(JS, expand)
    for fr in page.frames[1:]:
        try:
            r2 = fr.evaluate(JS, expand)
            res["tables"] += r2["tables"]
            res["text"] += "\n" + r2["text"]
        except Exception:
            pass
    return res


def read_bank(browser, bank):
    url = bank["url"]
    ctx = browser.new_context(user_agent=UA, viewport={"width": 1366, "height": 900}, locale="en-GB")
    page = ctx.new_page()
    debug = []
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(2500)
        try:
            page.mouse.wheel(0, 3000)  # scroll once, in case the table loads when it comes into view
            page.wait_for_timeout(1500)
        except Exception:
            pass
        res, found = None, {}
        for attempt in range(4):
            res = read_all_frames(page, bank["name"] in EXPAND)
            tabs_ = res["tables"]
            if bank.get("section"):
                pat = re.compile(bank["section"], re.I)
                tabs_ = [t for t in tabs_ if pat.search(t["ctx"])] + [t for t in tabs_ if not pat.search(t["ctx"])]
            found = parse_page([t["rows"] for t in tabs_], res["text"].splitlines(), bank)
            if len(found) >= 3 or attempt == 3:
                break
            # rates may sit behind a tab: click the next fixed-deposit-looking tab and read again
            tabs = page.locator("a, button, li, [role=tab]").filter(has_text=re.compile(r"^\s*(%s)\s*$" % bank.get("tab", r"(fixed|term)\s+deposits?"), re.I))
            try:
                if attempt < tabs.count():
                    tabs.nth(attempt).click(timeout=3000)
                    page.wait_for_timeout(1500)
            except Exception:
                pass
        for t in res["tables"][:6]:
            debug.append("-- table, heading: " + t["ctx"])
            debug += [" | ".join(clean(c) for c in r) for r in t["rows"][:25]]
        if not res["tables"]:
            debug += [l for l in res["text"].splitlines() if re.search(r"month|year", l, re.I)][:30]
        if not found:  # say what the page looked like, so a block or an empty page is easy to spot
            debug.append("-- page title: " + page.title()[:100])
            debug += ["-- first text: " + clean(l)[:120] for l in res["text"].splitlines() if clean(l)][:8]
        nominal = {}
        if any(v[1] == "AER" for v in found.values()):
            # second pass, never picking AER columns: the bank's own nominal rate, paid at maturity
            try:
                nominal = parse_page([t["rows"] for t in tabs_], res["text"].splitlines(),
                                     dict(bank, nominal_only=True, prefer=None))
            except Exception:
                nominal = {}
        rates = {}
        for m in TENORS:
            if m not in found:
                rates[m] = None
                continue
            e = {"rate": found[m][0], "basis": found[m][1]}
            if found[m][1] == "nominal":
                e["nominal"] = found[m][0]
            elif m in nominal and nominal[m][1] == "nominal" and consistent(found[m][0], nominal[m][0], m):
                e["nominal"] = nominal[m][0]
            rates[m] = e
        err = None if found else "No FD rates found on the page"
        return {"rates": rates, "error": err, "debug": debug}
    except Exception as e:
        return {"rates": {m: None for m in TENORS}, "error": "Page failed to load: " + str(e)[:120], "debug": debug}
    finally:
        page.close()
        ctx.close()


def load_banks():
    return json.loads((HERE / "banks.json").read_text(encoding="utf-8"))


def read_one(name):
    from playwright.sync_api import sync_playwright
    bank = next(b for b in load_banks() if b["name"] == name)
    with sync_playwright() as p:
        br = p.chromium.launch(headless=True)
        out = read_bank(br, bank)
        br.close()
    return out


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--one":
        print("@@JSON@@" + json.dumps(read_one(sys.argv[2])))
        sys.exit(0)
    from playwright.sync_api import sync_playwright
    allr, dbg = {}, []
    with sync_playwright() as p:
        br = p.chromium.launch(headless=True)
        for b in load_banks():
            r = read_bank(br, b)
            allr[b["name"]] = r
            dbg.append("== %s == %s" % (b["name"], r["error"] or "ok"))
            dbg += r["debug"]
            print("%-24s" % b["name"], *[("%s%%" % r["rates"][m]["rate"]) if r["rates"][m] else "-" for m in ("3", "6", "12")])
        br.close()
    (HERE / "debug_rows.txt").write_text("\n".join(dbg), encoding="utf-8")
    print("Saved debug_rows.txt")
