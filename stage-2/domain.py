"""Inventory, advisory matching, and maintenance-window patch planning."""

from bisect import bisect_left
from collections import defaultdict
from itertools import accumulate
from functools import lru_cache
import json

from common import Fault
from versions import unpack, version_key


SCHEMA = """
CREATE TABLE IF NOT EXISTS releases(
    package TEXT NOT NULL, version TEXT NOT NULL, day TEXT NOT NULL,
    yanked_day TEXT DEFAULT NULL,
    PRIMARY KEY(package, version)
);
CREATE TABLE IF NOT EXISTS advisories(
    advisory_id TEXT PRIMARY KEY, package TEXT NOT NULL, ranges TEXT NOT NULL,
    severity INTEGER NOT NULL, likelihood INTEGER NOT NULL,
    published_day TEXT NOT NULL, exploited_day TEXT
);
CREATE INDEX IF NOT EXISTS by_package ON advisories(package);
CREATE TABLE IF NOT EXISTS inventory(
    deployment_id TEXT NOT NULL, package TEXT NOT NULL, version TEXT NOT NULL,
    PRIMARY KEY(deployment_id, package)
);
CREATE INDEX IF NOT EXISTS running_package ON inventory(package, version);
CREATE TABLE IF NOT EXISTS exposures(
    deployment_id TEXT NOT NULL, advisory_id TEXT NOT NULL,
    opened_day TEXT NOT NULL, fix_by TEXT NOT NULL,
    PRIMARY KEY(deployment_id, advisory_id)
);
CREATE TABLE IF NOT EXISTS plans(day TEXT PRIMARY KEY, slots INTEGER NOT NULL, upgrades TEXT NOT NULL);
"""


@lru_cache(maxsize=4096)
def intervals(eco, encoded):
    return tuple((version_key(eco, r["introduced"]) if r["introduced"] else None,
                  version_key(eco, r["fixed"]) if r["fixed"] else None)
                 for r in json.loads(encoded))


def affected(eco, version, encoded):
    key = version_key(eco, version)
    return any((lo is None or lo <= key) and (hi is None or key < hi)
               for lo, hi in intervals(eco, encoded))


def allowance(severity):
    if severity >= 90:
        return 7
    if severity >= 70:
        return 30
    if severity >= 40:
        return 90
    return 180


def advisory(db, ident):
    record = dict(db.execute("SELECT * FROM advisories WHERE advisory_id=?", (ident,)).fetchone())
    record["ranges"] = json.loads(record["ranges"])
    record["published_day"] = int(record["published_day"])
    if record["exploited_day"] is not None:
        record["exploited_day"] = int(record["exploited_day"])
    return {"advisory": record}


def deployment(db, ident):
    record = dict(db.execute("SELECT * FROM deployments WHERE id=?", (ident,)).fetchone())
    record["deployment_id"] = record.pop("id")
    record["windows"] = json.loads(record["windows"])
    if record["last_scan_day"] is not None:
        record["last_scan_day"] = int(record["last_scan_day"])
    record["packages"] = [dict(r) for r in db.execute(
        "SELECT package, version FROM inventory WHERE deployment_id=?", (ident,))]
    record["packages"].sort(key=lambda item: unpack(item["package"]))
    return {"deployment": record}


def released_version(db, pkg, version):
    row = db.execute("SELECT version FROM releases WHERE package=? AND version=?", (pkg, version)).fetchone()
    if row:
        return row[0]
    eco, _ = unpack(pkg)
    if eco != "plain":
        key = version_key(eco, version)
        for candidate, in db.execute("SELECT version FROM releases WHERE package=?", (pkg,)):
            if version_key(eco, candidate) == key:
                return candidate
    return None


def release(db, ident, body):
    pkg, version = body["package"], body["version"]
    if released_version(db, pkg, version) is not None:
        raise Fault(409, "already_released")
    db.execute("INSERT INTO releases(package, version, day) VALUES(?,?,?)", (pkg, version, str(body["day"])))
    return 201, {"release": body}


def yank(db, ident, body):
    pkg = body["package"]
    version = released_version(db, pkg, body["version"])
    if version is None:
        raise Fault(409, "unknown_release")
    changed = db.execute("UPDATE releases SET yanked_day=? "
                         "WHERE package=? AND version=? AND yanked_day IS NULL",
                         (str(body["day"]), pkg, version))
    if not changed.rowcount:
        raise Fault(409, "already_yanked")
    return 200, {"yank": {**body, "version": version}}


def publish(db, ident, body):
    adv_id, package, day = body["advisory_id"], body["package"], body["day"]
    ranges = json.dumps(body["ranges"])
    inserted = db.execute(
        "INSERT OR IGNORE INTO advisories VALUES(?,?,?,?,?,?,NULL)",
        (adv_id, package, ranges, body["severity"], body["likelihood"], str(day)))
    if not inserted.rowcount:
        raise Fault(409, "already_exists")
    due = str(day + allowance(body["severity"]))
    rows = db.execute("SELECT deployment_id, version FROM inventory WHERE package=?", (package,))
    db.executemany("INSERT INTO exposures VALUES(?,?,?,?)",
                   ((r[0], adv_id, str(day), due) for r in rows if affected(unpack(package)[0], r[1], ranges)))
    return 201, advisory(db, adv_id)


def flag(db, ident, body):
    changed = db.execute("UPDATE advisories SET exploited_day=? "
                         "WHERE advisory_id=? AND exploited_day IS NULL", (str(body["day"]), ident))
    if not changed.rowcount:
        raise Fault(409, "already_exploited")
    return 200, advisory(db, ident)


def scan(db, ident, body):
    packages = {r["package"]: r["version"] for r in body["packages"]}
    old = dict(db.execute("SELECT package,version FROM inventory WHERE deployment_id=?", (ident,)))
    updates = [(pkg, ver) for pkg, ver in packages.items() if old.get(pkg) != ver]
    for pkg, ver in updates:
        if released_version(db, pkg, ver) is None:
            raise Fault(409, "unknown_release")
    removals = old.keys() - packages.keys()
    day = body["day"]
    for pkg in removals:
        db.execute("DELETE FROM exposures WHERE deployment_id=? AND advisory_id IN "
                   "(SELECT advisory_id FROM advisories WHERE package=?)", (ident, pkg))
        db.execute("DELETE FROM inventory WHERE deployment_id=? AND package=?", (ident, pkg))
    for pkg, ver in updates:
        db.execute("INSERT OR REPLACE INTO inventory VALUES(?,?,?)", (ident, pkg, ver))
        for aid, ranges, severity in db.execute(
                "SELECT advisory_id,ranges,severity FROM advisories WHERE package=?", (pkg,)):
            if affected(unpack(pkg)[0], ver, ranges):
                db.execute("INSERT OR IGNORE INTO exposures VALUES(?,?,?,?)",
                           (ident, aid, str(day), str(day + allowance(severity))))
            elif pkg in old:
                db.execute("DELETE FROM exposures WHERE deployment_id=? AND advisory_id=?", (ident, aid))
    db.execute("UPDATE deployments SET last_scan_day=? WHERE id=?", (str(day), ident))
    return 200, deployment(db, ident)


def change(db, ident, body):
    if "criticality" in body:
        db.execute("UPDATE deployments SET criticality=? WHERE id=?", (body["criticality"], ident))
    if "windows" in body:
        db.execute("UPDATE deployments SET windows=? WHERE id=?", (json.dumps(body["windows"]), ident))
    return 200, deployment(db, ident)


def list_exposures(db, query, team, day):
    sql = """SELECT e.deployment_id,e.advisory_id,a.package,i.version,
                    e.opened_day,e.fix_by,a.exploited_day IS NOT NULL AS exploited
             FROM exposures e JOIN advisories a USING(advisory_id)
             JOIN deployments d ON d.id=e.deployment_id
             JOIN inventory i ON i.deployment_id=e.deployment_id AND i.package=a.package
             WHERE 1=1"""
    args = []
    if team is not None:
        sql += " AND d.team_id=?"
        args.append(team)
    if "deployment_id" in query:
        sql += " AND e.deployment_id=?"
        args.append(query["deployment_id"])
    if "ecosystem" in query:
        eco = query["ecosystem"]
        if eco == "plain":
            sql += " AND instr(a.package,'/')=0"
        else:
            sql += " AND a.package GLOB ?"
            args.append(eco + "/*")
    if "after" in query:
        sql += " AND (e.deployment_id,e.advisory_id)>(?,?)"
        args.extend(query["after"].split("/"))
    limit = query.get("limit", 100)
    rows = db.execute(sql + " ORDER BY e.deployment_id,e.advisory_id LIMIT ?", (*args, limit + 1)).fetchall()
    items = []
    for row in rows[:limit]:
        item = dict(row)
        item.update(opened_day=int(item["opened_day"]), fix_by=int(item["fix_by"]),
                    exploited=bool(item["exploited"]), overdue=day > int(item["fix_by"]))
        items.append(item)
    return {"exposures": items, "has_more": len(rows) > limit}


def summary(db, day):
    # Decimal day strings compare numerically when ordered by length first.
    sql = """SELECT count(*) AS open_exposures, coalesce(sum(late),0) AS overdue,
                    coalesce(sum(flagged),0) AS exploited_open,
                    coalesce(sum(base * (1+4*late) * (1+9*flagged)),0) AS risk
             FROM (SELECT (length(e.fix_by),e.fix_by)<(?,?) AS late,
                          a.exploited_day IS NOT NULL AS flagged, a.severity*d.criticality AS base
                   FROM exposures e JOIN advisories a USING(advisory_id)
                   JOIN deployments d ON d.id=e.deployment_id)"""
    clock = str(day)
    return {"day": day, **dict(db.execute(sql, (len(clock), clock)).fetchone())}


def read(db, op, ident, query, team, day):
    if op == "advisory":
        return advisory(db, ident)
    if op == "deployment":
        return deployment(db, ident)
    if op == "exposures":
        return list_exposures(db, query, team, day)
    if op == "summary":
        return summary(db, day)
    raise ValueError(op)


class PatchChoices:
    """Precompute advisory membership and the base risk of each released version."""

    def __init__(self, eco, releases, advisories):
        self.eco = eco
        keyed = sorted((version_key(eco, version), version, yanked) for version, yanked in releases)
        keys = [key for key, _, _ in keyed]
        self.index = {key: i for i, key in enumerate(keys)}
        self.versions = [version for _, version, _ in keyed]
        self.yanked = [day is not None for _, _, day in keyed]
        count = len(keys) + 1
        toggles = [0] * count
        differences = [0] * count
        self.terms = {}
        for i, adv in enumerate(advisories):
            # Likelihood estimates future exploitation while the upgrade must wait.
            multiplier = 10000 if adv["exploited_day"] is not None else 1000 + 3 * adv["likelihood"]
            weight = adv["severity"] * multiplier
            spans = []
            for lo, hi in intervals(eco, adv["ranges"]):
                start = 0 if lo is None else bisect_left(keys, lo)
                stop = len(keys) if hi is None else bisect_left(keys, hi)
                if start < stop:
                    spans.append((start, stop))
            merged = []
            for start, stop in sorted(spans):
                if merged and merged[-1][1] >= start:
                    merged[-1][1] = max(merged[-1][1], stop)
                else:
                    merged.append([start, stop])
            for start, stop in merged:
                toggles[start] ^= 1 << i
                toggles[stop] ^= 1 << i
                differences[start] += weight
                differences[stop] -= weight
            self.terms[adv["advisory_id"]] = weight, merged
        mask = 0
        self.masks = []
        for event in toggles[:-1]:
            mask ^= event
            self.masks.append(mask)
        self.base = list(accumulate(differences))
        self.cache = {}

    def best(self, current, deadlines, day, horizon, paid=None):
        index = self.index[version_key(self.eco, current)]
        if index + 1 == len(self.versions):
            return None
        # Every newly opened exposure has at least seven days until its deadline.
        # Only exposures kept open by the target can become overdue in this window.
        late = tuple((aid, min(horizon, day + horizon - 1 - date))
                     for aid, date in deadlines if date < day + horizon - 1)
        cache_key = index, horizon, late, paid
        if cache_key in self.cache:
            return self.cache[cache_key]
        additional = [0] * (len(self.versions) + 1)
        extra_current = 0
        for aid, days in late:
            weight, spans = self.terms[aid]
            premium = 4 * days * weight
            extra_current += premium
            for start, stop in spans:
                additional[start] += premium
                additional[stop] -= premium
        current_cost = self.base[index] * horizon + extra_current
        running = sum(additional[:index+1])
        current_mask = self.masks[index]
        best = None
        for target in range(index + 1, len(self.versions)):
            running += additional[target]
            if self.yanked[target] or (paid is not None and target not in paid):
                continue
            gain = current_cost - self.base[target] * horizon - running
            if best is not None and gain < best[0]:
                continue
            closed = current_mask & ~self.masks[target]
            if closed:
                choice = gain, closed.bit_count(), target
                if best is None or choice > best:
                    best = choice
        if best is not None:
            best = best[0], best[1], self.versions[best[2]]
        self.cache[cache_key] = best
        return best


def select_upgrades(db, day, slots):
    if not slots:
        return []
    weekday = day % 7
    frozen = {dep for dep, start, end in db.execute("SELECT deployment_id,start_day,end_day FROM freezes")
              if int(start) <= day <= int(end)}
    available = {}
    for dep, criticality, encoded in db.execute("SELECT id,criticality,windows FROM deployments"):
        windows = json.loads(encoded)
        if dep not in frozen and weekday in windows:
            gap = min((w - weekday) % 7 or 7 for w in windows)
            available[dep] = criticality, gap
    if not available:
        return []
    advisories = defaultdict(list)
    for row in db.execute("SELECT advisory_id,package,ranges,exploited_day,severity,likelihood FROM advisories"):
        advisories[row["package"]].append(row)
    releases = defaultdict(list)
    for pkg, ver, yanked in db.execute("SELECT package,version,yanked_day FROM releases"):
        if pkg in advisories:
            releases[pkg].append((ver, yanked))
    due = defaultdict(list)
    for dep, pkg, aid, fix_by in db.execute(
            "SELECT e.deployment_id,a.package,e.advisory_id,e.fix_by FROM exposures e "
            "JOIN advisories a USING(advisory_id)"):
        if dep in available:
            due[dep, pkg].append((aid, int(fix_by)))
    choices = {pkg: PatchChoices(unpack(pkg)[0], releases[pkg], advisories[pkg]) for pkg in {pkg for _, pkg in due}}
    groups = defaultdict(list)
    shared_candidates = {}
    for dep, pkg, current in db.execute("SELECT deployment_id,package,version FROM inventory"):
        deadlines = due.get((dep, pkg))
        if not deadlines:
            continue
        criticality, horizon = available[dep]
        best = choices[pkg].best(current, deadlines, day, horizon)
        if best is not None:
            gain, count, version = best
            owner = dep if unpack(pkg)[0] == "plain" else ""
            groups[pkg, version, owner].append((criticality * gain, count, dep))
            if not owner:
                shared_candidates[dep, pkg] = current
    ranked = []
    for (pkg, version, owner), members in groups.items():
        # Once the slot budget is full, sharing a harmful target is optional.
        useful = members
        if len(groups) >= slots:
            useful = [entry for entry in members if entry[0] >= 0] or [max(members)]
        ranked.append((-sum(x[0] for x in useful), -sum(x[1] for x in useful),
                       pkg, version, owner, useful))
    result = []
    paid_targets = defaultdict(set)
    for _, _, pkg, version, owner, members in sorted(ranked)[:slots]:
        if not owner:
            planner = choices[pkg]
            paid_targets[pkg].add(planner.index[version_key(planner.eco, version)])
            for _, _, dep in members:
                del shared_candidates[dep, pkg]
        result.extend({"deployment_id": dep, "package": pkg, "version": version}
                      for _, _, dep in members)
    # An individually second-best upgrade can still close exposures for free.
    paid = {pkg: frozenset(targets) for pkg, targets in paid_targets.items()}
    for (dep, pkg), current in shared_candidates.items():
        if pkg in paid:
            best = choices[pkg].best(current, due[dep, pkg], day, available[dep][1], paid[pkg])
            if best is not None and best[0] >= 0:
                result.append({"deployment_id": dep, "package": pkg, "version": best[2]})
    return result


def plan(db, ident, body):
    day, slots = body["day"], body["slots"]
    if db.execute("SELECT 1 FROM plans WHERE day=?", (str(day),)).fetchone():
        raise Fault(409, "already_planned")
    upgrades = select_upgrades(db, day, slots)
    db.execute("INSERT INTO plans VALUES(?,?,?)", (str(day), slots, json.dumps(upgrades)))
    return 201, {"plan": {"day": day, "slots": slots, "upgrades": upgrades}}


WRITES = {"release": release, "yank": yank, "advisory": publish, "exploited": flag,
          "scan": scan, "change": change, "plan": plan}


def write(db, op, ident, b):
    return WRITES[op](db, ident, b)
