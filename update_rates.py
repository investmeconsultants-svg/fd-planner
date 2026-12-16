"""Reads every bank in banks.json and writes docs/rates.json (used by the hosted page).

Run by GitHub Actions every hour. If a bank fails this time but was read before,
the old rate is kept and marked 'stale' so the page does not go blank.
"""
import datetime
import json
import pathlib
import random
import time

from playwright.sync_api import sync_playwright

import fetch_rates as f

HERE = pathlib.Path(__file__).parent
OUT = HERE / "docs" / "rates.json"
DBG = HERE / "docs" / "debug_rows.txt"


def main():
    old = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8")).get("banks", {})
        except Exception:
            old = {}
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    result, dbg = {}, []
    with sync_playwright() as p:
        br = p.chromium.launch(headless=True)
        for b in f.load_banks():
            prev = old.get(b["name"], {})
            if b.get("daily") and prev.get("tried_at"):
                try:
                    hrs = (datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(prev["tried_at"])).total_seconds() / 3600
                except Exception:
                    hrs = 99
                if hrs < 20:     # this bank is read once a day; keep what we have
                    result[b["name"]] = prev
                    print("%-16s kept (read once a day, last visit %.1f hours ago)" % (b["name"], hrs))
                    continue
            time.sleep(random.uniform(2, 6))   # small pause between banks
            r = None
            for attempt in range(3):   # a bank that blocks us for one visit often answers a minute later
                try:
                    r = f.read_bank(br, b)
                except Exception as e:
                    r = {"rates": {"3": None, "6": None, "12": None}, "error": "Scraper error: " + str(e)[:120], "debug": []}
                if any(r["rates"].values()):
                    break
                if attempt < 2:
                    time.sleep(45)
            ok = any(r["rates"].values())
            entry = {"rates": r["rates"], "error": r["error"], "url": b["url"], "read_at": now if ok else None, "tried_at": now}
            if not ok and prev.get("read_at"):
                entry.update(rates=prev["rates"], read_at=prev["read_at"], stale=True)
            result[b["name"]] = entry
            dbg.append("== %s == %s" % (b["name"], r["error"] or "ok"))
            dbg += r["debug"]
            print("%-16s" % b["name"], *[("%s%%" % r["rates"][m]["rate"]) if r["rates"][m] else "-" for m in ("3", "6", "12")], r["error"] or "")
        br.close()
    OUT.write_text(json.dumps({"fetched_at": now, "banks": result}, indent=1), encoding="utf-8")
    DBG.write_text("\n".join(dbg), encoding="utf-8")


if __name__ == "__main__":
    main()
