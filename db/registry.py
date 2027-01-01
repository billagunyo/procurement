"""Master registry: businesses, users and password hashes."""
import hashlib, hmac, os, secrets
from contextlib import contextmanager

from sqlalchemy import inspect, text

from db.engine import engine

_ready = set()


@contextmanager
def connect():
    """Yield a query runner. {t} in a query stands for the schema prefix."""
    db, schema = engine()
    prefix = f"{schema}." if schema else ""
    with db.begin() as con:
        def run(sql, **values):
            return con.execute(text(sql.format(t=prefix)), values)

        if str(db.url) not in _ready:
            if schema:
                run(f"create schema if not exists {schema}")
            key, blob = ("serial", "bytea") if schema else ("integer", "blob")
            run(f"create table if not exists {{t}}tenants(id {key} primary key, name text unique, "
                "active int default 1)")
            run(f"create table if not exists {{t}}users(username text primary key, salt {blob}, hash {blob}, "
                "tenant_id int, active int default 1, role text default 'staff')")
            if "role" not in [c["name"] for c in inspect(con).get_columns("users", schema=schema)]:
                run("alter table {t}users add column role text default 'manager'")
            _ready.add(str(db.url))
        yield run


def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def set_user(username, password, tenant_id, role=None):
    """Create a user or reset a password. A tenant_id of None marks the platform owner."""
    username = username.strip().lower()
    if not username or len(password) < 8:
        raise ValueError("Enter a username and a password of at least 8 characters.")
    with connect() as run:
        row = run("select tenant_id, role from {t}users where username=:u", u=username).fetchone()
        if row and row[0] != tenant_id:
            raise ValueError("That username belongs to another account.")
        salt = secrets.token_bytes(16)
        run("delete from {t}users where username=:u", u=username)
        run("insert into {t}users(username, salt, hash, tenant_id, active, role) "
            "values(:u, :s, :h, :i, 1, :r)", u=username, s=salt, h=_hash(password, salt), i=tenant_id,
            r=role or (row[1] if row else "staff"))


def ensure_owner(password=None):
    """A password in Secrets always applies to the owner account, even if it already exists."""
    password = password or os.getenv("MASTER_PASSWORD")
    with connect() as run:
        exists = run("select 1 from {t}users where username='owner'").fetchone()
    if password:
        set_user("owner", str(password), None)
    elif not exists:
        password = secrets.token_urlsafe(9)
        set_user("owner", password, None)
        print(f"\nOwner account created. Username: owner  Password: {password}\n", flush=True)


def account(username):
    """Return the tenant for an enabled user of an active business, otherwise None."""
    with connect() as run:
        return run("select u.tenant_id, t.name, u.salt, u.hash, u.role from {t}users u "
                   "left join {t}tenants t on t.id=u.tenant_id where u.username=:u and u.active=1 "
                   "and (u.tenant_id is null or t.active=1)", u=username.strip().lower()).fetchone()


def verify(username, password):
    row = account(username)
    return bool(row) and hmac.compare_digest(_hash(password, bytes(row[2])), bytes(row[3]))


def add_tenant(name, username, password):
    if not name.strip() or not username.strip() or len(password) < 8:
        raise ValueError("Enter a business name, username and password of at least 8 characters.")
    with connect() as run:
        if run("select 1 from {t}users where username=:u", u=username.strip().lower()).fetchone():
            raise ValueError("That username is taken.")
        tenant_id = run("insert into {t}tenants(name) values(:n) returning id", n=name.strip()).scalar()
    set_user(username, password, tenant_id, "manager")


def set_active(table, key, value):
    column = {"tenants": "id", "users": "username"}[table]
    with connect() as run:
        run(f"update {{t}}{table} set active=:v where {column}=:k", v=int(value), k=key)


def set_role(username, role):
    with connect() as run:
        run("update {t}users set role=:r where username=:u", r=role, u=username)


def listing():
    with connect() as run:
        tenants = run("select id, name, active from {t}tenants order by id").fetchall()
        users = run("select username, tenant_id, active, role from {t}users "
                    "where tenant_id is not null order by username").fetchall()
    return tenants, users
