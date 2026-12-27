"""Tests for the pre-flight linter (vs.* signatures from the bundled API table)."""

from pathlib import Path

import pytest

from vwmcp import vslint
from vwmcp.tools import generic as server
from test_server import bridge, journal, vs  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[1]


def _msgs(code):
    r = vslint.lint(code)
    return [e["message"] for e in r["errors"]], [w["message"] for w in r["warnings"]]


def test_syntax_error_is_caught():
    errors, _ = _msgs("x = (1,\nprint(x")
    assert errors and errors[0].startswith("SyntaxError")


def test_wrong_argument_count():
    errors, _ = _msgs("vs.SetWallStyle(w, 'W1')")
    assert "vs.SetWallStyle takes 4 argument(s), got 2" in errors[0]


def test_points_as_tuple_or_numbers():
    assert _msgs("vs.Wall((0, 0), (1, 0))") == ([], [])
    assert _msgs("vs.MoveTo(0, 0); vs.LineTo(1, 0)") == ([], [])
    assert _msgs("vs.Locus(0, 0)") == ([], [])


def test_deprecated_call_is_an_error():
    errors, _ = _msgs("s = vs.GetLS(h)")
    assert "deprecated" in errors[0] and "GetLSN" in errors[0]


def test_unknown_name_is_a_warning_and_aliases():
    errors, warnings = _msgs("import vs as v\nv.NoSuchCall(1)")
    assert errors == [] and "NoSuchCall" in warnings[0]


@pytest.mark.parametrize("rel", ["src/vwmcp/vwlib.py", "vw-plugin/vwmcp/vwmcp_bridge.py"])
def test_code_we_send_to_vectorworks_is_clean(rel):
    report = vslint.lint((ROOT / rel).read_text(encoding="utf-8"), rel)
    assert report["errors"] == [], vslint.format_report(report, rel)


def test_exec_python_refuses_before_sending(bridge):
    with pytest.raises(Exception) as e:
        server.vw_exec_python("vs.SetWallStyle(w, 'W1')")
    assert "Not sent to Vectorworks" in str(e.value)


def test_vw_lint_tool(tmp_path):
    f = tmp_path / "s.py"
    f.write_text("vs.Rect((0,0))\n", encoding="utf-8")
    out = server.vw_lint(path=str(f))
    assert out["ok"] is False and "vs.Rect" in out["errors"][0]["message"]


def test_build_table_from_docstrings():
    from vwmcp import vslint

    docs = {
        "GetLS": "Deprecated - will generate error. Use GetLSN instead. Definition: INTEGER = vs.GetLS(h)",
        "GetBBox": "Returns the bounding box ... on the screen plane. Definition: (p1, p2) = vs.GetBBox(h)",
        "Poly": "Draws a polygon with specified vertices.",
        "ActLayer": "Returns a handle to the active layer. Definition: HANDLE = vs.ActLayer()",
        "OldThing": "Deprecated - will generate error.",
    }
    t = vslint.build_table(docs, "2027 (32.1.1)")
    assert t["signatures"] == {"GetBBox": ["h"], "ActLayer": []}
    assert t["deprecated"] == {"GetLS": "GetLSN", "OldThing": ""}
    assert t["known_without_signature"] == ["Poly"]
    assert t["vectorworks"] == "2027 (32.1.1)"


def test_exec_python_is_linted_before_sending(monkeypatch):
    import pytest
    from mcp.server.mcpserver.exceptions import ToolError

    from vwmcp import app
    from vwmcp.tools import generic

    sent = []
    monkeypatch.setattr(app, "vw", lambda fn, **kw: None)
    monkeypatch.setattr(generic, "_run_raw", lambda code, timeout=None, **kw: sent.append(code) or {"ok": True, "value": 1})
    with pytest.raises(ToolError, match="Script Errors"):
        generic.vw_exec_python("vs.GetLS(h)", modifies_document=False)
    with pytest.raises(ToolError, match="SyntaxError"):
        generic.vw_exec_python("def (:", modifies_document=False)
    assert sent == []
    out = generic.vw_exec_python("vs.NoSuchThing(1)", modifies_document=False)
    assert out["ok"] and out["lint_warnings"] and "NoSuchThing" in out["lint_warnings"][0]
    generic.vw_exec_python("vs.GetLS(h)", modifies_document=False, lint=False)
    assert sent[-1] == "vs.GetLS(h)"


def test_vw_lint_tool_reports(tmp_path):
    from vwmcp.tools import generic

    assert generic.vw_lint(code="vs.ActLayer()")["ok"]
    bad = tmp_path / "s.py"
    bad.write_text("vs.ActLayer(1)\n")
    rep = generic.vw_lint(path=str(bad))
    assert not rep["ok"] and rep["errors"][0]["line"] == 1


# ------------------------------------------------------------ safety classes


def test_lint_refuses_known_crashers_and_hangs():
    r = vslint.lint("vs.UprString('x')\nvs.RetrieveOpenGLPrefs()")
    msgs = " ".join(e["message"] for e in r["errors"])
    assert "crashes Vectorworks" in msgs and "hangs Vectorworks" in msgs


def test_lint_refuses_dialog_openers_unless_allowed():
    assert any("dialog" in e["message"] for e in vslint.lint("vs.EditProperties(h)")["errors"])
    assert vslint.lint("vs.EditProperties(h)", allow_dialogs=True)["errors"] == []


def test_lint_warns_about_document_level_and_wrong_type_crashers():
    r = vslint.lint("vs.ProgressDlgYield(1)\nvs.ApplyLightInfoRecord(h, 'x')")
    msgs = " ".join(w["message"] for w in r["warnings"])
    assert "ProgressDlgYield" in msgs and "wrong object type" in msgs


def test_safety_and_types_lookup():
    assert vslint.safety_of("UprString") == "crash"
    assert vslint.safety_of("Rect") is None
    assert vslint.types_of("Rect") == {"t": "PP", "a": "p1:POINT, p2:POINT"}


def test_vs_lookup_adds_types_and_safety(monkeypatch):
    monkeypatch.setattr(server, "_run_raw", lambda code, **kw: {"ok": True, "value": [
        {"name": "Rect", "doc": "..."}, {"name": "UprString", "doc": "..."}]})
    hits = server.vw_vs_lookup("rect")
    assert hits[0]["types"]["t"] == "PP" and hits[0]["safety"] is None
    assert hits[1]["safety"] == "crash"


@pytest.mark.parametrize("code,needle", [
    ("d = vs.CreateDuplicateObject(h, 0)", "vs.HDuplicate(h, 0, 0)"),           # live 2026-12-11
    ("vs.TextFace(1 if bold else 0)", "SetTextStyle"),                          # live 2026-12-09
    ("vs.SetRField(h, 'Rec', 'Field', 5)", "needs text"),
    ("vs.HMove(h, 'a', 0)", "needs a number"),
])
def test_literal_arguments_of_the_wrong_kind_are_errors(code, needle):
    report = vslint.lint(code, year="2027")
    assert any(needle in e["message"] for e in report["errors"]), report


@pytest.mark.parametrize("code", [
    "vs.HDuplicate(h, 0, 0)", "vs.SetRField(h, 'Rec', 'Field', str(5))",
    "vs.CreateDuplicateObject(h, vs.ActLayer())", "vs.Rect(0, 0, 10, 10)", "vs.TextFace(style)",
])
def test_literal_check_leaves_good_calls_alone(code):
    assert vslint.lint(code, year="2027")["errors"] == []


# ------------------------------------------------ issue #11


def test_gettype_warns_to_use_gettypen():
    # Live 2026-12-27 (VW 2027 32.1.1): vs.GetType returned None for every object.
    errors, warnings = _msgs("if vs.GetType(h) == 15:\n    print(vs.GetSymName(h))")
    assert errors == []
    assert any("vs.GetTypeN(h)" in w for w in warnings), warnings
    assert _msgs("if vs.GetTypeN(h) == 15: pass") == ([], [])


@pytest.mark.parametrize("name", ["Update Selected Viewports", "Shaded"])  # live 2026-12-16/17
def test_unknown_menu_name_warns(name):
    errors, warnings = _msgs(f"vs.DoMenuTextByName({name!r}, 0)")
    assert errors == []
    assert any(name in w and "Script Errors" in w for w in warnings), warnings


@pytest.mark.parametrize("name", sorted(vslint.MENU_NAMES))
def test_menu_names_that_ran_live_are_quiet(name):
    assert _msgs(f"vs.DoMenuTextByName({name!r}, 0)") == ([], [])


def test_menu_name_from_a_variable_is_not_judged():
    assert _msgs("vs.DoMenuTextByName(name, 0)") == ([], [])
