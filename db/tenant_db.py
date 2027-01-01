"""Business data, isolated per tenant."""
import pandas as pd
import streamlit as st
from sqlalchemy import inspect, text

from db.engine import engine

TABLES = {"purchases", "prices", "suppliers", "products", "imports", "history", "mappings"}


@st.cache_data(ttl=300, show_spinner=False)
def _read(tenant_id, name):
    db, schema = engine(tenant_id)
    if not inspect(db).has_table(name, schema=schema):
        return None
    prefix = f"{schema}." if schema else ""
    with db.connect() as con:
        return pd.read_sql(text(f'select * from {prefix}"{name}"'), con)


def load(tenant_id, name, columns):
    assert name in TABLES
    frame = _read(tenant_id, name)
    return pd.DataFrame(columns=columns) if frame is None else frame


def save(tenant_id, name, frame):
    assert name in TABLES
    db, schema = engine(tenant_id)
    with db.begin() as con:
        if schema:
            con.execute(text(f"create schema if not exists {schema}"))
        frame.to_sql(name, con, schema=schema, if_exists="replace", index=False, chunksize=1000)
    _read.clear()
