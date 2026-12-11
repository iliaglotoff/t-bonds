"""Conservative compatibility guard for the JSON Schema subset our DTOs emit.

Old inputs must remain accepted; new outputs must satisfy old readers. Unknown
schema keywords fail closed on change. This is not a general JSON Schema solver.
"""
from copy import deepcopy
from typing import Any

ANNOTATIONS = {"title", "description", "examples", "example", "$comment", "deprecated"}
METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
BOUNDS = {"minimum", "exclusiveMinimum", "minLength", "minItems", "minProperties",
          "maximum", "exclusiveMaximum", "maxLength", "maxItems", "maxProperties"}


def _resolve(schema: dict, document: dict) -> dict:
    while "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            raise ValueError(f"External reference not supported: {ref}")
        node = document
        for part in ref[2:].split("/"):
            node = node[part.replace("~1", "/").replace("~0", "~")]
        schema = {**node, **{k: v for k, v in schema.items() if k != "$ref"}}
    return schema


def schema_changes(old: dict, new: dict, before: dict, after: dict, where: str, *, request: bool) -> list[str]:
    old, new = _resolve(old, before), _resolve(new, after)
    errors = []
    def fail(what):
        errors.append(f"{where}: {what}")

    if "anyOf" in old or "anyOf" in new:
        old_branches, new_branches = old.get("anyOf", [old]), new.get("anyOf", [new])
        source, targets = (old_branches, new_branches) if request else (new_branches, old_branches)
        for branch in source:
            if not any(not schema_changes(branch if request else target, target if request else branch,
                                          before, after, where, request=request) for target in targets):
                fail("union has an incompatible variant")
        if old.get("default") != new.get("default"):
            fail("default changed")
        return errors

    old_type, new_type = old.get("type"), new.get("type")
    if old_type != new_type:
        compatible = (request and old_type == "integer" and new_type == "number" or
                      not request and old_type == "number" and new_type == "integer")
        if not compatible:
            fail(f"type changed: {old_type} -> {new_type}")
            return errors
    old_props, new_props = old.get("properties", {}), new.get("properties", {})
    for name in old_props:
        if name not in new_props:
            fail(f"field removed: {name}")
        else:
            errors += schema_changes(old_props[name], new_props[name], before, after,
                                     f"{where}.{name}", request=request)
    old_required, new_required = set(old.get("required", [])), set(new.get("required", []))
    if request and new_required - old_required:
        fail(f"new required input fields: {sorted(new_required - old_required)}")
    if not request and old_required - new_required:
        fail(f"output fields no longer guaranteed: {sorted(old_required - new_required)}")
    if "items" in old or "items" in new:
        errors += schema_changes(old.get("items", {}), new.get("items", {}), before, after,
                                 where + "[]", request=request)
    oa, na = old.get("additionalProperties", True), new.get("additionalProperties", True)
    if isinstance(oa, dict) and isinstance(na, dict):
        errors += schema_changes(oa, na, before, after, where + "{*}", request=request)
    elif oa != na:
        if request and na is not True or not request and oa is not True:
            fail("additionalProperties became incompatible")
    for key in ("enum", "const"):
        if key not in old and key not in new:
            continue
        left, right = old.get(key), new.get(key)
        if key == "const":
            left = [left] if key in old else None
            right = [right] if key in new else None
        source, target = (left, right) if request else (right, left)
        if target is not None and (source is None or any(v not in target for v in source)):
            fail(f"{key} became incompatible")
    for key in BOUNDS:
        if key not in old and key not in new:
            continue
        source, target = (old, new) if request else (new, old)
        is_min = key.startswith("min") or key == "exclusiveMinimum"
        if key in target and (key not in source or (source[key] < target[key] if is_min else source[key] > target[key])):
            fail(f"{key} became incompatible")
    handled = ANNOTATIONS | BOUNDS | {"type", "properties", "required", "items", "additionalProperties", "enum", "const"}
    for key in (old.keys() | new.keys()) - handled:
        if old.get(key) != new.get(key):
            fail(f"schema keyword changed: {key}")
    return errors


def compatibility_errors(before: dict, after: dict) -> list[str]:
    errors = []
    if before.get("components", {}).get("securitySchemes") != after.get("components", {}).get("securitySchemes"):
        errors.append("Authentication schemes changed")
    for path, item in before["paths"].items():
        for method in METHODS & item.keys():
            where = f"{method.upper()} {path}"
            old = item[method]
            new = after.get("paths", {}).get(path, {}).get(method)
            if new is None:
                errors.append(f"{where}: endpoint removed")
                continue
            if old.get("security") != new.get("security"):
                errors.append(f"{where}: authentication changed")
            op = {(p["in"], p["name"]): p for p in old.get("parameters", [])}
            np = {(p["in"], p["name"]): p for p in new.get("parameters", [])}
            for key, param in op.items():
                if key not in np:
                    errors.append(f"{where}: parameter removed: {key}")
                else:
                    if not param.get("required", False) and np[key].get("required", False):
                        errors.append(f"{where}: parameter became required: {key}")
                    errors += schema_changes(param["schema"], np[key]["schema"], before, after,
                                             f"{where} {key}", request=True)
            for key in np.keys() - op.keys():
                if np[key].get("required", False):
                    errors.append(f"{where}: new required parameter: {key}")
            old_body, new_body = old.get("requestBody", {}), new.get("requestBody", {})
            if not old_body.get("required", False) and new_body.get("required", False):
                errors.append(f"{where}: request body became required")
            for media, payload in old_body.get("content", {}).items():
                target = new_body.get("content", {}).get(media)
                if target is None:
                    errors.append(f"{where}: request media removed: {media}")
                else:
                    errors += schema_changes(payload["schema"], target["schema"], before, after,
                                             where + " request", request=True)
            for code, response in old.get("responses", {}).items():
                target = new.get("responses", {}).get(code)
                if target is None:
                    errors.append(f"{where}: response status removed: {code}")
                    continue
                for media, payload in response.get("content", {}).items():
                    content = target.get("content", {}).get(media)
                    if content is None:
                        errors.append(f"{where}: response media removed: {code} {media}")
                    else:
                        errors += schema_changes(payload["schema"], content["schema"], before, after,
                                                 f"{where} response {code} {media}", request=False)
            if old.get("x-stream-semantics") != new.get("x-stream-semantics"):
                errors.append(f"{where}: SSE semantics changed; retain v1 or introduce v2")
            if "x-stream-event" in old:
                errors += schema_changes(old["x-stream-event"], new.get("x-stream-event", {}), before, after,
                                         where + " SSE event", request=False)
    return sorted(set(errors))


def openapi_document(app) -> dict[str, Any]:
    """OpenAPI plus machine-readable framing rules omitted by normal OpenAPI SSE."""
    from fastapi.openapi.utils import get_openapi
    from bond_agent.api_v1 import stream_event

    document = get_openapi(title=app.title, version=app.version, routes=app.routes)
    components = document.setdefault("components", {})
    components.setdefault("securitySchemes", {})["BearerSession"] = {"type": "http", "scheme": "bearer"}
    public = {"/v1/health", "/v1/auth/register", "/v1/auth/login"}
    for path, item in document["paths"].items():
        for method in METHODS & item.keys():
            item[method]["security"] = [] if path in public else [{"BearerSession": []}]
    event_schema = deepcopy(stream_event.json_schema(ref_template="#/components/schemas/{model}"))
    components["schemas"].update(event_schema.pop("$defs", {}))
    stream = document["paths"]["/v1/chat/stream"]["post"]
    stream["x-stream-event"] = event_schema
    stream["x-stream-semantics"] = {
        "framing": "data: <one JSON object>\\n\\n; UTF-8; ignore colon-prefixed comments",
        "text": "cumulative snapshot, replaces previous text",
        "terminal": "one done(result) or error(text); no events after terminal",
        "done_events": "empty; internal tools are not user-facing",
        "headers": {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
        "disconnect": "generation finishes and persists one user/assistant pair",
        "retry": "no automatic POST replay; legacy /v1/chat fallback only on 404",
    }
    return document
