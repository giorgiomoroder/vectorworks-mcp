"""Pre-flight check for Python sent to Vectorworks.

Vectorworks reports some script problems not as Python exceptions but with a
modal "Script Errors" dialog that blocks the application until the user
clicks OK: wrong number of arguments to a vs.* function, deprecated calls
that "will generate error", syntax errors in scripts run from menu commands.
This module catches what can be caught before the code is sent:

- syntax errors (ast.parse);
- vs.* calls with too few or too many arguments, checked against the
  signatures from the live docstrings (data/vs_api_<year>.json);
- calls to deprecated functions that generate an error;
- unknown vs.* names (a warning only: Python raises AttributeError for
  those, no dialog).

Point arguments may be passed as one tuple or as separate numbers, so a
parameter that looks like a point (p, p1, startPt, center, ...) may take 1 to
3 arguments. Calls with *args / **kwargs are not checked.

Refresh the table for a new Vectorworks version with `vwmcp dump-api`
(Vectorworks running): it reads every vs.* docstring and `build_table`
converts "Definition: ... vs.Name(a, b)" into data/vs_api_<year>.json
(keys: signatures {name: [params]}, deprecated {name: replacement},
known_without_signature [names]). The table of the server's version is
used when bundled, else the newest one.

Two more tables (see NOTICE for their origin): data/vs_safety.json lists
functions a published sweep found to crash or hang Vectorworks (error), to
open a dialog (error unless allow_dialogs), or to change document state in a
flagged way (warning), plus functions that crash on a handle of the wrong
object type (warning); data/vs_types.json has the parameter type codes the
bridge checks at call time (`types_of`, shown by vw_vs_lookup).
"""

from __future__ import annotations

import ast
import json
import re
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
# Menu names DoMenuTextByName has run live without the Script Errors alert.
# An unknown name raises the alert ("Menu cannot be found") and nothing can
# list the menus from VectorScript, so a literal outside this set is a warning.
MENU_NAMES = frozenset({
    "MCP Run Job", "MCP Listen", "Fit To Objects", "Standard Views", "Save", "Convert to Instrument",
})
POINTISH = re.compile(r"(^p\d?$|^pt|pt\d?$|point|^v\d?$|start|end|center|centre|move|origin|corner|sect|loc$)",
                      re.IGNORECASE)


@lru_cache(maxsize=4)
def load_api(year: str | None = None) -> dict:
    """Signature table for a Vectorworks year (default: newest bundled)."""
    files = sorted(DATA_DIR.glob("vs_api_*.json"))
    if not files:
        return {"signatures": {}, "deprecated": {}, "known_without_signature": []}
    path = DATA_DIR / f"vs_api_{year}.json" if year else files[-1]
    if not path.exists():
        path = files[-1]
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_safety() -> dict:
    path = DATA_DIR / "vs_safety.json"
    if not path.exists():
        return {"crash": [], "hang": [], "document_level": [], "interactive": [], "arg_check": {}}
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_types() -> dict:
    path = DATA_DIR / "vs_types.json"
    return json.loads(path.read_text(encoding="utf-8")).get("f", {}) if path.exists() else {}


def safety_of(name: str) -> str | None:
    """'crash', 'hang', 'interactive', 'document_level', or None (safe or unknown)."""
    s = load_safety()
    for key in ("crash", "hang", "interactive", "document_level"):
        if name in s.get(key, ()):
            return key
    return None


def types_of(name: str) -> dict | None:
    """{"t": type codes, "a": "name:TYPE, ..."} the bridge checks, or None."""
    return load_types().get(name)


def _vs_aliases(tree: ast.AST) -> set[str]:
    names = {"vs"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "vs":
                    names.add(a.asname or "vs")
    return names


def _range(params: list[str]) -> tuple[int, int]:
    n = len(params)
    k = sum(1 for p in params if POINTISH.search(p))
    return n, n + 2 * k


def lint(code: str, filename: str = "<code>", year: str | None = None,
         allow_dialogs: bool = False) -> dict:
    """Check code. Returns {"errors": [...], "warnings": [...]}; each item is
    {"line": int, "message": str}. Errors would likely block or crash
    Vectorworks. allow_dialogs: do not treat dialog-opening functions as errors."""
    errors, warnings = [], []
    try:
        tree = ast.parse(code, filename, "exec")
    except SyntaxError as e:
        line = (e.text or "").rstrip("\n")
        errors.append({"line": e.lineno or 0,
                       "message": f"SyntaxError: {e.msg}" + (f"  ->  {line.strip()}" if line else "")})
        return {"errors": errors, "warnings": warnings}

    api = load_api(year)
    sigs, dep = api.get("signatures", {}), api.get("deprecated", {})
    known = set(sigs) | set(api.get("known_without_signature", [])) | set(dep)
    aliases = _vs_aliases(tree)

    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id in aliases):
            continue
        name = node.func.attr
        line = node.lineno
        if name in dep:
            hint = f" Use vs.{dep[name]} instead." if dep[name] else ""
            errors.append({"line": line, "message": f"vs.{name} is deprecated and generates an error.{hint}"})
            continue
        reason = safety_of(name)
        if reason == "crash":
            errors.append({"line": line, "message": f"vs.{name} crashes Vectorworks (safety sweep); not sent."})
            continue
        if reason == "hang":
            errors.append({"line": line, "message": f"vs.{name} hangs Vectorworks (safety sweep); not sent."})
            continue
        if reason == "interactive" and not allow_dialogs:
            errors.append({"line": line, "message": f"vs.{name} opens a dialog that blocks all further jobs; "
                           "pass allow_dialogs=True if that is what you want."})
            continue
        if reason == "document_level":
            warnings.append({"line": line, "message": f"vs.{name} changes the document state in a way the "
                             "safety sweep flagged (document-level); be sure."})
        bad = load_safety().get("arg_check", {}).get(name, [])
        if any(c.startswith("wrong-object-type") for c in bad):
            warnings.append({"line": line, "message": f"vs.{name} crashes Vectorworks when given a handle "
                             "of the wrong object type; check vs.GetTypeN first."})
        if name == "GetType":
            # Live 2026-12-27 (VW 2027 32.1.1): None for every object, so a guard
            # like `vs.GetType(h) == 15` never matches and GetSymName runs on anything.
            warnings.append({"line": line, "message": "vs.GetType returns None for every object on "
                             "Vectorworks 2027, so a type guard built on it never matches; use "
                             "vs.GetTypeN(h)."})
        if name == "DoMenuTextByName" and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str) and node.args[0].value not in MENU_NAMES:
            warnings.append({"line": line, "message": (
                f"vs.DoMenuTextByName({node.args[0].value!r}): a menu name Vectorworks does not know "
                "raises the Script Errors alert (live on 2027: 'Shaded', 'Update Selected Viewports') and "
                f"cannot be checked before the call. Names that ran live: {', '.join(sorted(MENU_NAMES))}. "
                "To redraw a viewport use vs.UpdateVP(h).")})
        if known and name not in known:
            warnings.append({"line": line, "message": f"vs.{name} is not in the Vectorworks API (AttributeError)."})
            continue
        if name not in sigs:
            continue
        if any(isinstance(a, ast.Starred) for a in node.args) or node.keywords:
            continue
        lo, hi = _range(sigs[name])
        n = len(node.args)
        if n < lo or n > hi:
            want = str(lo) if lo == hi else f"{lo}-{hi}"
            errors.append({"line": line, "message":
                           f"vs.{name} takes {want} argument(s), got {n}: vs.{name}({', '.join(sigs[name])})"})
            continue
        problem = _literal_problem(name, node.args)
        if problem:
            errors.append({"line": line, "message": f"vs.{name}: {problem}"})
    return {"errors": errors, "warnings": warnings}


def _is_number(node: ast.AST) -> bool:
    """A number written in the code: 0, -1.5, 1 if bold else 0."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, (int, float))  # bool is an int too
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return _is_number(node.operand)
    if isinstance(node, ast.IfExp):
        return _is_number(node.body) and _is_number(node.orelse)
    return False


def _literal_problem(name: str, args: list[ast.AST]) -> str | None:
    """A literal argument of the wrong kind, which Vectorworks answers with the
    Script Errors alert instead of a Python error (live on VW 2027:
    CreateDuplicateObject(h, 0) 2026-12-11, TextFace(1) 2026-12-09)."""
    if name == "TextFace" and any(_is_number(a) for a in args):
        return ("a number raises the Script Errors alert (VW 2027); style the text object "
                "instead: vs.SetTextStyle(h, 0, len(text), 1) (1 bold, 2 italic, 4 underline)")
    entry = types_of(name)
    codes = (entry or {}).get("t") or ""
    if not codes or len(codes) != len(args) or any(c in "PQVC" for c in codes):
        return None  # tuples may stand for several numbers: positions are ambiguous
    params = [p.split(":")[0].strip() for p in (entry.get("a") or "").split(",")]
    for k, (c, a) in enumerate(zip(codes, args)):
        pname = params[k] if k < len(params) else str(k + 1)
        if c == "H" and _is_number(a):
            hint = (" To copy in place use vs.HDuplicate(h, 0, 0)."
                    if name.startswith("CreateDuplicateObj") else "")
            return (f"argument {k + 1} ({pname}) is a handle; a number is never a handle in "
                    f"Python (0 is not 'none' here) and raises the Script Errors alert.{hint}")
        if c == "S" and _is_number(a):
            return f"argument {k + 1} ({pname}) needs text, not a number; use str(...)."
        if c in "RIB" and isinstance(a, ast.Constant) and isinstance(a.value, str):
            return f"argument {k + 1} ({pname}) needs a number, not text."
    return None


DOCS_CODE = "{n: getattr(vs, n).__doc__ for n in dir(vs) if not n.startswith('_')}"
_DEF = re.compile(r"Definition:.*?vs\.(\w+)\((.*?)\)\s*$", re.S)
_DEP = re.compile(r"Deprecated - will generate error\.?(?:.*?\bUse (?:vs\.)?(\w+))?", re.S)


def build_table(docs: dict, vectorworks: str) -> dict:
    """Signature table from {name: docstring} as read inside Vectorworks."""
    sigs, dep, plain = {}, {}, []
    for name, doc in sorted(docs.items()):
        doc = doc or ""
        m = _DEP.search(doc)
        if m:
            dep[name] = m.group(1) or ""
            continue
        m = _DEF.search(doc)
        if m and m.group(1) == name:
            params = [a.strip() for a in m.group(2).split(",") if a.strip()]
            sigs[name] = params
        else:
            plain.append(name)
    return {"vectorworks": vectorworks, "source": "live vs.* docstrings",
            "signatures": sigs, "deprecated": dep, "known_without_signature": plain}


def format_report(report: dict, filename: str = "code") -> str:
    lines = []
    for kind in ("errors", "warnings"):
        for item in report.get(kind, []):
            lines.append(f"{filename}:{item['line']}: {kind[:-1]}: {item['message']}")
    return "\n".join(lines)
