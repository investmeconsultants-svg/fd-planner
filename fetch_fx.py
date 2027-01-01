"""Exchange rate reader (V2 test). Writes fx_rates.json next to this file."""
import json, re, datetime
from pathlib import Path

from fetch_rates import UA

OUT = Path(__file__).parent / "docs" / "v2" / "fx_rates.json"
SL = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
CURRENCIES = {"USD": ("US DOLLAR", "USD"), "GBP": ("STERLING", "BRITISH POUND", "GBP"),
              "EUR": ("EURO", "EUR"), "AUD": ("AUSTRALIAN", "AUD")}
ALL6 = {"notes": (0, 1), "cheques": (2, 3), "tt": (4, 5)}
TT = {"tt": (0, 1)}
# bank: (url, numbers expected in a currency row, column positions)
BANKS = {
    "Commercial Bank": ("https://www.combank.lk/rates-tariff", 6, ALL6),
    "DFCC Bank": ("https://www.dfcc.lk/rates-and-tariff/exchange-rates", 5,
                  {"notes": (1, 4), "cheques": (0, 3), "tt": (2, 3)}),
    "NSB": ("https://www.nsb.lk/rates-tarriffs/nsb-exchange-rates/", 4, {"notes": (1, 3), "tt": (0, 2)}),
    "HNB": ("https://www.hnb.lk/exchange-rates", 2, TT),
    "NDB": ("https://www.ndbbank.com/rates/exchange-rates", 6, ALL6),
    "Seylan": ("https://www.seylan.lk/exchange-rates", 7, ALL6),
    "Nations Trust": ("https://www.nationstrust.com/exchange-rates", 7, ALL6),
    "Union Bank": ("https://www.unionb.com/exchange-rates/", 2, TT),
    "SDB": ("https://www.sdb.lk/en/rates", 2, {"other": (0, 1)}),
}

def number(text):
    t = text.replace(",", "").strip()
    return float(t) if re.fullmatch(r"\d+(\.\d+)?|-", t) and t != "-" else None

def parse(bank, rows):
    """rows: list of rows, each a list of cell texts."""
    result = {}
    for cells in rows:
        label = " ".join(c for c in cells if number(c) is None).upper()
        code = next((k for k, names in CURRENCIES.items() if any(n in label for n in names)), None)
        nums = [number(c) for c in cells if number(c) is not None]
        if not code or code in result:
            continue
        _, count, cols = BANKS[bank]
        if len(nums) == count:
            result[code] = {k: [nums[i] or None, nums[j] or None] for k, (i, j) in cols.items()}
    return result

def parse_blocks(text):
    """Seylan layout: a currency heading, then Notes, Cheques and Transfers lines."""
    text = " ".join(text.split())
    n = r"\s*([\d,]+\.\d+)\s*"
    block = (r"Currency Notes" + n + n + r"Traveller.{0,30}?Drafts" + n + n +
             r"Telegraphic\s*Transfers" + n + n)
    result, last = {}, 0
    for m in re.finditer(block, text, re.I):
        head = text[max(last, m.start() - 160):m.start()]
        last = m.end()
        codes = re.findall(r"\b[A-Z]{3}\b", head)   # the code nearest the figures
        code = codes[-1] if codes and codes[-1] in CURRENCIES else None
        if code:
            v = [number(x) for x in m.groups()]
            result[code] = {"notes": v[0:2], "cheques": v[2:4], "tt": v[4:6]}
    return result

def read_seylan(page):
    """Each currency is a drop-down: open them one at a time and read what shows."""
    rates = parse_blocks(page.evaluate("document.body.textContent"))
    for code, name in (("USD", "US Dollar"), ("GBP", "Sterling Pound"),
                       ("EUR", "Euro"), ("AUD", "Australian Dollar")):
        if code in rates:
            continue
        try:
            page.get_by_text(name, exact=True).first.click(timeout=8000)
            page.wait_for_timeout(2000)
        except Exception as e:
            print("  could not open", name, str(e).splitlines()[0])
        found = parse_blocks(page.inner_text("body"))
        if code in found:
            rates[code] = found[code]
    return rates

def main():
    from playwright.sync_api import sync_playwright
    data = json.loads(OUT.read_text()) if OUT.exists() else {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for bank, (url, _, _) in BANKS.items():
            rows = []
            try:
                page = browser.new_page(user_agent=UA, viewport={"width": 1366, "height": 900})
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_function("/US ?D|USD/i.test(document.body.textContent)", timeout=30000)
                page.wait_for_timeout(3000)
                rows = page.eval_on_selector_all("tr", """trs => trs.map(tr =>
                    [...tr.cells].map(c => (c.textContent.trim() + ' ' +
                    [...c.querySelectorAll('img')].map(i => i.alt).join(' ')).trim()))""")
                rates = parse(bank, rows)
                if not rates and bank == "Seylan":
                    rates = read_seylan(page)
                if not rates:
                    raise ValueError("no rate rows matched")
                date = re.search(r"(?:as (?:at|of)|updated(?: on)?|effective date)\s*:?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|\d{1,2} \w+ \d{4})",
                                 page.inner_text("body"), re.I)
                data[bank] = {"rates": rates, "ok": True, "bank_date": date.group(1) if date else None,
                              "read_at": datetime.datetime.now(SL).isoformat(timespec="minutes"), "url": url}
                print("OK  ", bank, rates)
            except Exception as e:
                data.setdefault(bank, {"rates": {}, "url": url})["ok"] = False
                print("FAIL", bank, e)
                print("  rows seen:", len(rows), [r for r in rows if "USD" in " ".join(r).upper() or "DOLLAR" in " ".join(r).upper()][:3])
        browser.close()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=2))

if __name__ == "__main__":
    main()
