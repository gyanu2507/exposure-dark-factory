import hashlib
import json
import os
import re
import sys
import threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, unquote, urlsplit

import common
import domain
import storage
from common import Fault, encode, require

DB_PATH = os.environ.get("EXPOSURE_DB", "exposure.sqlite3")

ROUTES = [
    ("POST", r"/yanks", "yank", ("feed",)),
    ("POST", r"/freezes", "freeze", ("team", "ops")),
    ("POST", r"/tokens", "tokens", ("ops",)),
    ("POST", r"/releases", "release", ("feed",)),
    ("POST", r"/advisories", "advisory", ("feed",)),
    ("POST", r"/advisories/([^/]+)/exploited", "exploited", ("feed",)),
    ("GET", r"/advisories/([^/]+)", "advisory", ("ops",)),
    ("POST", r"/deployments/([^/]+)/scans", "scan", ("scanner",)),
    ("POST", r"/deployments/([^/]+)/changes", "change", ("ops",)),
    ("GET", r"/deployments/([^/]+)", "deployment", ("team", "ops")),
    ("GET", r"/exposures", "exposures", ("team", "ops")),
    ("POST", r"/plans", "plan", ("ops",)),
    ("GET", r"/summary", "summary", ("ops",)),
]


def caller_for(db, header):
    if header and header.startswith("Bearer "):
        row = db.execute("SELECT caller FROM tokens WHERE token=? AND current=1",
                         (encode(header[7:]),)).fetchone()
        if row:
            return row[0]
    raise Fault(401, "unauthenticated")


def check_deployment(db, ident, team):
    row = db.execute("SELECT team_id FROM deployments WHERE id=?", (ident,)).fetchone()
    if not row or (team is not None and row[0] != team):
        raise Fault(404, "not_found")


def exposure_filters(db, query, team):
    pairs = parse_qsl(query, keep_blank_values=True)
    filters = dict(pairs)
    if "deployment_id" in filters:
        check_deployment(db, filters["deployment_id"], team)
    require(len(filters) == len(pairs) and filters.keys() <= {"deployment_id", "limit", "after", "ecosystem"})
    if "ecosystem" in filters:
        require(filters["ecosystem"] in common.ECOSYSTEMS)
    if "limit" in filters:
        raw = filters["limit"]
        require(re.fullmatch(r"[0-9]+", raw))
        limit = int(raw)
        common.integer(limit, 1, 500)
        filters["limit"] = limit
    if "after" in filters:
        ids = filters["after"].split("/")
        require(len(ids) == 2 and all(common.ID.fullmatch(i) for i in ids))
    return filters


def mutation(db, op, ident, path, caller, key, b, canonical, day):
    common.body(op, b)
    require(key is not None and 1 <= len(key) <= 200)
    row = db.execute("SELECT * FROM replies WHERE caller=? AND key=?", (caller, key)).fetchone()
    if row:
        if path != row["path"] or canonical != row["body"]:
            raise Fault(409, "idempotency_key_reuse")
        return row["status"], json.loads(row["response"])

    db.execute("SAVEPOINT operation")
    try:
        if b["day"] < day:
            raise Fault(409, "stale_time")
        if op == "freeze":
            team = caller[5:] if caller.startswith("team/") else None
            check_deployment(db, b["deployment_id"], team)
            db.execute("INSERT INTO freezes VALUES (?,?,?,?)",
                       (b["deployment_id"], str(b["from"]), str(b["until"]), str(b["day"])))
            status, response = 201, {"freeze": b}
        elif op == "tokens":
            status, response = storage.rotate(db, b)
        else:
            common.internalize(b)
            status, response = domain.write(db, op, ident, b)
            common.externalize(response)
        db.execute("UPDATE generation SET revision=revision+1")
        if b["day"] > day:
            db.execute("UPDATE clock SET day=?", (str(b["day"]),))
    except Fault as e:
        db.execute("ROLLBACK TO operation")
        status, response = e.status, e.body()
    db.execute("RELEASE operation")
    db.execute("INSERT INTO replies VALUES (?,?,?,?,?,?)",
               (caller, key, path, canonical, status, encode(response)))
    return status, response


def unique_fields(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


class Service(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True

    def __init__(self, *args):
        super().__init__(*args)
        self.summary_lock = threading.Lock()
        self.summary_revision = None
        self.summary_result = None

    def summary(self, db, day):
        # Both reads use the request's SQLite snapshot, including during reset.
        revision = db.execute("SELECT revision FROM generation").fetchone()[0]
        with self.summary_lock:
            if revision != self.summary_revision:
                self.summary_result = domain.read(db, "summary", None, {}, None, day)
                self.summary_revision = revision
            return self.summary_result


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_request(self, *args):
        pass

    def setup(self):
        super().setup()
        self.db = storage.connect(DB_PATH)

    def finish(self):
        try:
            self.db.close()
        finally:
            super().finish()

    def json_body(self):
        self.raw_body = b""
        require(self.headers.get("Transfer-Encoding") is None)
        length = self.headers.get("Content-Length", "")
        require(re.fullmatch(r"[0-9]+", length))
        try:
            self.raw_body = self.rfile.read(int(length))
            return json.loads(self.raw_body.decode("utf-8"), object_pairs_hook=unique_fields,
                              parse_float=lambda _: require(False), parse_constant=lambda _: require(False))
        except (ValueError, OverflowError, RecursionError) as e:
            raise Fault(422, "validation_failed") from e

    def dispatch(self):
        db = self.db
        target = urlsplit(self.path)
        path = unquote(target.path)
        method = self.command
        if method == "GET" and path == "/dashboard":
            return 200, self.server.dashboard
        if method == "GET" and path == "/health":
            return 200, {"healthy": True}
        # Read the body before taking the write lock. Report parsing errors only
        # after checking the caller and path.
        if method == "POST":
            try:
                self.payload = self.json_body()
                self.invalid_body = False
            except Fault:
                self.payload = None
                self.invalid_body = True
                self.close_connection = True

        db.execute("BEGIN IMMEDIATE" if method == "POST" else "BEGIN")
        if path == "/_test/export" and method == "GET":
            return 200, storage.export_state(db, self.server.tables)
        if path in ("/_test/import", "/_test/reset") and method == "POST":
            require(not self.invalid_body)
            fn = storage.reset if path.endswith("/reset") else storage.import_state
            fn(db, self.server.tables, self.payload)
            db.execute("UPDATE generation SET revision=revision+1")
            return 204, None
        caller = caller_for(db, self.headers.get("Authorization"))
        role = caller.split("/", 1)[0]
        team = caller[5:] if role == "team" else None
        for verb, pattern, op, roles in ROUTES:
            match = re.fullmatch(pattern, path)
            if verb != method or not match:
                continue
            ident = match.group(1) if match.groups() else None
            if method == "POST":
                keys = self.headers.get_all("Idempotency-Key", [])
                key = keys[0] if len(keys) == 1 and 1 <= len(keys[0]) <= 200 else None
                if self.invalid_body:
                    canonical = "raw:" + hashlib.sha256(self.raw_body).hexdigest()
                else:
                    canonical = encode(self.payload)
                try:
                    self.check_access(path, ident, team, role, roles)
                    require(not self.invalid_body)
                    day = int(db.execute("SELECT day FROM clock").fetchone()[0])
                    return mutation(db, op, ident, path, caller, key, self.payload, canonical, day)
                except Fault as e:
                    if key is not None:
                        # A refusal before replay lookup still binds an unused key.
                        # Later validation failures cannot overwrite its first response.
                        db.execute("INSERT INTO replies VALUES (?,?,?,?,?,?) "
                                   "ON CONFLICT(caller,key) DO NOTHING",
                                   (caller, key, path, canonical, e.status, encode(e.body())))
                    return e.status, e.body()
            self.check_access(path, ident, team, role, roles)
            day = int(db.execute("SELECT day FROM clock").fetchone()[0])
            if op == "summary":
                return 200, self.server.summary(db, day)
            filters = exposure_filters(db, target.query, team) if op == "exposures" else {}
            return 200, common.externalize(domain.read(db, op, ident, filters, team, day))
        raise Fault(404, "not_found")

    def check_access(self, path, ident, team, role, roles):
        if role not in roles:
            raise Fault(403, "forbidden")
        if ident is not None:
            if path.startswith("/deployments/"):
                check_deployment(self.db, ident, team)
            elif not self.db.execute("SELECT 1 FROM advisories WHERE advisory_id=?", (ident,)).fetchone():
                raise Fault(404, "not_found")

    def handle_api(self):
        try:
            status, response = self.dispatch()
            payload = response if isinstance(response, bytes) else (b"" if response is None else encode(response).encode("ascii"))
            self.db.commit()
        except Fault as e:
            self.db.rollback()
            status, payload = e.status, encode(e.body()).encode("ascii")
        except Exception:
            self.db.rollback()
            raise
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", "text/html; charset=utf-8" if payload.startswith(b"<!doctype") else "application/json")
        self.send_header("Content-Length", str(len(payload)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    do_GET = do_POST = handle_api


if __name__ == "__main__":
    sys.set_int_max_str_digits(0)
    tables = storage.initialize(DB_PATH)
    with Service(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler) as service:
        service.dashboard = Path(__file__).with_name("dashboard.html").read_bytes()
        service.tables = tables
        service.serve_forever()
