"""Read messy purchase files as they are: find sheets, headers and columns, then tidy the values."""
import csv
import io
import json
import re
from difflib import SequenceMatcher

import pandas as pd
import pdfplumber

# Column names by priority, written without spaces or punctuation
ALIASES = {
    "order_id": ["orderid", "pono", "ponumber", "lpono", "invoiceno", "orderno"],
    "order_date": ["orderdate", "podate", "purchasedate", "invoicedate", "lpodate", "date", "tarehe"],
    "supplier": ["supplier", "suppliername", "vendor", "vendorname", "payee", "muuzaji"],
    "product": ["product", "description", "itemdescription", "itemname", "item", "productname", "particulars", "bidhaa"],
    "product_code": ["itemcode", "productcode", "sku", "partno", "partnumber"],
    "quantity": ["recv", "received", "qtyreceived", "qtyordered", "idadi", "quantity", "qty", "apr", "req", "units"],
    "unit_price": ["unitprice", "rate", "price", "unitcost", "bei"],
    "total_cost": ["totalprice", "totalcost", "poamt", "grnvalue", "amount", "cost", "jumla", "total", "linetotal"],
    "lead_time_days": ["leadtimedays", "leadtime", "leaddays", "deliverydays"],
    "delivery_date": ["deliverydate", "grndate", "datedelivered", "receiveddate"],
}
NUMERIC = ["quantity", "unit_price", "total_cost", "lead_time_days"]


def tidy(value):
    """Collapse odd and non-breaking spaces; blank text becomes empty."""
    if isinstance(value, str):
        return " ".join(value.split()) or None
    return None if pd.isna(value) else value


def key(value):
    text = re.sub(r"\(.*?\)|\b(kes|kshs?|usd|gbp|eur)\b", "", str(value).lower())
    return re.sub(r"[^a-z0-9]", "", text)


def number(series):
    text = series.map(lambda v: re.sub(r"^\((.*)\)$", r"-\1", re.sub(r"(?i)kshs?|kes|/=|,|\s", "", v))
                      if isinstance(v, str) else v)
    return pd.to_numeric(text, errors="coerce")


def match(columns, frame=None):
    """Return {target: column}. Exact names win, then very close spellings."""
    found = {}

    def free(target, column):
        if column in found.values():
            return False
        if frame is None or target not in NUMERIC:
            return True
        sample = frame[column].dropna().head(50)
        return len(sample) > 0 and number(sample).notna().mean() > 0.8

    for target, names in ALIASES.items():
        for name in names:
            column = next((c for c in columns if key(c) == name and free(target, c)), None)
            if column is not None:
                found[target] = column
                break
    for target, names in ALIASES.items():
        if target not in found:
            scores = [(max(SequenceMatcher(None, key(c), n).ratio() for n in names), i, c)
                      for i, c in enumerate(columns) if free(target, c)]
            best = max(scores, default=(0, 0, None))
            if best[0] >= 0.88:
                found[target] = best[2]
    return found


HEADING = re.compile(r"(?i)^(supplier|vendor|muuzaji)\s*[:\-]\s*(.+)$")
TOTAL = re.compile(r"(?i)^((grand|sub)[ -]?)?totals?:?$|^jumla:?$")


def supplier_key(name):
    """Treat 'Hansels Ltd' and 'Hansels Limited' as one supplier."""
    text = " ".join(re.sub(r"[^\w\s]", " ", str(name).casefold()).split())
    return re.sub(r"( (ltd|limited|co|company))+$", "", text)


def from_grid(rows):
    """Build a table from raw rows: skip titles, join two-row headers, read supplier headings."""
    rows = [[tidy(v) for v in row] for row in rows]
    rows = [row for row in rows if any(v is not None for v in row)]
    if not rows:
        return None
    width = max(map(len, rows))
    rows = [row + [None] * (width - len(row)) for row in rows]

    def score(row):
        return len(match([v for v in row if v is not None]))

    top = max(range(min(20, len(rows))), key=lambda i: score(rows[i]))
    header, start = rows[top], top + 1
    for i in range(min(20, len(rows) - 1)):
        below = rows[i + 1]
        if all(v is None or (isinstance(v, str) and not re.fullmatch(r"[\d.,/ -]+", v)) for v in below):
            merged = [b if b is not None else a for a, b in zip(rows[i], below)]
            if score(merged) > score(header):
                header, start = merged, i + 2
    keep = [i for i, h in enumerate(header) if h is not None]
    names = []
    for i in keep:
        name = str(header[i])
        names.append(f"{name} {i}" if name in names else name)
    needs_supplier = "supplier" not in match(names)
    data, suppliers, current = [], [], None
    for number_, row in enumerate(rows):
        filled = [v for v in row if v is not None]
        heading = HEADING.match(str(filled[0])) if len(filled) == 1 else None
        if heading:
            current = heading.group(2)
        elif number_ >= start and row != header:
            data.append([row[i] for i in keep])
            suppliers.append(current)
    frame = pd.DataFrame(data, columns=names)
    if needs_supplier and any(suppliers):
        frame["Supplier"] = suppliers
    return frame


def read_any(name, content):
    """Return {sheet name: table} for every table with a supplier and a product."""
    lower, buffer = name.lower(), io.BytesIO(content)
    if lower.endswith((".xlsx", ".xlsm", ".xls")):
        grids = {s: f.values.tolist() for s, f in pd.read_excel(buffer, sheet_name=None, header=None).items()}
    elif lower.endswith(".pdf"):
        with pdfplumber.open(buffer) as pdf:
            grids = {"PDF": [r for p in pdf.pages for t in p.extract_tables() for r in t]}
    elif lower.endswith(".json"):
        frame = pd.read_json(buffer)
        grids = {"JSON": [list(frame.columns)] + frame.values.tolist()}
    else:
        text = content.decode("utf-8-sig", errors="replace")
        delimiter = max(",;\t|", key=text[:5000].count)
        grids = {"File": list(csv.reader(io.StringIO(text), delimiter=delimiter))}
    frames = {s: from_grid(g) for s, g in grids.items()}
    frames = {s: f for s, f in frames.items() if f is not None and len(f)}
    # Workbooks with one tab per supplier
    unnamed = [s for s, f in frames.items()
               if "product" in match(list(f.columns)) and "supplier" not in match(list(f.columns))
               and {"unit_price", "total_cost"} & set(match(list(f.columns)))
               and not re.match(r"(?i)^(sheet|data|purchase|file|pdf|json|\d)", s.strip())]
    if len(unnamed) > 1:
        for s in unnamed:
            frames[s]["Supplier (sheet name)"] = s.strip()
    return {s: f for s, f in frames.items() if {"supplier", "product"} <= set(match(list(f.columns)))}


def is_purchase_sheet(frame):
    """Dated, priced rows are transactions; price lists and summaries are not."""
    found = set(match(list(frame.columns)))
    return "order_date" in found and bool(found & {"unit_price", "total_cost"})


def prepare(frames, overrides, existing):
    """Combine sheets under standard column names and make names consistent."""
    parts = []
    reserved = {key(t) for t in ALIASES}
    for sheet, frame in frames.items():
        found = match(list(frame.columns), frame)
        for target, column in overrides.items():
            if column in frame:
                found = {t: c for t, c in found.items() if c != column}
                found[target] = column
        used = {c: t for t, c in found.items()}
        extra = [c for c in frame.columns if c not in used and key(c) not in reserved]
        part = frame[list(used) + extra].rename(columns=used)
        for column in extra:
            part[column] = part[column].map(lambda v: None if pd.isna(v) else str(v))
        part["source_sheet"] = sheet
        parts.append(part)
    out = pd.concat(parts, ignore_index=True)
    notes = []
    totals = pd.Series(False, index=out.index)
    for column in ["supplier", "product"]:
        totals |= out[column].map(lambda v: bool(TOTAL.match(str(v))))
    if totals.any():
        notes.append(f"{totals.sum()} total rows removed.")
        out = out[~totals].reset_index(drop=True)
    foreign = sum(out[c].astype(str).str.contains(r"(?i)usd|gbp|eur|[$£€]").sum()
                  for c in ["unit_price", "total_cost"] if c in out)
    if foreign:
        notes.append(f"{foreign} amounts are in another currency and were left blank.")
    for column in NUMERIC:
        if column in out:
            out[column] = number(out[column])
    returns = pd.Series(False, index=out.index)
    for column in ["quantity", "total_cost"]:
        if column in out:
            returns |= out[column] < 0
            out[column] = out[column].abs()
    out["voided"] = returns.astype(float)
    if returns.any():
        notes.append(f"{returns.sum()} returns or credits are stored as void, so they do not count.")
    for column in ["order_date", "delivery_date"]:
        if column in out:  # day comes first in text dates such as 02/03/2025
            out[column] = pd.to_datetime(out[column].map(
                lambda v: pd.to_datetime(v, dayfirst=True, errors="coerce")
                if isinstance(v, str) and re.match(r"\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}", v) else v),
                errors="coerce", format="mixed")
    known = {supplier_key(s): s for s in existing.get("supplier", pd.Series(dtype=str)).dropna()}
    spellings = out.supplier.dropna().astype(str).nunique()
    out["supplier"] = out.supplier.map(
        lambda s: None if pd.isna(s) else known.setdefault(supplier_key(s), str(s)))
    if spellings > out.supplier.nunique():
        notes.append(f"{spellings - out.supplier.nunique()} supplier spellings merged.")
    items = {str(v).casefold(): v for v in existing.get("product", pd.Series(dtype=str)).dropna()}
    out["product"] = out["product"].map(
        lambda v: None if pd.isna(v) else items.setdefault(str(v).casefold(), str(v)))
    if "product_code" in out:  # one product per item code, named by its latest description
        out["product_code"] = out.product_code.map(lambda v: None if pd.isna(v) else str(v).upper())
        names = {}
        if "product_code" in existing:
            names = existing.dropna(subset=["product_code"]).set_index("product_code")["product"].to_dict()
        latest = out.dropna(subset=["product_code", "product"])
        if "order_date" in latest:
            latest = latest.sort_values("order_date", kind="stable")
        for code, text in latest.drop_duplicates("product_code", keep="last")[["product_code", "product"]].values:
            names.setdefault(code, f"{text} ({code})")
        out["original_description"] = out["product"]
        out["product"] = out.product_code.map(names).fillna(out["product"])
    out.attrs["notes"] = notes
    return out


def new_rows(data, existing):
    """Drop lines already saved, so an updated copy of a workbook can be uploaded again."""
    if existing.empty:
        return data
    if "original" in existing:  # compare edited lines as they first arrived
        existing = existing.copy()
        for i, text in existing.original.dropna().items():
            for column, value in json.loads(text).items():
                if column == "order_date":
                    value = pd.Timestamp(value)
                elif column in ("quantity", "unit_price") and value is None:
                    value = float("nan")
                existing.at[i, column] = value

    def keys(f):
        table = pd.DataFrame({
            "id": f.order_id.astype(str).str.replace(r"^ROW-\d+$", "", regex=True),
            "supplier": f.supplier, "product": f["product"],
            "date": pd.to_datetime(f.order_date).dt.strftime("%Y-%m-%d"),
            "qty": pd.to_numeric(f.quantity).round(3), "price": pd.to_numeric(f.unit_price).round(2)}).astype(str)
        table["n"] = table.groupby(list(table.columns)).cumcount()
        return pd.MultiIndex.from_frame(table)

    return data[~keys(data).isin(keys(existing))]
