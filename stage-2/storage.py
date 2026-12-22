import base64
import hashlib
import json
import sqlite3
import zlib

import domain
from common import Fault, encode, fields, require, reset_body

SCHEMA = """
CREATE TABLE IF NOT EXISTS freezes (deployment_id TEXT, start_day TEXT, end_day TEXT, day TEXT);
CREATE TABLE IF NOT EXISTS clock (day TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS teams (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS tokens (
    token TEXT PRIMARY KEY, caller TEXT NOT NULL, current INTEGER NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS active_caller ON tokens(caller) WHERE current=1;
CREATE TABLE IF NOT EXISTS deployments (
    id TEXT PRIMARY KEY, team_id TEXT NOT NULL, criticality INTEGER NOT NULL,
    windows TEXT NOT NULL, last_scan_day TEXT);
CREATE TABLE IF NOT EXISTS replies (
    caller TEXT, key TEXT, path TEXT NOT NULL, body TEXT NOT NULL,
    status INTEGER NOT NULL, response TEXT NOT NULL, PRIMARY KEY(caller,key))
    WITHOUT ROWID;
"""


def connect(path):
    db = sqlite3.connect(path, isolation_level=None, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA synchronous=FULL")
    return db


def initialize(path):
    db = connect(path)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='clock'").fetchone():
            db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + domain.SCHEMA +
                             "\n; INSERT INTO clock VALUES ('0'); COMMIT;")
        db.execute("CREATE TABLE IF NOT EXISTS generation (id INTEGER PRIMARY KEY, revision INTEGER NOT NULL)")
        db.execute("INSERT OR IGNORE INTO generation VALUES (1,0)")
        return tuple(r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name != 'generation' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ))
    finally:
        db.close()


def clear(db, tables):
    for table in tables:
        db.execute(f'DELETE FROM "{table}"')


def reset(db, tables, b):
    reset_body(b)
    clear(db, tables)
    db.execute("INSERT INTO clock VALUES ('0')")
    credentials = [(encode(b[r + "_token"]), r, 1) for r in ("feed", "scanner", "ops")]
    for t in b["teams"]:
        db.execute("INSERT INTO teams VALUES (?)", (t["team_id"],))
        credentials.append((encode(t["token"]), "team/" + t["team_id"], 1))
    db.executemany("INSERT INTO tokens VALUES (?,?,?)", credentials)
    db.executemany("INSERT INTO deployments VALUES (?,?,?,?,NULL)", (
        (d["deployment_id"], d["team_id"], d["criticality"], encode(d["windows"]))
        for d in b["deployments"]
    ))


def rotate(db, b):
    if "team_id" in b:
        ident = b["team_id"]
        if not db.execute("SELECT 1 FROM teams WHERE id=?", (ident,)).fetchone():
            raise Fault(404, "not_found")
        caller = "team/" + ident
        field = "team_id"
    else:
        field = "role"
        caller = b[field]
    token = encode(b["token"])
    if db.execute("SELECT 1 FROM tokens WHERE token=?", (token,)).fetchone():
        raise Fault(409, "token_taken")
    db.execute("UPDATE tokens SET current=0 WHERE caller=? AND current=1", (caller,))
    db.execute("INSERT INTO tokens VALUES (?,?,1)", (token, caller))
    return 200, {"token": {field: b[field], "day": b["day"]}}


def export_state(db, tables):
    rows = {t: [tuple(r) for r in db.execute(f'SELECT * FROM "{t}"')] for t in tables}
    packed = zlib.compress(encode(rows).encode("ascii"), level=1)
    return {"format": "exposure-stage-2", "checksum": hashlib.sha256(packed).hexdigest(),
            "data": base64.b64encode(packed).decode("ascii")}


def import_state(db, tables, document):
    fields(document, ("format", "checksum", "data"))
    require(document["format"] in ("exposure-stage-1", "exposure-stage-2") and type(document["data"]) is str)
    try:
        packed = base64.b64decode(document["data"], validate=True)
        require(document["checksum"] == hashlib.sha256(packed).hexdigest())
        rows = json.loads(zlib.decompress(packed))
        if document["format"] == "exposure-stage-1":
            fields(rows, set(tables) - {"freezes"})
            rows["freezes"] = []
            for row in rows["releases"]:
                require(type(row) is list and len(row) == 3)
                row.append(None)
        fields(rows, tables)
        require(len(rows["clock"]) == 1)
        clear(db, tables)
        for table in tables:
            width = len(db.execute(f'PRAGMA table_info("{table}")').fetchall())
            require(type(rows[table]) is list)
            require(all(type(row) is list and len(row) == width for row in rows[table]))
            placeholders = ",".join("?" for _ in range(width))
            db.executemany(f'INSERT INTO "{table}" VALUES ({placeholders})', rows[table])
    except (TypeError, ValueError, OverflowError, sqlite3.Error, zlib.error) as e:
        raise Fault(422, "validation_failed") from e
