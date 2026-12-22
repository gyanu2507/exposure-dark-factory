import json
import re

from versions import ECOSYSTEMS, pack, unpack, version_key

ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
PACKAGE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
COMPONENT = r"(?:0|[1-9][0-9]{0,8})"
VERSION = re.compile(rf"{COMPONENT}\.{COMPONENT}\.{COMPONENT}")


class Fault(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code

    def body(self):
        return {"error": {"code": self.code, "message": self.code.replace("_", " ")}}


def require(condition):
    if not condition:
        raise Fault(422, "validation_failed")


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fields(obj, required, optional=()):
    require(type(obj) is dict and set(required) <= obj.keys() <= set(required) | set(optional))


def integer(value, low, high=None):
    require(type(value) is int and value >= low and (high is None or value <= high))


def string(value, pattern=None):
    require(type(value) is str and value and (pattern is None or pattern.fullmatch(value)))


def array(value):
    require(type(value) is list)


def windows(values):
    array(values)
    require(values)
    for value in values:
        integer(value, 0, 6)
    require(len(values) == len(set(values)))


def reset_body(b):
    fields(b, ("teams", "deployments", "feed_token", "scanner_token", "ops_token"))
    tokens = [b[name + "_token"] for name in ("feed", "scanner", "ops")]
    team_ids = set()
    array(b["teams"])
    for t in b["teams"]:
        fields(t, ("team_id", "token"))
        string(t["team_id"], ID)
        require(t["team_id"] not in team_ids)
        team_ids.add(t["team_id"])
        tokens.append(t["token"])
    for token in tokens:
        string(token)
    require(len(set(tokens)) == len(tokens))
    ids = set()
    array(b["deployments"])
    for d in b["deployments"]:
        fields(d, ("deployment_id", "team_id", "criticality", "windows"))
        string(d["deployment_id"], ID)
        string(d["team_id"], ID)
        require(d["deployment_id"] not in ids and d["team_id"] in team_ids)
        ids.add(d["deployment_id"])
        integer(d["criticality"], 1, 5)
        windows(d["windows"])


REQUIRED = {
    "release": ("package", "version"),
    "yank": ("package", "version"),
    "freeze": ("deployment_id", "from", "until"),
    "advisory": ("package", "advisory_id", "severity", "likelihood", "ranges"),
    "exploited": (),
    "scan": ("packages",),
    "change": (),
    "plan": ("slots",),
    "tokens": ("token",),
}


def body(op, b):
    optional = {"tokens": ("team_id", "role"), "change": ("criticality", "windows")}
    if op in ("yank", "release", "advisory"):
        optional[op] = ("ecosystem",)
    fields(b, ("day", *REQUIRED[op]), optional.get(op, ()))
    integer(b["day"], 0)
    if "package" in b:
        string(b["package"], PACKAGE)
        eco = b.get("ecosystem", "plain")
        require(eco in ECOSYSTEMS)
    if op in ("release", "yank"):
        version_key(eco, b["version"])
    elif op == "freeze":
        string(b["deployment_id"], ID)
        integer(b["from"], b["day"])
        integer(b["until"], b["from"])
    elif op == "advisory":
        string(b["advisory_id"], ID)
        integer(b["severity"], 0, 100)
        integer(b["likelihood"], 0, 1000)
        array(b["ranges"])
        require(1 <= len(b["ranges"]) <= 10)
        for span in b["ranges"]:
            fields(span, ("introduced", "fixed"))
            start, end = span["introduced"], span["fixed"]
            for v in (start, end):
                if v is not None:
                    version_key(eco, v)
            if start is not None and end is not None:
                require(version_key(eco, start) < version_key(eco, end))
    elif op == "scan":
        array(b["packages"])
        seen = set()
        for p in b["packages"]:
            fields(p, ("package", "version"), ("ecosystem",))
            string(p["package"], PACKAGE)
            eco = p.get("ecosystem", "plain")
            require(eco in ECOSYSTEMS)
            version_key(eco, p["version"])
            name = (eco, p["package"])
            require(name not in seen)
            seen.add(name)
    elif op == "change":
        require("criticality" in b or "windows" in b)
        if "criticality" in b:
            integer(b["criticality"], 1, 5)
        if "windows" in b:
            windows(b["windows"])
    elif op == "plan":
        integer(b["slots"], 0, 1000)
    elif op == "tokens":
        string(b["token"])
        require(("team_id" in b) != ("role" in b))
        if "team_id" in b:
            string(b["team_id"], ID)
        else:
            require(b["role"] in ("feed", "scanner"))


def internalize(b):
    if "package" in b:
        b["package"] = pack(b.pop("ecosystem", "plain"), b["package"])
    for item in b.get("packages", ()):
        internalize(item)


def externalize(obj):
    if isinstance(obj, list):
        for item in obj:
            externalize(item)
    elif isinstance(obj, dict):
        if "package" in obj:
            obj["ecosystem"], obj["package"] = unpack(obj["package"])
        for value in obj.values():
            if isinstance(value, (dict, list)):
                externalize(value)
    return obj
