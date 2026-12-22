"""Version orders defined by the four Exposure ecosystems."""
import re
from functools import lru_cache

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
N = r"(?:0|[1-9][0-9]{0,8})"
CORE = rf"({N})\.({N})\.({N})"
IDENTS = r"[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*"
PLAIN = re.compile(CORE)
WREN = re.compile(CORE + rf"(?:-({IDENTS}))?(?:\+{IDENTS})?")
HERON = re.compile(rf"(?:({N})!)?({N}(?:\.{N}){{0,4}})(?:(a|b|rc|\.post|\.dev)({N}))?")
CRANE = re.compile(rf"(?:({N}):)?([0-9][a-zA-Z0-9.+~]*)(?:-([a-zA-Z0-9.+~]+))?")
RANK = {".dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, ".post": 5}


def pack(eco, name):
    return name if eco == "plain" else eco + "/" + name


def unpack(package):
    eco, separator, name = package.partition("/")
    return (eco, name) if separator else ("plain", package)


def invalid():
    from common import Fault
    raise Fault(422, "validation_failed")


def crane_part(part):
    key = []
    for letters, digits in re.findall(r"([^0-9]*)([0-9]*)", part):
        if not letters and not digits:
            continue
        for ch in letters:
            key.append({"~": 0, ".": 130, "+": 131}.get(ch, ord(ch)))
        if len(digits) > 9:
            invalid()
        key.extend((1, int(digits or "0")))
    # Compare the exhausted part with a possible trailing tilde on the other side.
    return tuple(key + [1, 0])


def version_key(eco, value):
    if type(value) is not str or len(value) > 64 or eco not in ECOSYSTEMS:
        invalid()
    return _key(eco, value)


@lru_cache(maxsize=32768)
def _key(eco, value):
    match = {"plain": PLAIN, "wren": WREN, "heron": HERON, "crane": CRANE}[eco].fullmatch(value)
    if match is None:
        invalid()
    g = match.groups()
    if eco == "plain":
        return tuple(map(int, g))
    if eco == "wren":
        ids = []
        if g[3]:
            for item in g[3].split("."):
                if item.isdigit():
                    if not re.fullmatch(N, item):
                        invalid()
                    ids.append((1, int(item)))
                else:
                    ids.append((0, item))
        return (*map(int, g[:3]), g[3] is None, tuple(ids))
    if eco == "heron":
        epoch, release, tag, suffix = g
        parts = tuple(map(int, release.split(".")))
        return (int(epoch or 0), parts + (0,) * (5 - len(parts)), RANK[tag], int(suffix or 0))
    epoch, upstream, revision = g
    return (int(epoch or 0), crane_part(upstream), crane_part(revision or "0"))
