"""Compare reopened native scene organization with the project audit's expected scope."""
from evidence import FAIL, PASS, UNKNOWN

NAME = "Native Model Organization"
SCHEMA = "dcc-organization-native/1"
PROPERTIES = {
    "su": {"name", "kind", "parent", "tag", "definition", "business_id", "unique_group", "ancestor", "shared_with", "independent_from"},
    "max": {"name", "kind", "parent", "layer", "group_head", "group_member", "group_open", "business_id", "ancestor", "shared_with", "independent_from"},
    "blender": {"name", "kind", "parent", "collection", "instance_collection", "business_id", "ancestor", "shared_with", "independent_from"},
}
CHANNELS = {"su": {"tags", "viewport"}, "max": {"viewport", "render"}, "blender": {"viewport", "render"}}


def _ancestors(objects, node_id):
    visited = {node_id}
    while (parent := objects[node_id]["parent"]) is not None:
        if parent in visited:
            raise ValueError("Cyclic parent chain: " + parent)
        if parent not in objects:
            raise ValueError("Native parent node not exported: " + parent)
        yield parent
        visited.add(parent)
        node_id = parent


def _row(node_id, check, actual, expected, status, reason=None):
    return {
        "objects": [node_id] if node_id is not None else [],
        "inspection_key": check,
        "status": status,
        "priority": "P0",
        "reason": reason or f"{check} actual {actual!r}, expected {expected!r}",
        "actual": actual,
        "expected": expected,
    }


def _compare(objects, host, node_id, name, expected):
    if node_id not in objects:
        return _row(node_id, name, None, expected, FAIL, "Object not found in native organization manifest")
    node = objects[node_id]
    if name == "ancestor":
        actual = list(_ancestors(objects, node_id))
        return _row(node_id, name, actual, expected, PASS if expected in actual else FAIL)
    if name == "unique_group":
        if expected is not True:
            raise ValueError("unique_group requires expected=true")
        if "kind" not in node or "name" not in node or "parent" not in node:
            return _row(node_id, name, None, "Named Group", UNKNOWN)
        if node["kind"] != "group" or not node["name"]:
            return _row(node_id, name, node["kind"], "Named Group", FAIL)
        actual = [key for key, item in objects.items() if item.get("parent") == node["parent"]
                  and item.get("kind") == "group" and item.get("name") == node["name"]]
        return _row(node_id, name, actual, [node_id], PASS if actual == [node_id] else FAIL)
    if name == "collection":
        actual = node.get("collections")
        return _row(node_id, name, actual, expected, UNKNOWN if actual is None else PASS if expected in actual else FAIL)
    if name in {"shared_with", "independent_from"}:
        if not isinstance(expected, str) or node_id == expected:
            raise ValueError("Sharing relation must specify another native object")
        if expected not in objects:
            return _row(node_id, name, None, expected, FAIL, "Comparison native object not found: " + expected)
        if host == "max":
            members = node.get("instance_ids")
            shared = None if members is None else expected in members
        else:
            key = "definition" if host == "su" else "data"
            left, right = node.get(key), objects[expected].get(key)
            shared = None if left is None or right is None else left == right
        wanted = name == "shared_with"
        return _row(node_id, f"{name}/{expected}", shared, wanted,
                    UNKNOWN if shared is None else PASS if shared == wanted else FAIL)
    actual = node.get(name)
    status = UNKNOWN if name not in node else PASS if actual == expected else FAIL
    return _row(node_id, name, actual, expected, status)


def _tag_rows(objects, native, roots):
    valid_root = lambda value: value is None or isinstance(value, str) and bool(value)
    if not isinstance(roots, list) or not roots or not all(map(valid_root, roots)) or len(roots) != len(set(roots)):
        raise ValueError("SU raw edge/face check lacks a valid scope")
    violations = native["raw_tag_violations"]
    if not isinstance(violations, list):
        raise ValueError("Native scan for raw edge/face tags is missing")
    rows = []
    for root in roots:
        if root is not None and root not in objects:
            rows.append(_row(root, "raw_tags", None, "Default Tag", FAIL, "Raw edge/face check scope root not found"))
            continue
        wrong = []
        for item in violations:
            owner = item["owner"]
            if owner is not None and owner not in objects:
                raise ValueError("Raw edge/face owner native object not exported: " + str(owner))
            if root is None or root == owner or (owner is not None and root in _ancestors(objects, owner)):
                wrong.append(item)
        paths = ", ".join(f"{v['path']} ({v['tag']})" for v in wrong[:8])
        reason = f"{len(wrong)} raw edges/faces use non-default Tag: {paths}" if wrong else None
        rows.append(_row(root, "raw_tags", wrong, "Default Tag", FAIL if wrong else PASS, reason))
    return rows


def _visibility_rows(native, clauses, host):
    rows = []
    for check in clauses:
        context, channel, target = check["context"], check["channel"], check["target"]
        expected = check["visible"]
        if channel not in CHANNELS[host] or not isinstance(expected, bool):
            raise ValueError("Invalid visibility channel or expected boolean")
        if not all(isinstance(item, str) and item for item in (context, channel, target)):
            raise ValueError("Visibility check requires context, channel, and target")
        actual = native.get("contexts", {}).get(context, {}).get(channel, {}).get(target)
        rows.append(_row(target, f"{context}/{channel}/{target}", actual, expected,
                         UNKNOWN if type(actual) is not bool else PASS if actual == expected else FAIL))
    return rows


def evaluate(native, plan, required=False):
    """Return one independent report entry; legacy geometry-only audits remain valid."""
    if plan is None and not required:
        return None
    rows, error = [], None
    try:
        if not isinstance(plan, dict) or not isinstance(native, dict) or native.get("schema") != SCHEMA:
            raise ValueError("Missing same-revision organization expectations or native organization export")
        host, objects = native["host"], native["nodes"]
        if host not in PROPERTIES or host != plan["host"] or not isinstance(objects, dict):
            raise ValueError("Organization expectations host disagrees with native host")
        expected = plan.get("nodes", {})
        if not isinstance(expected, dict):
            raise ValueError("Organization object expectations must be keyed by native ID")
        for node_id, fields in expected.items():
            if not isinstance(fields, dict) or not fields or fields.keys() - PROPERTIES[host]:
                raise ValueError("Invalid organization expectation: " + node_id)
            for name, value in fields.items():
                rows.append(_compare(objects, host, node_id, name, value))
        if host == "su":
            rows.extend(_tag_rows(objects, native, plan.get("raw_scope_roots", list(expected))))
        elif "raw_scope_roots" in plan:
            raise ValueError("Raw edge/face Tag check applies to SketchUp only")
        rows.extend(_visibility_rows(native, plan.get("visibility", []), host))
        if not rows:
            raise ValueError("Organization preflight lacks an applicable scope")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        error = str(exc)
    failed = [row for row in rows if row["status"] == FAIL]
    unchecked = [row for row in rows if row["status"] == UNKNOWN]
    if unchecked and error is None:
        error = "Some organization rules lack readable native evidence"
    status = FAIL if failed else UNKNOWN if error else PASS
    entry = {"name": NAME, "status": status, "scope_count": len({obj for row in rows for obj in row["objects"]}),
             "coverage_error": error, "verified_rows": len(rows) - len(failed) - len(unchecked),
             "failures": failed, "rows": rows}
    blockers = failed + unchecked
    if error and not unchecked:
        blockers.append(_row(None, "organization_coverage", None, "NC", UNKNOWN, error))
    return entry, blockers
