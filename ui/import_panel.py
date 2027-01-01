"""Upload a file as it is, review what was cleaned, then import."""
import json

import pandas as pd
import streamlit as st

from services import ai_mapper, importer

read = st.cache_data(show_spinner="Reading your file")(importer.read_any)


def secret(name, default=None):
    try:
        return st.secrets.get(name, default)
    except FileNotFoundError:
        return default


def render(clean, rates, append, load):
    st.markdown("**Import your purchase file**")
    file = st.file_uploader("Excel, CSV, PDF or JSON, no cleaning needed",
                            type=["xlsx", "xlsm", "xls", "csv", "txt", "pdf", "json"])
    if not file:
        return
    try:
        frames = read(file.name, file.getvalue())
        if not frames:
            st.error("No table with a supplier and a product was found. Check that the file has column "
                     "headings, or use the blank template. Scanned PDFs cannot be read.")
            return
        default = [s for s, f in frames.items() if importer.is_purchase_sheet(f)] or list(frames)[:1]
        sheets = st.multiselect("Sheets to import", list(frames), default=default, key=f"sh{file.file_id}")
        if not sheets:
            return
        chosen = {s: frames[s] for s in sheets}
        if any("Supplier (sheet name)" in f for f in chosen.values()):
            st.warning("Supplier names were taken from the sheet tab names. Check them below.")
        columns = list(dict.fromkeys(c for f in chosen.values() for c in f.columns))
        signature = "|".join(sorted(map(importer.key, columns)))
        saved = load("mappings")
        match = saved[saved.signature == signature] if "signature" in saved else saved
        remembered = json.loads(match.mapping.iloc[-1]) if len(match) else {}
        slot = {t: f"map{file.file_id}{t}" for t in importer.ALIASES}
        for target, column in remembered.items():
            if column in columns and target in slot:
                st.session_state.setdefault(slot[target], column)
        api_key = secret("ANTHROPIC_API_KEY")
        if api_key and st.button("Ask AI to match the columns",
                                 help="Sends column names and five rows to the Claude API"):
            found = ai_mapper.suggest(chosen[sheets[0]], list(importer.ALIASES), api_key,
                                      secret("ANTHROPIC_MODEL", "claude-haiku-5-5"))
            for target, column in found.items():
                st.session_state[slot[target]] = column
        automatic = importer.match(list(chosen[sheets[0]].columns), chosen[sheets[0]])
        overrides = {}
        with st.expander("Check the columns", expanded=not {"unit_price", "total_cost"} & set(automatic)):
            cols = st.columns(5)
            for i, target in enumerate(importer.ALIASES):
                pick = cols[i % 5].selectbox(
                    target.replace("_", " "), columns, index=None, key=slot[target],
                    placeholder=f"Found: {automatic[target]}" if target in automatic else "Not found")
                if pick:
                    overrides[target] = pick
        currency = st.selectbox("Prices in this file are in", list(rates))
        existing = load("purchases")
        prepared = importer.prepare(chosen, overrides, existing)
        notes = prepared.attrs.get("notes", [])
        data, skipped = clean(prepared)
        data[["unit_price", "total_cost"]] *= rates[currency]
        fresh = importer.new_rows(data, existing)
        st.info(f"{len(fresh):,} new purchase lines from {fresh.supplier.nunique()} suppliers and "
                f"{fresh['product'].nunique():,} products. {len(data) - len(fresh):,} already saved, "
                f"{skipped:,} without a supplier or product.")
        for note in notes:
            st.caption(note)
        shown = ["order_date", "supplier", "product", "quantity", "unit_price", "total_cost"]
        st.dataframe(fresh[shown].head(8), hide_index=True)
        blank = {c.replace("_", " "): fresh[c].isna().mean() for c in ["order_date", "quantity", "unit_price"]}
        gaps = [f"{name} is blank on {share:.0%} of lines" for name, share in blank.items() if share > 0.05]
        if gaps:
            st.warning("; ".join(gaps) + ".")
        allowed = True
        if len(fresh) and max(blank["quantity"], blank["unit price"]) > 0.5:
            st.error("Most quantities or prices could not be read. Choose the right columns under "
                     "Check the columns.")
            allowed = st.checkbox("These values are really missing, import anyway")
        if st.button("Import", type="primary", disabled=fresh.empty or not allowed):
            append("purchases", fresh)
            if overrides:
                append("mappings", [{"signature": signature, "mapping": json.dumps(overrides)}])
            st.session_state.flash = f"Imported {len(fresh):,} purchase lines."
            st.rerun()
    except Exception as error:
        st.error(f"Could not import this file: {error}")
