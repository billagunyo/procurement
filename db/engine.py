"""PostgreSQL when DATABASE_URL is set (online), otherwise SQLite files (local)."""
import os
import re
from functools import lru_cache
from pathlib import Path

import streamlit as st
from sqlalchemy import create_engine

DATA = Path(__file__).resolve().parents[1] / "data"


def database_url():
    try:
        return st.secrets.get("DATABASE_URL") or os.getenv("DATABASE_URL")
    except FileNotFoundError:
        return os.getenv("DATABASE_URL")


@lru_cache(maxsize=None)
def _create(url):
    return create_engine(url, pool_pre_ping=True)


def engine(tenant_id=None):
    """Return (engine, schema). Each business has its own schema or its own file."""
    url = database_url()
    if url:
        url = re.sub(r"^postgres(ql)?://", "postgresql+psycopg2://", url)
        return _create(url), "platform" if tenant_id is None else f"tenant_{int(tenant_id)}"
    path = DATA / "registry.db" if tenant_id is None else DATA / "tenants" / f"tenant_{int(tenant_id)}.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return _create(f"sqlite:///{path}"), None
