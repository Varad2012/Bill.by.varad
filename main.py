import base64
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

import flet as ft

import core


def main(page: ft.Page):
    page.title = "Invoice Maker"
    page.theme = ft.Theme(color_scheme_seed=ft.Colors.INDIGO)
    page.scroll = ft.ScrollMode.AUTO
    page.padding = 20
    body = ft.Column(spacing=12)

    def toast(msg):
        page.show_dialog(ft.SnackBar(ft.Text(msg)))

    def show(*controls):
        body.controls = list(controls)
        page.update()

    async def export_pdf(inv):
        try:
            data = core.make_pdf(inv, core.get_company())
            path = await ft.FilePicker().save_file(
                file_name=f"{core.number(inv)}.pdf",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["pdf"],
                src_bytes=data,
            )
            if path and not page.web and page.platform.is_desktop():
                Path(path).write_bytes(data)
            if path or page.web:
                toast("PDF saved")
        except Exception as ex:
            toast(f"PDF export failed: {ex}")

    def history(e=None):
        search = ft.TextField(label="Search customer or number", prefix_icon=ft.Icons.SEARCH)
        rows = ft.Column()

        def card(inv):
            def toggle(e):
                inv["status"] = "Unpaid" if inv["status"] == "Paid" else "Paid"
                core.save_doc(inv)
                fill()

            def remove(e):
                def yes(e):
                    core.delete_doc(inv["id"])
                    page.pop_dialog()
                    fill()

                page.show_dialog(ft.AlertDialog(
                    title=ft.Text(f"Delete {core.number(inv)}?"),
                    actions=[ft.TextButton("Cancel", on_click=lambda e: page.pop_dialog()),
                             ft.TextButton("Delete", on_click=yes)],
                ))

            async def pdf(e):
                await export_pdf(inv)

            return ft.Card(content=ft.Container(padding=12, content=ft.Column([
                ft.Text(f"{core.number(inv)}  •  {inv['customer']}", weight=ft.FontWeight.BOLD),
                ft.Text(f"{inv['date']}  •  ₹{core.totals(inv)[3]}  •  {inv['status']}"),
                ft.Row(wrap=True, controls=[
                    ft.Button("PDF", icon=ft.Icons.PICTURE_AS_PDF, on_click=pdf),
                    ft.TextButton("Edit", on_click=lambda e: editor(inv)),
                    ft.TextButton("Paid / Unpaid", on_click=toggle),
                    ft.IconButton(ft.Icons.DELETE, on_click=remove),
                ]),
            ])))

        def fill(e=None):
            q = (search.value or "").lower()
            docs = core.list_docs()
            due = sum((core.totals(d)[3] for d in docs
                       if d["status"] == "Unpaid" and d["type"] == "Invoice"), Decimal(0))
            found = [d for d in docs if q in f"{d['customer']} {core.number(d)}".lower()]
            rows.controls = [ft.Text(f"To receive: ₹{due}", size=18)] + (
                [card(d) for d in found] or [ft.Text("Nothing here yet.")])
            page.update()

        search.on_change = fill
        show(search, rows)
        fill()

    def editor(inv=None):
        inv = inv or {"type": "Invoice", "status": "Unpaid", "date": date.today().strftime("%d-%m-%Y"),
                      "customer": "", "phone": "", "gst": "0", "discount": "0", "items": []}
        items = [dict(i) for i in inv["items"]]
        kind = ft.Dropdown(label="Type", value=inv["type"],
                           options=[ft.DropdownOption("Invoice"), ft.DropdownOption("Bill")])
        fields = {k: ft.TextField(label=label, value=inv.get(k, "")) for k, label in [
            ("number", "Invoice no. (blank = automatic)"),
            ("customer", "Customer / party name"), ("address", "Billing address"),
            ("ship_to", "Shipping address (blank = same)"),
            ("phone", "Phone"), ("date", "Date"),
            ("discount", "Discount %"), ("gst", "GST %")]}
        name = ft.TextField(label="Item", width=220)
        qty = ft.TextField(label="Qty", value="1", width=80)
        rate = ft.TextField(label="Rate ₹", width=120)
        unit = ft.TextField(label="Unit", value="Nos.", width=90)
        item_list = ft.Column()

        def draw():
            item_list.controls = [ft.ListTile(
                title=ft.Text(i["name"]),
                subtitle=ft.Text(f"{i['qty']} {i.get('unit', 'Nos.')} × ₹{i['rate']}"),
                trailing=ft.IconButton(ft.Icons.CLOSE, on_click=lambda e, n=n: (items.pop(n), draw())),
            ) for n, i in enumerate(items)]
            page.update()

        def valid(value, low=0, high=10**9):
            try:
                number = Decimal(value)
                return number.is_finite() and low <= number <= high
            except (InvalidOperation, TypeError):
                return False

        def add(e):
            if not (name.value.strip() and valid(qty.value) and valid(rate.value)):
                return toast("Enter item name, quantity and rate")
            items.append({"name": name.value.strip(), "qty": qty.value.strip(), "rate": rate.value.strip(),
                          "unit": unit.value.strip() or "Nos."})
            name.value, qty.value, rate.value = "", "1", ""
            draw()

        def save(e):
            if not fields["customer"].value.strip() or not items:
                return toast("Add a customer and at least one item")
            if not all(valid(fields[k].value, 0, 100) for k in ("gst", "discount")):
                return toast("GST and discount must be 0 to 100")
            core.save_doc({**inv, **{k: f.value.strip() for k, f in fields.items()},
                           "type": kind.value, "items": items})
            history()
            toast("Saved")

        show(kind, *fields.values(),
             ft.Row([name, qty, unit, rate, ft.Button("Add item", on_click=add)], wrap=True),
             item_list, ft.Button("Save", icon=ft.Icons.SAVE, on_click=save))
        draw()

    def settings(e=None):
        company = core.get_company()
        logo = company.pop("logo", "")
        status = ft.Text("Logo added" if logo else "No logo yet")

        async def pick_logo(e):
            nonlocal logo
            try:
                files = await ft.FilePicker().pick_files(
                    file_type=ft.FilePickerFileType.IMAGE, with_data=True)
                if files:
                    data = files[0].bytes or Path(files[0].path).read_bytes()
                    logo = base64.b64encode(data).decode()
                    status.value = f"Selected {files[0].name}. Tap Save."
                    page.update()
            except Exception as ex:
                toast(f"Could not load logo: {ex}")

        labels = {"gstin": "GSTIN", "ifsc": "IFSC code", "account": "Account number",
                  "bank": "Bank name"}
        fields = {k: ft.TextField(label=labels.get(k, k.title()), value=v,
                                  multiline=k in ("address", "terms"))
                  for k, v in company.items()}

        def save(e):
            core.save_company({**{k: f.value.strip() for k, f in fields.items()}, "logo": logo})
            toast("Business details saved")

        show(*fields.values(),
             ft.Button("Choose logo", icon=ft.Icons.IMAGE, on_click=pick_logo), status,
             ft.Button("Save", on_click=save))

    page.add(ft.SafeArea(content=ft.Column([
        ft.Row(wrap=True, controls=[
            ft.Button("Invoices", icon=ft.Icons.LIST, on_click=history),
            ft.Button("New", icon=ft.Icons.ADD, on_click=lambda e: editor()),
            ft.Button("My Business", icon=ft.Icons.STORE, on_click=settings),
        ]),
        body,
    ])))
    history()


ft.run(main)
