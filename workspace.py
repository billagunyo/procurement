"""Supply Chain & Procurement Optimization System (Streamlit prototype)."""
import html
import io
import json
from uuid import uuid4
from datetime import date, datetime, time, timedelta
from itertools import combinations
from math import comb
from pathlib import Path
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd
import plotly.express as px
from fpdf import FPDF

from db import tenant_db
from ui import import_panel
import streamlit as st


COLUMNS = ["order_id", "order_date", "order_time", "supplier", "product", "quantity",
           "unit_price", "total_cost", "lead_time_days", "fulfillment_type", "on_time"]
PICKUP = "In-House Pickup"

PRODUCTS = {  # name: base unit price
    '27" IPS Monitor': 185, "USB-C 65W Charger": 18, "1TB NVMe SSD": 68,
    "Mechanical Keyboard": 49, "Wireless Mouse": 14, "HDMI 2.1 Cable": 6,
    "Laptop Docking Station": 92, "1080p Webcam": 31, "16GB DDR5 RAM": 47,
    "Wi-Fi 6 Router": 76, "Cat6 Ethernet Roll": 55, "1000VA UPS": 118,
}
ALL = range(12)
# name: (price factor, mean lead days, on-time rate, pickup share, max qty, product indices)
SUPPLIERS = {
    "BudgetSource Asia": (0.86, 21, 0.78, 0.02, 600, ALL),
    "Pacific Components": (0.90, 16, 0.85, 0.05, 500, [1, 2, 5, 8, 10]),
    "NexGen Distribution": (1.00, 7, 0.95, 0.15, 300, ALL),
    "SwiftTech Express": (1.14, 2.5, 0.96, 0.25, 120, ALL),
    "MetroWholesale Depot": (1.07, 1.5, 0.92, 0.90, 80, [1, 3, 4, 5, 10, 11]),
    "CoreMemory Specialists": (0.91, 9, 0.94, 0.05, 400, [2, 8]),
    "NetGear Hub Supply": (0.94, 8, 0.93, 0.20, 250, [5, 9, 10, 11]),
    "DisplayWorks": (0.93, 11, 0.91, 0.10, 200, [0, 6, 7]),
    "Peripheral Direct": (0.96, 5, 0.90, 0.30, 250, [1, 3, 4, 6, 7]),
    "Allied Tech Partners": (1.03, 5, 0.98, 0.10, 350, [0, 1, 2, 3, 4, 6, 7, 8, 9, 11]),
}


@st.cache_data
def generate_data(end: date, n: int = 1800, seed: int = 42) -> pd.DataFrame:
    """One year of synthetic purchase orders ending on `end`."""
    rng = np.random.default_rng(seed)
    names, products = list(SUPPLIERS), list(PRODUCTS)
    rows = []
    for i in range(n):
        supplier = names[rng.integers(len(names))]
        factor, lead, reliability, pickup_share, cap, catalog = SUPPLIERS[supplier]
        product = products[rng.choice(list(catalog))]
        qty = int(np.clip(rng.lognormal(np.log(cap * 0.15), 0.8), 1, cap))
        discount = 0.97 if qty > cap * 0.4 else 1.0
        price = round(PRODUCTS[product] * factor * discount * rng.normal(1, 0.025), 2)
        pickup = rng.random() < pickup_share
        days = max(1, round(rng.normal(lead * (0.5 if pickup else 1), lead * 0.12)))
        rows.append([
            f"PO-{i + 1:05d}", end - timedelta(days=int(rng.integers(365))),
            f"{rng.integers(8, 18):02d}:{rng.integers(60):02d}", supplier, product, qty,
            price, round(qty * price, 2), days, PICKUP if pickup else "Delivered",
            bool(rng.random() < reliability),
        ])
    df = pd.DataFrame(rows, columns=COLUMNS)
    df["order_date"] = pd.to_datetime(df["order_date"])
    return df.sort_values("order_date").reset_index(drop=True)


REQUIRED = ["order_date", "supplier", "product", "quantity", "unit_price", "lead_time_days"]
BLUE, NAVY, SKY = "#2457FF", "#10224A", "#BCD0FB"

st.markdown("""<style>
[class*="st-key-card"]{background:#fff;border-radius:3px;padding:1.2rem;box-shadow:0 6px 24px #1d3a8a12}
.hero{background:linear-gradient(120deg,#2457FF,#17359C);color:#fff;border-radius:3px;padding:1.4rem 1.8rem;margin-bottom:1rem}
.hero h1{color:#fff;margin:0;padding:0;font-size:2rem}
.kpi{background:#fff;border-radius:3px;padding:.6rem .9rem;height:84px;overflow:hidden;box-shadow:0 6px 24px #1d3a8a12;margin-bottom:.8rem}
.kpi i{display:inline-block;background:#2457FF;color:#fff;border-radius:10px;padding:.3rem .6rem;font-style:normal}
.kpi b{display:block;font-size:1.2rem;color:#10224A}.kpi span{color:#66708a;font-size:.8rem}
</style>""", unsafe_allow_html=True)


if st.context.theme.type == "dark":
    st.markdown("<style>[class*='st-key-card'],.kpi{background:#172036}.kpi b{color:#fff}"
                ".kpi span{color:#aab4d0}</style>", unsafe_allow_html=True)

RATES = {"KES": 1.0, "USD": 129.0, "GBP": 172.0, "EUR": 150.0}  # KSh per unit, editable
SYMBOLS = {"KES": "KSh ", "USD": "$", "GBP": "£", "EUR": "€"}


# ---------- Data loading ----------
SYNONYMS = {  # common column names mapped to ours
    "order_id": ["po_number", "po_no", "order_no", "invoice_no"],
    "order_date": ["date", "purchase_date", "po_date", "invoice_date"],
    "supplier": ["vendor", "supplier_name", "vendor_name"],
    "product": ["item", "product_name", "item_name", "description", "sku"],
    "quantity": ["qty", "units", "quantity_ordered"],
    "unit_price": ["price", "unit_cost", "rate"],
    "total_cost": ["total", "amount", "total_price"],
    "lead_time_days": ["lead_time", "lead_days", "delivery_days"],
    "delivery_date": ["received_date", "date_delivered"],
}


def clean_data(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Match the file's own columns to ours, keep any extras. Returns (data, rows dropped)."""
    df.columns = df.columns.astype(str).str.strip().str.lower().str.replace(r"[ \-]+", "_", regex=True)
    for ours, others in SYNONYMS.items():
        match = next((c for c in others if c in df), None)
        if ours not in df and match:
            df = df.rename(columns={match: ours})
    total = len(df)
    missing = [c for c in ["supplier", "product"] if c not in df]
    if missing:
        raise ValueError(f"Could not find columns for {', '.join(missing)}. Add a field mapping.")
    for col in COLUMNS + ["delivery_date"]:
        if col not in df:
            df[col] = np.nan
    for col in ["order_date", "delivery_date"]:
        df[col] = pd.to_datetime(df[col], errors="coerce", utc=True, format="mixed").dt.tz_localize(None)
    for col in ["quantity", "unit_price", "total_cost", "lead_time_days"]:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)
        df.loc[df[col] < 0, col] = np.nan
    for col in ["quantity", "unit_price"]:
        df.loc[df[col] == 0, col] = np.nan
    df["quantity"] = df.quantity.fillna(df.total_cost / df.unit_price)
    df["unit_price"] = df.unit_price.fillna(df.total_cost / df.quantity)
    df["total_cost"] = df.total_cost.fillna(df.quantity * df.unit_price)
    days = (df.delivery_date - df.order_date.dt.normalize()).dt.days
    df["lead_time_days"] = df.lead_time_days.fillna(days.where(days >= 0))
    df["fulfillment_type"] = np.where(
        df.fulfillment_type.astype(str).str.lower().str.contains("pickup"), PICKUP, "Delivered")
    df["order_id"] = df.order_id.astype(object).fillna(
        pd.Series([f"ROW-{i + 1}" for i in range(total)], index=df.index))
    df["on_time"] = df.on_time.astype(str).str.strip().str.lower().map(
        {"true": 1.0, "1": 1.0, "1.0": 1.0, "yes": 1.0, "false": 0.0, "0": 0.0, "0.0": 0.0, "no": 0.0})
    df = df.dropna(subset=["supplier", "product"]).copy()
    if df.empty:
        raise ValueError("No rows have both a supplier and a product.")
    df[["supplier", "product"]] = df[["supplier", "product"]].astype(str)
    return df[COLUMNS + [c for c in df.columns if c not in COLUMNS]], total - len(df)


def fetch_api(url, token, header, records_key, mapping) -> pd.DataFrame:
    """GET order history (JSON or CSV) from another application."""
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("The URL must start with http:// or https://")
    req = Request(url, headers={"Accept": "application/json", "User-Agent": "procurement-optimizer"})
    if token:
        req.add_header(header, f"Bearer {token}" if header == "Authorization" else token)
    with urlopen(req, timeout=20) as response:
        raw = response.read(20_000_000).decode("utf-8-sig")
    if raw.lstrip().startswith(("[", "{")):
        payload = json.loads(raw)
        for key in filter(None, records_key.split(".")):
            payload = payload[key]
        df = pd.json_normalize(payload)
    else:
        df = pd.read_csv(io.StringIO(raw))
    pairs = [line.split("=", 1) for line in mapping.splitlines() if "=" in line]
    return df.rename(columns={theirs.strip(): ours.strip() for theirs, ours in pairs})


# ---------- Optimizer ----------
def best_plan(q: pd.DataFrame) -> dict:
    """{product: supplier} using fewest suppliers, then lowest cost, then quickest delivery."""
    cost = q.pivot(index="product", columns="supplier", values="line_cost")
    lead = q.pivot(index="product", columns="supplier", values="lead")
    c, t, names = cost.fillna(np.inf).to_numpy(), lead.fillna(np.inf).to_numpy(), list(cost.columns)
    rows = np.arange(len(c))

    def assign(cols):
        sub_c, sub_t = c[:, cols], t[:, cols]
        pick = np.lexsort((sub_t, sub_c), axis=1)[:, 0]
        return sub_c[rows, pick], sub_t[rows, pick], [names[cols[i]] for i in pick]

    for size in range(1, len(names) + 1):
        if comb(len(names), size) > 5000:
            break
        found = []
        for cols in combinations(range(len(names)), size):
            costs, leads, chosen = assign(list(cols))
            if np.isfinite(costs).all():
                found.append((round(costs.sum(), 2), leads.max(), chosen))
        if found:
            return dict(zip(cost.index, min(found, key=lambda x: x[:2])[2]))
    # Very large supplier lists: greedy set cover
    open_rows, cols = set(rows), []
    while open_rows:
        idx = list(open_rows)
        best = max(range(len(names)), key=lambda j: (
            np.isfinite(c[idx, j]).sum(), -np.where(np.isfinite(c[idx, j]), c[idx, j], 0).sum()))
        cols.append(best)
        open_rows -= set(np.flatnonzero(np.isfinite(c[:, best])))
    return dict(zip(cost.index, assign(cols)[2]))


def ratio_units(total: int, weights: list) -> list:
    """Split whole units by percentage using largest remainders."""
    raw = np.array(weights, float) / sum(weights) * total
    units = np.floor(raw).astype(int)
    for i in np.argsort(units - raw)[: total - units.sum()]:
        units[i] += 1
    return units.tolist()


def add_line(product, options, need):
    lines = st.session_state.lines[product]
    used = {x["supplier"] for x in lines}
    supplier = next((s for s in options if s not in used), None)
    if supplier is None:
        return
    qty = need - sum(x["qty"] for x in lines)
    if qty <= 0 and lines:  # fully allocated: move half of the largest line
        big = max(lines, key=lambda x: x["qty"])
        qty = big["qty"] // 2
        big["qty"] -= qty
        st.session_state[f"q{big['id']}"] = big["qty"]
    st.session_state.uid += 1
    lines.append({"id": st.session_state.uid, "supplier": supplier, "qty": max(qty, 0)})


def remove_line(product, line_id):
    st.session_state.lines[product] = [
        x for x in st.session_state.lines[product] if x["id"] != line_id]


def kpis(items):
    for col, (value, label) in zip(st.columns(len(items)), items):
        col.markdown(f'<div class="kpi"><b>{value}</b><span>{label}</span></div>',
                     unsafe_allow_html=True)


def chart(fig):
    fig.update_layout(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", height=320,
                      margin=dict(l=10, r=10, t=50, b=10))
    st.plotly_chart(fig)


st.markdown('<div class="hero"><h1>Procurement workspace</h1>Plan orders, split them across '
            'suppliers and track spend.</div>', unsafe_allow_html=True)
tab_plan, tab_sup, tab_orders, tab_dash, tab_table = st.tabs(
    ["Order plan", "Suppliers", "Orders and products", "Dashboard", "Complete table"])

# ---------- Local records (amounts are stored in KSh) ----------
EXTRA = ["delivery_date", "delivery_rating", "service_rating", "product_code",
         "line_id", "batch", "entered_by", "voided", "original"]
SCHEMAS = {"purchases": COLUMNS + EXTRA,
           "prices": ["date", "supplier", "product", "unit_price", "lead_time_days"],
           "suppliers": ["supplier", "contact", "blocked"],
           "products": ["product"]}


def load(name):
    out = tenant_db.load(TENANT_ID, name, SCHEMAS.get(name, []))
    if name == "purchases":
        out = out.reindex(columns=list(dict.fromkeys([*out.columns, *SCHEMAS[name]])))
        for col in ["line_id", "batch", "entered_by", "original"]:
            out[col] = out[col].astype(object)
    for col in ["order_date", "date", "delivery_date"]:
        if col in out:
            out[col] = pd.to_datetime(out[col], errors="coerce", format="mixed")
    for col in ["quantity", "unit_price", "total_cost", "lead_time_days", "on_time",
                "delivery_rating", "service_rating", "voided"]:
        if col in out:
            out[col] = pd.to_numeric(out[col], errors="coerce").astype(float)
    if name == "purchases" and out.line_id.isna().any():  # every line needs a permanent id
        new = out.line_id.isna()
        out.loc[new, "line_id"] = [uuid4().hex for _ in range(new.sum())]
        save(name, out)
    return out


def save(name, frame):
    tenant_db.save(TENANT_ID, name, frame)


def append(name, rows):
    old, new = load(name), pd.DataFrame(rows)
    if name == "purchases":
        new = new.assign(line_id=[uuid4().hex for _ in range(len(new))])
    save(name, new if old.empty else pd.concat([old, new], ignore_index=True))


with st.sidebar:
    st.header("Settings")
    currency = st.selectbox("Currency", list(RATES))
    rate = 1.0 if currency == "KES" else st.number_input(
        f"KSh per 1 {currency} (check today's rate)", 0.01, value=RATES[currency], key=f"r{currency}")
    CUR = SYMBOLS[currency]
    st.caption("Dark mode: open the main menu (top right), choose Settings, then Dark.")
    st.header("Ranking preferences")
    rel_w = st.slider("Favour frequent suppliers (%)", 0, 10, 0) / 100
    qual_w = st.slider("Favour highly rated suppliers (%)", 0, 15, 0) / 100
    st.header("Filters")
    window = st.selectbox("Lookback window", [90, 180, 365], index=2,
                          format_func=lambda d: f"Last {d} days" if d < 365 else "Full year")
    mode = st.radio("Fulfillment", ["All orders", "Delivered", PICKUP])
    allow_unknown = st.checkbox("Include suppliers with unknown delivery time", value=True)

# ---------- Data connection (runs first because every tab needs the data) ----------
with tab_table:
    with st.container(key="card_source"):
        st.subheader("Data connection")
        source = st.radio("Data source", ["My records only", "Sample data", "API"],
                          horizontal=True)
        st.download_button("Download blank template", ",".join(COLUMNS) + "\n",
                           "procurement_template.csv", "text/csv")
        st.caption("Your own column names work too. Only supplier and product are required. Blank fields are allowed.")
        imported = None
        if source == "API":
            file_cur = st.selectbox("Prices in your file or API are in", list(RATES))
            mapping = st.text_area("Extra field mapping, one per line: their_name=our_name",
                                   placeholder="seller=supplier")
        try:
            if source == "API":
                url = st.text_input("Endpoint URL (returns JSON or CSV)")
                a, b, c = st.columns(3)
                token = a.text_input("API token (optional)", type="password")
                header = b.text_input("Token header", "Authorization")
                records = c.text_input("JSON records key (e.g. data.orders)")
                if st.button("Connect and fetch", type="primary") and url:
                    st.session_state.pop("api_data", None)
                    st.session_state.api_data, dropped = clean_data(
                        fetch_api(url, token, header, records, mapping))
                    st.success(f"Loaded {len(st.session_state.api_data):,} rows, skipped {dropped}.")
                imported = st.session_state.get("api_data")
        except Exception as err:
            st.error(f"Could not load data: {err}")

with tab_table:
    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))
    import_panel.render(clean_data, RATES, append, load)

mine = load("purchases")
mine = mine[mine.voided != 1]  # voided lines stay stored but never count
if imported is not None:
    fx = rate if file_cur == currency else RATES[file_cur]
    base = imported.assign(unit_price=imported.unit_price * fx, total_cost=imported.total_cost * fx)
elif source == "My records only" and not mine.empty:
    base = None
else:
    if source != "Sample data":
        with tab_table:
            st.info("Showing sample data until your own data is available.")
    if source != "Sample data":
        with tab_plan:
            st.info("Showing sample data. Import your purchase file on the Complete table page.")
    base = generate_data(date.today())
    base = base.assign(unit_price=base.unit_price * 130, total_cost=base.total_cost * 130)
data = pd.concat([x for x in [base, mine] if x is not None and not x.empty], ignore_index=True)

data = data.reindex(columns=list(dict.fromkeys(list(data.columns) + EXTRA)))
data["delivery_date"] = pd.to_datetime(data.delivery_date, errors="coerce", format="mixed")
for c in ["delivery_rating", "service_rating"]:
    data[c] = pd.to_numeric(data[c], errors="coerce")
prices, directory, catalog = load("prices"), load("suppliers"), load("products")
names = sorted(set(data.supplier) | set(prices.supplier) | set(directory.supplier.dropna()))
products = sorted(set(data["product"]) | set(prices["product"]) | set(catalog["product"]))

# ---------- Suppliers ----------
directory = directory.reindex(columns=SCHEMAS["suppliers"])
directory["blocked"] = directory.blocked.astype(str).str.lower().isin(["true", "1", "1.0"])
blocked = set(directory[directory.blocked].supplier)
with tab_sup:
    st.subheader("Supplier directory")
    st.caption("Tick Blocked for closed or unreliable suppliers. They leave the suggestions but stay "
               "in the records. Ratings are averages from recorded purchases.")
    table = pd.DataFrame({"supplier": names}).merge(directory, on="supplier", how="left")
    table["contact"] = table.contact.fillna("").astype(str)
    table["blocked"] = table.supplier.isin(blocked)
    for col in ["delivery_rating", "service_rating"]:
        table[col] = table.supplier.map(data.groupby("supplier")[col].mean()).round(1)
    table["times_bought"] = table.supplier.map(data.supplier.value_counts()).fillna(0)
    table["last_purchase"] = table.supplier.map(data.groupby("supplier").order_date.max())
    edited_s = st.data_editor(
        table, num_rows="dynamic", hide_index=True, key="directory",
        disabled=["delivery_rating", "service_rating", "times_bought", "last_purchase"],
        column_config={"blocked": st.column_config.CheckboxColumn("Blocked", default=False)})
    if st.button("Save suppliers", type="primary"):
        save("suppliers", edited_s[SCHEMAS["suppliers"]].dropna(subset=["supplier"])
             .drop_duplicates("supplier"))
        st.rerun()

# ---------- Orders and products ----------
EDITABLE = ["order_date", "supplier", "product", "quantity", "total_cost", "fulfillment_type",
            "delivery_date", "on_time", "delivery_rating", "service_rating", "voided"]


def edit_purchases(ids, area):
    raw = load("purchases").set_index("line_id", drop=False)
    view = raw.loc[ids, EDITABLE].copy()
    view["total_cost"] /= rate
    for col in ["on_time", "voided"]:
        view[col] = view[col].eq(1)
    stars = st.column_config.NumberColumn(min_value=1, max_value=5, step=1)
    options = lambda known, col: sorted(set(known) | set(view[col].dropna()))
    nonce = st.session_state.get("nonce", 0)
    after = st.data_editor(
        view, hide_index=True, key=f"{area}{nonce}{currency}{hash(tuple(ids))}",
        column_config={
            "order_date": st.column_config.DatetimeColumn("Order date and time"),
            "delivery_date": st.column_config.DateColumn("Delivery date"),
            "supplier": st.column_config.SelectboxColumn("Supplier", options=options(names, "supplier")),
            "product": st.column_config.SelectboxColumn("Product", options=options(products, "product")),
            "quantity": st.column_config.NumberColumn("Quantity", min_value=0.0),
            "total_cost": st.column_config.NumberColumn("Total price", min_value=0.0, format="%.2f"),
            "fulfillment_type": st.column_config.SelectboxColumn("Fulfillment", options=["Delivered", PICKUP]),
            "on_time": st.column_config.CheckboxColumn("On time"),
            "voided": st.column_config.CheckboxColumn("Void"),
            "delivery_rating": stars, "service_rating": stars})
    if not st.button("Save changes", key=f"save_{area}"):
        return
    log, stamp = [], f"{datetime.now():%Y-%m-%d %H:%M:%S}"
    for line in view.index:
        changed = [c for c in EDITABLE
                   if not (pd.isna(view.at[line, c]) and pd.isna(after.at[line, c]))
                   and (pd.isna(view.at[line, c]) or pd.isna(after.at[line, c])
                        or view.at[line, c] != after.at[line, c])]
        if not changed:
            continue
        if pd.isna(raw.at[line, "original"]):
            first = raw.loc[line]
            raw.at[line, "original"] = json.dumps({
                "supplier": first.supplier, "product": first["product"],
                "order_date": None if pd.isna(first.order_date) else str(first.order_date),
                "quantity": None if pd.isna(first.quantity) else float(first.quantity),
                "unit_price": None if pd.isna(first.unit_price) else float(first.unit_price)})
        for col in changed:
            value = after.at[line, col]
            if col == "total_cost":
                value = value * rate
            elif col in ("on_time", "voided"):
                value = float(bool(value))
            elif col in ("order_date", "delivery_date"):
                value = pd.Timestamp(value) if pd.notna(value) else pd.NaT
            log.append({"when": stamp, "who": USERNAME, "line_id": line, "supplier": raw.at[line, "supplier"],
                        "product": raw.at[line, "product"], "field": col,
                        "old": str(raw.at[line, col]), "new": str(value)})
            raw.at[line, col] = value
        row = raw.loc[line]
        if pd.isna(row.supplier) or pd.isna(row["product"]):
            return st.error("Supplier and product cannot be blank.")
        if {"quantity", "total_cost"} & set(changed):
            raw.at[line, "unit_price"] = row.total_cost / row.quantity if row.quantity > 0 else np.nan
        if {"order_date", "delivery_date", "fulfillment_type"} & set(changed):
            days = np.nan
            if row.fulfillment_type == "Delivered" and pd.notna(row.delivery_date) and pd.notna(row.order_date):
                days = (row.delivery_date - row.order_date.normalize()).days
                if days < 0:
                    return st.error("A delivery date is earlier than its order date.")
            raw.at[line, "lead_time_days"] = days
    if log:
        save("purchases", raw.reset_index(drop=True))
        append("history", log)
        st.session_state.nonce = nonce + 1
        st.session_state.flash = "Changes saved."
        st.rerun()


with tab_orders:
    st.subheader("Record purchases")
    st.caption(f"Type to filter suppliers and products. For a new name, type it and press Enter. "
               f"Total price is for the whole line, in {currency}. Nothing counts until you save.")
    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))
    nonce = st.session_state.get("nonce", 0)
    drafts = st.session_state.get("drafts", [])
    count = st.session_state.get("entry_rows", max(len(drafts), 1))
    entries = []
    for r in range(count):
        d, k = (drafts[r] if r < len(drafts) else {}), f"{nonce}_{r}"
        with st.container(key=f"card_entry{k}"):
            c = st.columns([2, 2, 1, 1.3])
            sup = c[0].selectbox(
                "Supplier", names, index=names.index(d["supplier"]) if d else None,
                accept_new_options=True, placeholder="Type or select", key=f"es{k}")
            prod = c[1].selectbox(
                "Product", products, index=products.index(d["product"]) if d else None,
                accept_new_options=True, placeholder="Type or select", key=f"ep{k}")
            qty = c[2].number_input("Quantity", 1, value=d.get("quantity"), step=1, key=f"eq{k}")
            total = c[3].number_input("Total price", 0.0, value=d["ksh"] / rate if d else None,
                                      key=f"et{k}")
            c = st.columns([1.3, 1, 1.3, 1.3, 1, 1])
            day = c[0].date_input("Order date", date.today(), key=f"ed{k}")
            clock = c[1].time_input("Order time", time(9, 0), key=f"em{k}")
            how = c[2].selectbox("Fulfillment", ["Delivered", PICKUP], key=f"ef{k}")
            arrived = c[3].date_input(
                "Delivery date", None if d.get("lead") is None else date.today() + timedelta(days=d["lead"]),
                key=f"ex{k}", disabled=how == PICKUP)
            rate_d = c[4].selectbox("Delivery rating", [1, 2, 3, 4, 5], index=None, key=f"er{k}")
            rate_s = c[5].selectbox("Service rating", [1, 2, 3, 4, 5], index=None, key=f"ev{k}")
            c = st.columns([1, 1, 1, 3])
            on_time = c[0].checkbox("On time", key=f"eo{k}")
            skip = c[1].checkbox("Skip this row", key=f"ek{k}")
            undated = c[2].checkbox("Date unknown", key=f"eu{k}")
        if not skip and any(v is not None for v in [sup, prod, qty, total]):
            entries.append({
                "order_date": None if undated else datetime.combine(day, clock), "supplier": sup, "product": prod,
                "quantity": qty, "total_cost": total, "fulfillment_type": how,
                "delivery_date": arrived if how == "Delivered" else None, "on_time": on_time,
                "delivery_rating": rate_d, "service_rating": rate_s, "order_id": None})

    def finalise(rows):
        """Validate rows, match known names, derive lead time and convert totals to KSh."""
        rows = rows.copy()
        for c in ["supplier", "product"]:
            rows[c] = rows[c].fillna("").astype(str).str.strip()
        for c in ["quantity", "total_cost", "delivery_rating", "service_rating"]:
            rows[c] = pd.to_numeric(rows[c], errors="coerce").astype(float)
        rows["fulfillment_type"] = rows.fulfillment_type.fillna("Delivered")
        rows["order_date"] = pd.to_datetime(rows.order_date)
        rows["delivery_date"] = pd.to_datetime(rows.delivery_date).where(
            rows.fulfillment_type.eq("Delivered"))
        rows["lead_time_days"] = (rows.delivery_date - rows.order_date.dt.normalize()).dt.days
        if (rows.supplier.eq("") | rows["product"].eq("")).any():
            st.error("Each row needs at least a supplier and a product.")
            return None, []
        if (rows.lead_time_days < 0).any():
            st.error("A delivery date is earlier than its order date.")
            return None, []
        added = []
        for c, known in [("supplier", names), ("product", products)]:
            match = {n.lower(): n for n in known}
            added += sorted({v for v in rows[c] if v.lower() not in match})
            rows[c] = [match.get(v.lower(), v) for v in rows[c]]
        rows["order_id"] = [v if pd.notna(v) else f"M-{pd.Timestamp.now():%y%m%d%H%M%S%f}-{n}"
                            for n, v in enumerate(rows.order_id)]
        rows["order_time"] = rows.order_date.dt.strftime("%H:%M")
        rows["total_cost"] *= rate
        rows["unit_price"] = (rows.total_cost / rows.quantity).fillna(
            pd.to_numeric(rows.get("unit_price", pd.Series(np.nan, index=rows.index))))
        ticked = rows.on_time.fillna(False).astype(bool)
        rows["on_time"] = ticked.astype(float).where(ticked | rows.delivery_date.notna())
        return rows.reindex(columns=SCHEMAS["purchases"]), added

    def done(message):
        st.session_state.nonce = nonce + 1
        st.session_state.pop("entry_rows", None)
        st.session_state.pop("drafts", None)
        st.session_state.flash = message
        st.rerun()

    a, b, c, _ = st.columns([1, 1, 1, 3])
    a.button("Add row", on_click=lambda: st.session_state.update(entry_rows=count + 1), width="stretch")
    if c.button("Clear rows", width="stretch"):
        done("Rows cleared.")
    if b.button("Save purchases", type="primary", width="stretch"):
        if not entries:
            st.info("Fill in at least one row.")
        else:
            rows, added = finalise(pd.DataFrame(entries))
            if rows is not None:
                append("purchases", rows.assign(batch=f"{datetime.now():%Y%m%d%H%M%S%f}", entered_by=USERNAME))
                done("Purchases saved to the complete table."
                     + (f" Added: {', '.join(added)}." if added else ""))

    stored = load("purchases")
    own = stored[(stored.entered_by == USERNAME) & stored.batch.notna()]
    if not own.empty:
        latest_batch = own[own.batch == own.batch.max()]
        counted = latest_batch[latest_batch.voided != 1]
        st.subheader("Latest purchases")
        kpis([(len(counted), "Lines"), (counted.supplier.nunique(), "Suppliers"),
              (f"{CUR}{counted.total_cost.sum() / rate:,.2f}", "Total cost")])
        st.caption("Your last saved batch. Tick Void to remove a wrong line, then save changes.")
        edit_purchases(list(latest_batch.line_id), "latest")

    with st.expander("Update a supplier price without a purchase"):
        with st.form("price", clear_on_submit=True):
            a, b = st.columns(2)
            sup_q = a.selectbox("Supplier", names, index=None, accept_new_options=True)
            prod_q = b.selectbox("Product", products, index=None, accept_new_options=True)
            price_q = a.number_input(f"New unit price ({currency})", 0.0)
            due = b.date_input("Expected delivery date", date.today() + timedelta(days=7),
                               min_value=date.today())
            if st.form_submit_button("Save price") and sup_q and prod_q and price_q > 0:
                append("prices", [{"date": pd.Timestamp(date.today()), "supplier": sup_q.strip(),
                                   "product": prod_q.strip(), "unit_price": price_q * rate,
                                   "lead_time_days": (due - date.today()).days}])
                st.rerun()


# ---------- Currency, filters and ranking inputs ----------
data = data.assign(unit_price=data.unit_price / rate, total_cost=data.total_cost / rate)
df = data[data.order_date.isna() | (data.order_date > data.order_date.max() - pd.Timedelta(days=window))]
if mode != "All orders":
    df = df[df.fulfillment_type == mode]
if df.empty:
    with tab_plan:
        st.warning("No orders match these filters.")
    st.stop()

# Latest price wins: newest purchase or price update (a purchase wins on the same day)
parts = [data[["order_date", "supplier", "product", "unit_price"]]
         .rename(columns={"order_date": "date"}).assign(priority=1)]
if not prices.empty:
    parts.append(prices.assign(unit_price=prices.unit_price / rate, priority=0))
latest = pd.concat(parts, ignore_index=True).sort_values(["date", "priority"], kind="stable", na_position="first")
latest = latest.groupby(["product", "supplier"], as_index=False).last()
if "lead_time_days" not in latest:
    latest["lead_time_days"] = np.nan
hist = df.groupby(["product", "supplier"], as_index=False).agg(
    lead=("lead_time_days", "mean"), max_qty=("quantity", "max"))
stats = latest.merge(hist, on=["product", "supplier"], how="left")
stats["lead"] = stats.lead.fillna(stats.lead_time_days)
# Pairs only ever collected in person have no delivery time
known = data.groupby(["product", "supplier"]).lead_time_days.count()
no_lead = pd.MultiIndex.from_frame(stats[["product", "supplier"]]).isin(known[known == 0].index)
stats.loc[no_lead & stats.lead.isna(), "lead"] = 0
older = data.groupby(["product", "supplier"]).lead_time_days.mean().rename("older_lead")
stats = stats.join(older, on=["product", "supplier"])
stats["lead"] = stats.lead.fillna(stats.older_lead)
stats = stats.dropna(subset=["unit_price"])  # a price is needed to compare
stats = stats[~stats.supplier.isin(blocked)]
stats["price"] = stats.unit_price.astype(float)
counts = data.supplier.value_counts()
stats["times_bought"] = stats.supplier.map(counts).fillna(0)
ratings = data.groupby("supplier")[["delivery_rating", "service_rating"]].mean().mean(axis=1)
stats["rating"] = stats.supplier.map(ratings).fillna(3)  # unrated counts as neutral
stats["score"] = stats.price * (1 - rel_w * stats.times_bought / counts.max()
                                - qual_w * (stats.rating - 3) / 2)


# ---------- Order plan (one step at a time) ----------
STEPS = ["Order items", "Split ratio", "Suppliers and quantities", "Order summary"]


def go(step):
    st.session_state.step = step


def nav(step, ready=True):
    a, b, _ = st.columns([1, 1, 4])
    if step:
        a.button("Back", on_click=go, args=(step - 1,), width="stretch")
    if step < 3:
        b.button("Next", type="primary", disabled=not ready, on_click=go, args=(step + 1,),
                 width="stretch")


def to_excel(frame):
    buffer = io.BytesIO()
    frame.to_excel(buffer, index=False, sheet_name="Order")
    return buffer.getvalue()


def to_pdf(frame, title):
    def safe(v):
        return str(v).encode("latin-1", "replace").decode("latin-1")
    pdf = FPDF(orientation="L")
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 12)
    pdf.multi_cell(0, 8, safe(title), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=8)
    with pdf.table() as table:
        for row in [list(frame.columns)] + frame.astype(object).fillna("unknown").astype(str).values.tolist():
            table.row([safe(v) for v in row])
    return bytes(pdf.output())


def order_plan():
    step = st.session_state.get("step", 0)
    st.markdown("  /  ".join(f"**{n}**" if i == step else n for i, n in enumerate(STEPS)))
    if "placed" in st.session_state:
        st.success(st.session_state.pop("placed"))

    n = min(3, len(products))
    default = pd.DataFrame({"product": products[:n], "quantity": [100] * n, "window": [21] * n})
    if step == 0:
        st.subheader("Order items")
        if "basket" not in st.session_state:
            st.session_state.basket_base = st.session_state.get("basket_saved", default)
        st.session_state.basket_saved = st.data_editor(
            st.session_state.basket_base, num_rows="dynamic", hide_index=True, key="basket",
            column_config={
                "product": st.column_config.SelectboxColumn("Product", options=products, required=True),
                "quantity": st.column_config.NumberColumn("Quantity", min_value=1, step=1, required=True),
                "window": st.column_config.NumberColumn(
                    "Delivery window (days)", min_value=1, step=1, required=True)})

    clean = st.session_state.get("basket_saved", default).dropna()
    clean = clean[clean["product"].isin(products) & (clean.quantity > 0) & (clean.window > 0)]
    if step == 0:
        if clean["product"].duplicated().any():
            st.info("Duplicate products will be combined, using the shortest window.")
        return nav(step, not clean.empty)
    if clean.empty:
        go(0)
        st.rerun()
    wanted = clean.groupby("product").agg(quantity=("quantity", "sum"), window=("window", "min"))

    count = st.session_state.get("count", 1)
    if step == 1:
        st.subheader("Split ratio")
        st.session_state.setdefault("count_w", count)
        count = st.segmented_control("Number of splits", [1, 2, 3, 4], key="count_w") or 1
        st.session_state.count = count
    defaults = {1: [100], 2: [60, 40], 3: [50, 30, 20], 4: [40, 30, 20, 10]}[count]
    pcts = [st.session_state.get(f"saved{count}{i}", d) for i, d in enumerate(defaults)]
    if step == 1:
        for i, col in enumerate(st.columns(4)[:count]):
            st.session_state.setdefault(f"p{count}{i}", pcts[i])
            pcts[i] = col.number_input(f"Split {'ABCD'[i]} (%)", 0, 100, key=f"p{count}{i}")
            st.session_state[f"saved{count}{i}"] = pcts[i]
        if sum(pcts) != 100:
            st.error(f"Split percentages total {sum(pcts)}%. They must total 100%.")
        return nav(step, sum(pcts) == 100)

    quotes = stats.join(wanted, on="product", how="inner")
    quotes = quotes[(quotes.lead <= quotes.window / 2) | (allow_unknown & quotes.lead.isna())].copy()
    quotes["line_cost"] = quotes.score * quotes.quantity  # used for ranking
    missing = sorted(set(wanted.index) - set(quotes["product"]))
    if missing:
        st.error(f"No supplier averages within half the window for: {', '.join(missing)}.")
    if quotes.empty:
        return nav(step, False)
    order_of = quotes.sort_values(["times_bought", "rating", "lead"], ascending=[False, False, True]).index
    quotes["tie"] = pd.Series(range(len(order_of)), index=order_of)
    splits, pool = [], quotes
    for _ in range(count):
        if pool.empty:
            break
        plan = best_plan(pool.assign(lead=pool.tie))
        splits.append(plan)
        pool = pool[[plan.get(p) != x for p, x in zip(pool["product"], pool.supplier)]]
    lookup = quotes.set_index(["product", "supplier"])

    signature = (wanted.to_json(), tuple(pcts), quotes[["price", "lead", "score"]].to_json(), str(splits))
    if st.session_state.get("signature") != signature:
        st.session_state.signature = signature
        st.session_state.lines = {}
        uid = st.session_state.get("uid", 0)
        for product in sorted(set(quotes["product"])):
            have = [i for i, plan in enumerate(splits) if product in plan and pcts[i] > 0] or [0]
            units = ratio_units(int(wanted.quantity[product]), [pcts[i] or 1 for i in have])
            st.session_state.lines[product] = []
            for i, qty in zip(have, units):
                uid += 1
                st.session_state.lines[product].append(
                    {"id": uid, "supplier": splits[i][product], "qty": qty,
                     "group": f"Split {'ABCD'[i]}"})
        st.session_state.uid = uid

    chosen, over = [], False
    if step == 2:
        st.subheader("Suppliers and quantities")
    for k, (product, lines) in enumerate(st.session_state.lines.items()):
        need = int(wanted.quantity[product])
        options = quotes[quotes["product"] == product].sort_values(["score", "times_bought", "rating", "lead"], ascending=[True, False, False, True]).supplier.tolist()
        if step == 2:
            with st.container(key=f"card_line{k}"):
                st.markdown(f"**{html.escape(product)}**: {need:,} units, "
                            f"{wanted.window[product]:g}-day window")
                for line in lines:
                    a, b, c = st.columns([6, 2, 1], vertical_alignment="bottom")
                    sk, qk = f"s{line['id']}", f"q{line['id']}"
                    st.session_state.setdefault(sk, line["supplier"])
                    st.session_state.setdefault(qk, line["qty"])
                    line["supplier"] = a.selectbox(
                        f"Supplier ({line.get('group', 'Additional')})", options, key=sk,
                        format_func=lambda x, product=product: f"{x}: {CUR}{lookup.price[(product, x)]:,.2f}, "
                                              + (f"{lookup.lead[(product, x)]:.1f} days" if pd.notna(lookup.lead[(product, x)])
                                                     else "delivery time unknown"))
                    line["qty"] = b.number_input("Units", min_value=0, step=1, key=qk)
                    c.button("Remove", key=f"x{line['id']}", on_click=remove_line,
                             args=(product, line["id"]))
                st.button("Add supplier split", key=f"add{k}", on_click=add_line,
                          args=(product, options, need),
                          disabled=len({x["supplier"] for x in lines}) >= len(options))
                left = need - sum(x["qty"] for x in lines)
                if left:
                    st.warning(f"{abs(left):,} units {'unallocated' if left > 0 else 'over-allocated'}.")
        over = over or sum(x["qty"] for x in lines) > need
        for line in lines:
            if line["qty"] > 0:
                q = lookup.loc[(product, line["supplier"])]
                chosen.append({"group": line.get("group", "Additional"), "supplier": line["supplier"],
                               "product": product, "quantity": line["qty"],
                               "unit_price": round(q.price, 2),
                               "line_cost": round(line["qty"] * q.price, 2),
                               "lead_time_days": round(q.lead, 1), "largest_past_order": q.max_qty,
                               "times_bought": int(q.times_bought), "rating": round(q.rating, 1)})
    if step == 2 and chosen:
        st.subheader("Supplier groups")
        st.dataframe(pd.DataFrame(chosen).groupby(["group", "supplier"], as_index=False).agg(
            products=("product", ", ".join), units=("quantity", "sum"), cost=("line_cost", "sum")),
            hide_index=True)
    if step == 2:
        return nav(step, bool(chosen) and not over)
    if not chosen or over:
        st.info("Go back and correct the allocation.")
        return nav(step)

    order = pd.DataFrame(chosen)
    st.subheader("Order summary")
    total = order.line_cost.sum()
    kpis([(f"{CUR}{total:,.2f}", "Basket cost"),
          (f"{order.lead_time_days.max():.1f} days" if order.lead_time_days.notna().any() else "Unknown",
           "Latest known delivery (average)"),
          (order.supplier.nunique(), "Suppliers")])
    short = order.groupby("product").quantity.sum().reindex(wanted.index, fill_value=0) < wanted.quantity
    if short.any():
        st.warning(f"Partial order for: {', '.join(short[short].index)}.")
    unsure = order[order.lead_time_days.isna()].supplier.unique()
    if len(unsure):
        st.warning(f"Delivery time unknown, confirm with: {', '.join(unsure)}.")
    by = st.radio("Group by", ["Supplier group", "Supplier", "Product"], horizontal=True)
    key = {"Supplier group": "group", "Supplier": "supplier", "Product": "product"}[by]
    order = order[[key] + [c for c in order.columns if c != key]].sort_values([key, "line_cost"])
    for name, part in order.groupby(key):
        st.markdown(f"**{html.escape(str(name))}**: {CUR.replace('$', chr(92) + '$')}"
                    f"{part.line_cost.sum():,.2f}")
        st.dataframe(part.drop(columns=key), hide_index=True)
    if (order.quantity > order.largest_past_order).any():
        st.warning("Some lines exceed the supplier's largest past order. Confirm capacity.")

    a, b, _ = st.columns([1, 1, 2])
    with a.popover("Download order", width="stretch"):
        st.download_button("PDF", to_pdf(order, f"Purchase order, total {currency} {total:,.2f}"),
                           "order.pdf", "application/pdf", width="stretch")
        st.download_button("CSV", order.to_csv(index=False), "order.csv", "text/csv", width="stretch")
        st.download_button("Excel", to_excel(order), "order.xlsx", width="stretch")
    if b.button("Send to record purchases", type="primary", width="stretch"):
        st.session_state.drafts = [
            {"supplier": r.supplier, "product": r.product, "quantity": int(r.quantity),
             "ksh": float(r.line_cost * rate), "lead": None if pd.isna(r.lead_time_days) else int(round(r.lead_time_days))}
            for r in order.itertuples()]
        st.session_state.nonce = st.session_state.get("nonce", 0) + 1
        st.session_state.pop("entry_rows", None)
        st.session_state.placed = ("Order sent. Open Orders and products, check the prices and dates, "
                                   "then save.")
        go(0)
        st.rerun()
    nav(step)


with tab_plan:
    order_plan()

# ---------- Dashboard ----------
with tab_dash:
    kpis([(f"{CUR}{df.total_cost.sum():,.0f}", "Total spend"),
          (f"{len(df):,}", "Total orders"),
          (f"{df.lead_time_days.mean():.1f} days" if df.lead_time_days.notna().any() else "Not recorded",
           "Average lead time"),
          (f"{df.fulfillment_type.eq('Delivered').mean():.0%}", "Delivered"),
          (f"{df.fulfillment_type.eq(PICKUP).mean():.0%}", "In-house pickup")])
    sup = df.groupby("supplier", as_index=False).agg(
        spend=("total_cost", "sum"), lead=("lead_time_days", "mean"),
        orders=("order_id", "count"), on_time=("on_time", "mean"))
    avg = df.groupby("product").total_cost.sum() / df.groupby("product").quantity.sum()
    market = (df.quantity * df["product"].map(avg)).groupby(df.supplier).sum()
    sup["price_index"] = 100 * sup.spend / sup.supplier.map(market)
    monthly = df.groupby(df.order_date.dt.to_period("M").dt.to_timestamp()).total_cost.sum().reset_index()
    a, b = st.columns(2)
    with a.container(key="card_donut"):
        chart(px.pie(df, names="fulfillment_type", hole=0.65, title="Fulfillment mix",
                     color_discrete_sequence=[BLUE, SKY]))
    with b.container(key="card_spend"):
        chart(px.bar(sup.sort_values("spend"), x="spend", y="supplier", orientation="h",
                     title="Spend by supplier", color_discrete_sequence=[BLUE]))
    a, b = st.columns(2)
    with a.container(key="card_month"):
        chart(px.bar(monthly, x="order_date", y="total_cost", title="Monthly spend",
                     color_discrete_sequence=[BLUE]))
    with b.container(key="card_scatter"):
        chart(px.scatter(sup, x="lead", y="price_index", size="orders", hover_name="supplier",
                         title="Price index vs lead time", color_discrete_sequence=[NAVY]))

# ---------- Complete table ----------
with tab_table:
    with st.container(key="card_table"):
        st.subheader("Order history")
        a, b = st.columns(2)
        pick_s = a.multiselect("Suppliers", sorted(df.supplier.unique()))
        pick_p = b.multiselect("Products", products)
        view = df[df.supplier.isin(pick_s or df.supplier) & df["product"].isin(pick_p or products)]
        st.dataframe(view.sort_values("order_date", ascending=False), hide_index=True)
        st.download_button("Download filtered data", view.to_csv(index=False), "history.csv", "text/csv")

    with st.container(key="card_manage"):
        st.subheader("Saved and imported purchases")
        stored = load("purchases")
        st.download_button("Download backup", stored.to_csv(index=False), "purchases.csv", "text/csv")
        if ROLE != "manager":
            st.caption("Only a manager can edit past purchases.")
        elif not stored.empty:
            a, b, c = st.columns([2, 2, 1])
            f_sup = a.multiselect("Supplier", sorted(stored.supplier.dropna().unique()), key="m_sup")
            f_prod = b.multiselect("Product", sorted(stored["product"].dropna().unique()), key="m_prod")
            voided_only = c.checkbox("Voided only")
            shown = stored[stored.supplier.isin(f_sup or stored.supplier)
                           & stored["product"].isin(f_prod or stored["product"])]
            if voided_only:
                shown = shown[shown.voided == 1]
            shown = shown.sort_values("order_date", ascending=False)
            edit_purchases(list(shown.line_id), "manage")
            with st.expander("Change history"):
                changes = load("history")
                st.caption("Prices in the history are in KSh.")
                st.dataframe(changes.iloc[::-1].drop(columns="line_id", errors="ignore"), hide_index=True)
