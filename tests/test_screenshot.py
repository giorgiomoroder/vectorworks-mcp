from pathlib import Path

import pytest

from vwmcp import screenshot as ss


@pytest.fixture(autouse=True)
def error_output_file():
    """These tests exercise the real Error Output path lookup (Path.home is
    patched per test), so the conftest override is switched off here."""
    return None


def win(id, title, layer=0, w=100, h=100):
    return ss.Window(id=id, title=title, layer=layer, x=0, y=0, width=w, height=h)


def test_pick_largest_normal_window_skips_palettes():
    palette = win(1, "", layer=103, w=300, h=100)
    doc = win(2, "plot.vwx", w=1728, h=978)
    small = win(3, "other.vwx", w=800, h=600)
    assert ss.pick_window([palette, small, doc]) == doc


def test_pick_by_title_substring_case_insensitive():
    a, b = win(1, "Plot A.vwx"), win(2, "Plot B.vwx")
    assert ss.pick_window([a, b], title="plot b") == b


def test_pick_reports_open_titles_when_title_not_found():
    with pytest.raises(ss.ScreenshotError, match="'Plot A.vwx'"):
        ss.pick_window([win(1, "Plot A.vwx")], title="nope")


def test_pick_fails_when_no_document_window():
    with pytest.raises(ss.ScreenshotError, match="no document window"):
        ss.pick_window([win(1, "", layer=103)])


class FakeRun:
    def __init__(self, rc=0):
        self.calls, self.rc = [], rc

    def __call__(self, args):
        self.calls.append(args)
        if args[0] == "screencapture" and self.rc == 0:
            Path(args[-1]).write_bytes(b"png")
        import subprocess

        return subprocess.CompletedProcess(args, self.rc, "", "denied" if self.rc else "")


def test_screenshot_captures_window_id_and_shrinks(tmp_path):
    run = FakeRun()
    path, window, in_front = ss.screenshot(
        root=tmp_path, windows=lambda owner: [win(42, "plot.vwx")], run=run, max_width=1200
    )
    assert in_front == []
    assert path.parent == tmp_path / "screenshots" and path.read_bytes() == b"png"
    assert run.calls[0] == ["screencapture", "-x", "-o", "-l", "42", str(path)]
    assert run.calls[1] == ["sips", "-Z", "1200", str(path)]
    assert window.id == 42


def test_screenshot_uses_app_name_as_window_owner(tmp_path):
    seen = []

    def windows(owner):
        seen.append(owner)
        return [win(1, "x.vwx")]

    ss.screenshot(app="Vectorworks 2025", root=tmp_path, windows=windows, run=FakeRun())
    # Windows are owned by the full app name ("Vectorworks 2026", "Vectorworks
    # 2027"); matching only "Vectorworks" captured the other version's window
    # when both ran (live 2026-11-25).
    assert seen == ["Vectorworks 2025"]


def test_screenshot_failure_mentions_screen_recording(tmp_path):
    with pytest.raises(ss.ScreenshotError, match="Screen Recording"):
        ss.screenshot(root=tmp_path, windows=lambda o: [win(1, "x.vwx")], run=FakeRun(rc=1))


def test_prune_keeps_newest(tmp_path):
    for i in range(5):
        (tmp_path / f"2026010{i}-000000.png").write_bytes(b"")
    ss.prune(tmp_path, keep=2)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "20260103-000000.png",
        "20260104-000000.png",
    ]


def test_screenshot_reports_menus_and_dialogs_in_front(tmp_path):
    windows = [win(42, "plot.vwx", w=1700, h=900), win(43, "", layer=101, w=367, h=928),
               win(44, "Script Errors", layer=8, w=400, h=200)]
    _, _, in_front = ss.screenshot(root=tmp_path, windows=lambda o: windows, run=FakeRun())
    assert [(w["id"], w["kind"]) for w in in_front] == [
        (43, "popup/contextual menu"), (44, "modal dialog")]


def test_script_error_alert_is_reported_even_at_normal_window_level():
    # Live 2026-11-20: the "A Script error has occurred" alert is a 324x130
    # window titled "Vectorworks" at level 0, next to the document windows.
    alert = ss.Window(id=9, title="Vectorworks", layer=0, x=702, y=251, width=324, height=130)
    doc = win(2, "Untitled 1", w=1728, h=978)
    (found,) = ss.blocking_windows([doc, alert])
    assert found["id"] == 9 and found["kind"] == "alert (Script error: click OK in Vectorworks)"
    assert ss.pick_window([doc, alert]) == doc


def test_tiny_floating_chrome_is_not_reported_as_in_front():
    # Live 2026-11-25 (VW 2026): four 32 x 27 px level-3 windows and a 723 x 17
    # strip appeared during a job; they are UI bits, not palettes or dialogs.
    tiny = [ss.Window(id=1, title="", layer=3, x=0, y=0, width=32, height=27),
            ss.Window(id=2, title="", layer=3, x=0, y=0, width=723, height=17)]
    palette = ss.Window(id=3, title="Object Info", layer=3, x=0, y=0, width=300, height=600)
    assert ss.blocking_windows(tiny) == []
    assert [w["id"] for w in ss.blocking_windows(tiny + [palette])] == [3]


def test_script_error_alert_carries_the_error_output_text(tmp_path, monkeypatch):
    # Live 2026-11-25 (VW 2026): the alert says "Refer to the file Error Output";
    # that file holds the real message, e.g. a wrong parameter count.
    monkeypatch.setattr(ss.Path, "home", classmethod(lambda cls: tmp_path))
    f = tmp_path / "Library/Application Support/Vectorworks/2026/Error Output"
    f.parent.mkdir(parents=True)
    f.write_text("Error: Invalid number of parameters to the callback function. : index = 0 name=strParam\n")
    alert = ss.Window(id=9, title="Vectorworks", layer=8, x=0, y=0, width=324, height=130)
    front = ss.blocking_windows([alert], "Vectorworks 2026")
    assert "Invalid number of parameters" in front[0]["error_output"]
    assert "error_output" not in ss.blocking_windows([alert])[0]
    assert "error_output" not in ss.blocking_windows([alert], "Vectorworks 2025")[0]


def test_object_preferences_window_is_reported_as_blocking():
    # Live 2026-11-20: a plug-in's "Object Preferences" dialog (level 0) held a job.
    prefs = ss.Window(id=5, title="Object Preferences", layer=0, x=997, y=35, width=250, height=1002)
    doc = win(2, "test_mcp.vwx", w=1728, h=978)
    (found,) = ss.blocking_windows([doc, prefs])
    assert found["id"] == 5 and "Object Preferences" in found["kind"]
    assert ss.pick_window([doc, prefs]) == doc


# ------------------------------------------------------------ start screen


def test_a_titled_document_window_counts():
    ws = [win(1, "test_mcp.vwx", w=1800, h=1100), win(2, "", w=300, h=40)]
    assert ss.has_document_window(ws, app="Vectorworks 2026") is True


def test_only_the_start_screen_does_not_count():
    ws = [win(1, "Vectorworks 2026", w=1400, h=900), win(2, "", w=300, h=40)]
    assert ss.has_document_window(ws, app="Vectorworks 2026") is False


def test_a_dialog_alone_is_not_a_document_window():
    ws = [win(1, "Vectorworks 2026", w=1400, h=900), win(2, "Script Errors", w=500, h=300)]
    assert ss.has_document_window(ws, app="Vectorworks 2026") is False


def test_no_titles_at_all_means_we_cannot_tell_so_we_do_not_block():
    ws = [win(1, "", w=1800, h=1100)]  # no Screen Recording permission: titles hidden
    assert ss.has_document_window(ws, app="Vectorworks 2026") is None
    assert ss.has_document_window([], app="Vectorworks 2026") is None


def test_untitled_window_alone_is_the_start_screen_when_titles_are_visible():
    # Live 2026-11-21 (VW 2026 31.7): the start screen is one layer-0 window,
    # 1728 x 1002, with an empty title. Document windows always carry a name.
    ws = [win(1, "", w=1728, h=1002)]
    assert ss.has_document_window(ws, app="Vectorworks 2026", titles_visible=True) is False
    assert ss.has_document_window(ws, app="Vectorworks 2026", titles_visible=False) is None
    assert ss.has_document_window([], app="Vectorworks 2026", titles_visible=True) is None


TRACE_2026_12_11 = """
Error: Invalid callback function parameter type. Parameter index=  1 name=containerHandle
  File "<string>", line 2, in <module>
  File "/x/Vectorworks/2027/Plug-ins/vwmcp/vwmcp_bridge.py", line 441, in run_pending
    _run_job(job, res, out, vs_module)
  File "/x/Vectorworks/2027/Plug-ins/vwmcp/vwmcp_bridge.py", line 313, in _execute
    exec(compile(tree, "<vwmcp job>", "exec"), scope)
  File "<vwmcp job>", line 2, in <module>
  File "<vwlib>", line 1204, in exec_tracked
  File "<vw_exec_python>", line 5, in <module>
  File "/x/Vectorworks/2027/Plug-ins/vwmcp/vwmcp_bridge.py", line 201, in checked
    return fn(*args, **kwargs)
  File "<string>", line 1, in <module>
"""


def test_summary_names_the_argument_and_the_failing_line():
    code = "m=1\nbefore=2\nx=3\nlast=4\nd=vs.CreateDuplicateObject(last,0)\n"
    s = ss.summarize_error_output(TRACE_2026_12_11, code)
    assert s.startswith("Error: Invalid callback function parameter type.")
    assert "(argument 2, containerHandle, has the wrong type)" in s
    assert "[at <vw_exec_python> line 5]: d=vs.CreateDuplicateObject(last,0)" in s
    assert "vwmcp_bridge" not in s and "<vwlib>" not in s


def test_summary_keeps_a_helper_function_frame():
    # Live 2026-12-09: a helper file exec'd into the job showed up as <string> ... in text.
    text = ('Error: Invalid callback function parameter type. Parameter index=  0 name=s\n'
            '  File "<vw_exec_python>", line 7, in <module>\n'
            '  File "<string>", line 49, in text\n  File "<string>", line 1, in <module>\n')
    s = ss.summarize_error_output(text)
    assert "(argument 1, s, has the wrong type)" in s
    assert "<string> line 49 in text" in s


def test_new_error_output_only_when_the_file_changed(tmp_path, monkeypatch):
    monkeypatch.setattr(ss.Path, "home", classmethod(lambda cls: tmp_path))
    f = tmp_path / "Library/Application Support/Vectorworks/2027/Error Output"
    assert ss.error_output_stamp("Vectorworks 2027") is None
    f.parent.mkdir(parents=True)
    f.write_text("Error: one\n")
    stamp = ss.error_output_stamp("Vectorworks 2027")
    assert ss.new_error_output("Vectorworks 2027", stamp) is None
    f.write_text("Error: two, longer\n")
    assert "two" in ss.new_error_output("Vectorworks 2027", stamp)
    assert "two" in ss.new_error_output("Vectorworks 2027", None)  # no stamp before: any text is new
