"""Storage, totals and PDF export (no UI code here)."""
import base64
import io
import json
import os
import sqlite3
import sys
import types
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

# Some Android builds of Pillow lack the colour-profile module that fpdf2
# imports. A small stand-in lets PDF export work without it.
try:
    from PIL import _imagingcms
except ImportError:
    import PIL

    class _CmsError(Exception):
        pass

    def _no_profile(*args, **kwargs):
        raise _CmsError("colour profiles are not available")

    stub = types.ModuleType("PIL.ImageCms")
    stub.PyCMSError = _CmsError
    stub.getOpenProfile = _no_profile
    sys.modules["PIL.ImageCms"] = PIL.ImageCms = stub

from fpdf import FPDF
from fpdf.fonts import FontFace

DB = Path(os.getenv("FLET_APP_STORAGE_DATA", ".")) / "invoices.db"


def money(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def totals(inv):
    sub = sum((money(Decimal(i["qty"]) * Decimal(i["rate"])) for i in inv["items"]), Decimal(0))
    disc = money(sub * Decimal(inv["discount"]) / 100)
    tax = money((sub - disc) * Decimal(inv["gst"]) / 100)
    return sub, disc, tax, sub - disc + tax


def _db():
    con = sqlite3.connect(DB)
    con.execute("CREATE TABLE IF NOT EXISTS docs(id INTEGER PRIMARY KEY, data TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS company(id INTEGER PRIMARY KEY, data TEXT)")
    return con


def _run(sql, args=()):
    con = _db()
    with con:
        cur = con.execute(sql, args)
        rows = cur.fetchall()
    con.close()
    return rows, cur.lastrowid


def save_doc(inv):
    data = json.dumps({k: v for k, v in inv.items() if k != "id"})
    if inv.get("id"):
        _run("UPDATE docs SET data=? WHERE id=?", (data, inv["id"]))
    else:
        inv["id"] = _run("INSERT INTO docs(data) VALUES(?)", (data,))[1]
    return inv["id"]


def list_docs():
    rows, _ = _run("SELECT id, data FROM docs ORDER BY id DESC")
    return [{**json.loads(d), "id": i} for i, d in rows]


def delete_doc(doc_id):
    _run("DELETE FROM docs WHERE id=?", (doc_id,))


def get_company():
    blank = dict.fromkeys(["name", "address", "phone", "gstin", "bank", "branch",
                           "account", "ifsc", "terms"], "")
    blank["terms"] = ("1. All disputes are subject to Maharashtra Jurisdiction.\n"
                      "2. Certified that the particulars given above are true and correct.")
    rows, _ = _run("SELECT data FROM company WHERE id=1")
    return {**blank, **(json.loads(rows[0][0]) if rows else {})}


def save_company(c):
    _run("REPLACE INTO company VALUES(1, ?)", (json.dumps(c),))


def number(inv):
    auto = f"{'INV' if inv['type'] == 'Invoice' else 'BILL'}{inv['id']:03d}"
    return inv.get("number") or auto


def inr(x):
    """1234567.5 -> 12,34,567.50"""
    whole, paise = f"{money(x):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join(groups + [tail]) + "." + paise


ONES = ("Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen "
        "Fourteen Fifteen Sixteen Seventeen Eighteen Nineteen").split()
TENS = "x x Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()


def words(n):
    for size, label in ((10**7, "Crore"), (10**5, "Lakh"), (1000, "Thousand"), (100, "Hundred")):
        if n >= size:
            rest = n % size
            join = " and " if rest and rest < 100 else " "
            return f"{words(n // size)} {label}" + (join + words(rest) if rest else "")
    if n < 20:
        return ONES[n]
    return TENS[n // 10] + (f" {ONES[n % 10]}" if n % 10 else "")


def amount_words(x):
    rupees, paise = divmod(int(money(x) * 100), 100)
    extra = f" and {words(paise)} Paise" if paise else ""
    return f"{words(rupees)} Rupees{extra} Only."


def _t(s):
    # Built-in PDF fonts are Latin-1 only, so no rupee sign or Marathi text.
    return str(s).encode("latin-1", "replace").decode("latin-1")


BLUE = (184, 199, 230)
GREY = (215, 215, 215)


def make_pdf(inv, company) -> bytes:
    pdf = FPDF()
    pdf.set_margins(12, 8, 12)
    pdf.set_auto_page_break(True, margin=12)
    pdf.add_page()
    pdf.set_fill_color(*BLUE)
    pdf.set_draw_color(*GREY)

    def text(x, y, w, value, size=9, style="", align="L"):
        pdf.set_font("Helvetica", style, size)
        pdf.set_xy(x, y)
        pdf.multi_cell(w, size * 0.5, _t(value), align=align,
                       new_x="LMARGIN", new_y="NEXT")
        return pdf.get_y()

    def rule(y):
        pdf.line(12, y, 198, y)

    pdf.rect(12, 8, 186, 12, style="F")
    text(12, 11, 186, inv["type"], 17, "B", "C")

    x = 12
    if company.get("logo"):
        pdf.image(io.BytesIO(base64.b64decode(company["logo"])),
                  x=13, y=24, w=20, h=20, keep_aspect_ratio=True)
        x = 36
    y = text(x, 24, 100, company["name"] or "My Business", 11, "B")
    info = [company["address"]]
    if company["phone"]:
        info.append(f"Phone: {company['phone']}")
    if company["gstin"]:
        info.append(f"GSTIN: {company['gstin']}")
    y = text(x, y, 100, "\n".join(info))
    y2 = text(138, 24, 60, f"Original For Recipient\nInvoice No: {number(inv)}\n"
                           f"Date: {inv['date']}", align="R")
    y = max(y, y2, 46) + 2
    rule(y)

    bill = "\n".join(v for v in (inv.get("address"), inv.get("phone")) if v)
    ship = inv.get("ship_to") or inv.get("address", "")
    ends = []
    for left, title, detail in ((14, "Bill To", bill), (106, "Ship To", ship)):
        yy = text(left, y + 2, 90, title)
        yy = text(left, yy, 90, inv["customer"], 9, "B")
        ends.append(text(left, yy, 90, detail))
    pdf.set_y(max(ends) + 3)

    pdf.set_font("Helvetica", "", 9)
    qty_by_unit = {}
    with pdf.table(width=186, col_widths=(10, 88, 18, 22, 22, 26), line_height=6,
                   borders_layout="HORIZONTAL_LINES",
                   headings_style=FontFace(emphasis="BOLD", fill_color=BLUE),
                   text_align=("LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT")) as table:
        table.row(["#", "Description", "Qty", "Unit", "Rate", "Total"])
        for n, i in enumerate(inv["items"], 1):
            unit = i.get("unit") or "Nos."
            qty_by_unit[unit] = qty_by_unit.get(unit, 0) + Decimal(i["qty"])
            table.row([str(n), _t(i["name"]), i["qty"], _t(unit), inr(i["rate"]),
                       inr(Decimal(i["qty"]) * Decimal(i["rate"]))])

    sub, disc, tax, grand = totals(inv)
    if pdf.get_y() > 190:
        pdf.add_page()
    y = pdf.get_y()
    pdf.rect(12, y, 186, 7, style="F")
    text(14, y + 1.5, 60, "Total (Rs.)", 9, "B")
    text(138, y + 1.5, 60, inr(sub), 9, "B", "R")
    y += 9

    left_end = text(12, y, 105, "Total Qty: " + ", ".join(
        f"{q} {u}" for u, q in qty_by_unit.items()), 9, "B")
    left_end = text(12, left_end + 3, 105, "Total amount (in words)", 9, "B")
    left_end = text(12, left_end, 105, amount_words(grand))

    lines = []
    if disc:
        lines.append(f"Discount ({inv['discount']}%): -{inr(disc)}")
    if tax:
        lines.append(f"GST ({inv['gst']}%): {inr(tax)}")
    due = 0 if inv["status"] == "Paid" else grand
    lines += [f"Total Amount (Rs.): {inr(grand)}", f"Remaining Amount (Rs.): {inr(due)}"]
    right_end = text(118, y, 80, "\n".join(lines), 9, "B", "R")

    y = max(left_end, right_end) + 4
    rule(y)
    y = text(12, y + 3, 186, "Terms:", 9, "B")
    y = text(12, y, 186, company["terms"]) + 4

    bank = text(12, y, 100, company["name"], 9, "B")
    details = [company["bank"],
               f"BRANCH {company['branch']}" if company["branch"] else "",
               f"A/C NO. {company['account']}" if company["account"] else "",
               f"IFSC NO. {company['ifsc']}" if company["ifsc"] else ""]
    bank = text(12, bank, 100, "\n".join(d for d in details if d))
    text(108, y, 90, f"For, {company['name']}", align="R")
    text(108, y + 22, 90, "Authorised Signature", align="R")
    text(12, max(bank, y + 28) + 3, 186, "This is a Computer Generated Invoice.", align="C")
    return bytes(pdf.output())
