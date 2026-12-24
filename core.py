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
    rows, _ = _run("SELECT data FROM company WHERE id=1")
    return json.loads(rows[0][0]) if rows else {"name": "", "address": "", "phone": "", "gstin": ""}


def save_company(c):
    _run("REPLACE INTO company VALUES(1, ?)", (json.dumps(c),))


def number(inv):
    return f"{'INV' if inv['type'] == 'Invoice' else 'BILL'}-{inv['id']:04d}"


def _t(s):
    # Built-in PDF fonts are Latin-1 only; see README for Hindi/Marathi.
    return str(s).encode("latin-1", "replace").decode("latin-1")


def make_pdf(inv, company) -> bytes:
    pdf = FPDF()
    pdf.add_page()

    def line(text, size=10, style="", align="L"):
        pdf.set_font("Helvetica", style, size)
        pdf.multi_cell(0, size * 0.55, _t(text), align=align, new_x="LMARGIN", new_y="NEXT")

    if company.get("logo"):
        pdf.image(io.BytesIO(base64.b64decode(company["logo"])),
                  x=170, y=10, w=30, h=30, keep_aspect_ratio=True)
        pdf.set_right_margin(45)  # keep business details clear of the logo

    line(company["name"] or "My Business", 18, "B")
    line(company["address"])
    line(f"Phone: {company['phone']}   GSTIN: {company['gstin']}")
    pdf.set_right_margin(10)
    pdf.set_y(max(pdf.get_y(), 40) + 4)
    line(inv["type"].upper(), 16, "B", "R")
    line(f"No: {number(inv)}\nDate: {inv['date']}\nStatus: {inv['status']}", align="R")
    line("Bill To", 11, "B")
    line(f"{inv['customer']}\n{inv['phone']}")
    pdf.ln(4)

    pdf.set_font("Helvetica", "", 10)
    with pdf.table(col_widths=(8, 44, 12, 18, 18),
                   text_align=("CENTER", "LEFT", "RIGHT", "RIGHT", "RIGHT")) as table:
        table.row(["#", "Item", "Qty", "Rate (Rs.)", "Amount (Rs.)"])
        for n, i in enumerate(inv["items"], 1):
            amount = money(Decimal(i["qty"]) * Decimal(i["rate"]))
            table.row([str(n), _t(i["name"]), i["qty"], str(money(i["rate"])), str(amount)])

    sub, disc, tax, grand = totals(inv)
    pdf.ln(4)
    line(f"Subtotal: Rs. {sub}\nDiscount ({inv['discount']}%): -Rs. {disc}\n"
         f"GST ({inv['gst']}%): Rs. {tax}", align="R")
    line(f"Grand Total: Rs. {grand}", 13, "B", "R")
    pdf.ln(12)
    line("Authorised Signatory", align="R")
    return bytes(pdf.output())
