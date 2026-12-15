"""Can GitHub's servers download FATF's consolidated assessment ratings tables? (added 15 Dec 2026, session SE-168)

The monthly FATF ratings check runs on Andrzej's Mac only because FATF refused direct downloads of these two
spreadsheets from cloud shells (HTTP 403). GitHub's runners already open fatf-gafi.org pages in headless Chromium
("Fetch sources"). This test does what the Mac task's script does in Chrome: open the ratings page, then fetch both
spreadsheets from inside that page. It prints, per table, the HTTP status, size, the "Updated" stamp in cell A1 and the
number of rows, and exits 1 if either download fails. It never prints or stores the ratings themselves (FATF reserves
its rights; the repository is public).
  pip install playwright==1.48.0 openpyxl && python -m playwright install --with-deps chromium
  python checks/fatf_tables.py
If it passes on GitHub, the monthly check can move off the Mac.
"""
import base64, io, sys

PAGE = "https://www.fatf-gafi.org/en/publications/mutualevaluations/documents/assessment-ratings.html"
TABLE = "/content/dam/fatf-gafi/Global-Network/consolidated-assessment-ratings-{m}-methodology.xlsx.coredownload.inline.xlsx"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
JS = """async (path) => {
  const r = await fetch(path, {credentials: "include"});
  const b = new Uint8Array(await r.arrayBuffer());
  let s = ""; for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
  return {status: r.status, type: r.headers.get("content-type"), b64: btoa(s)};
}"""


def main():
    from playwright.sync_api import sync_playwright
    import openpyxl
    ok = True
    with sync_playwright() as pw:
        ctx = pw.chromium.launch(args=["--disable-http2"]).new_context(user_agent=UA, locale="en-US")
        page = ctx.new_page()
        r = page.goto(PAGE, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4000)
        print(f"ratings page: HTTP {r.status if r else 'none'}")
        for m in ("2013", "2022"):
            got = page.evaluate(JS, TABLE.format(m=m))
            data = base64.b64decode(got["b64"])
            line = f"{m} methodology table: HTTP {got['status']}, {len(data)} bytes, type {got['type']}"
            if got["status"] != 200 or not data.startswith(b"PK"):
                print(line + ", NOT a spreadsheet"); ok = False; continue
            ws = openpyxl.load_workbook(io.BytesIO(data), read_only=True).worksheets[0]
            rows = list(ws.iter_rows(values_only=True))
            print(line + f", stamp {str(rows[0][0])[:60]!r}, {len(rows)} rows")
    print("RESULT: GitHub can download both tables" if ok else "RESULT: GitHub cannot download the tables")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
