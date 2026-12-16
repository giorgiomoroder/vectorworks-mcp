"""Call vwlib helpers inside Vectorworks through the bridge."""

from __future__ import annotations

import json
from importlib import resources

from vwmcp.client import Bridge

VWLIB_SOURCE = resources.files("vwmcp").joinpath("vwlib.py").read_text(encoding="utf-8")


class VWError(RuntimeError):
    """Python raised inside Vectorworks."""

    def __init__(self, message: str, traceback: str = "", stdout: str = ""):
        super().__init__(message)
        self.traceback = traceback or ""
        self.stdout = stdout or ""


SCRIPT_ERROR_NOTE = ("Click OK on the Script Errors alert if Vectorworks shows one (2027 only logs "
                     "some errors, such as \"zero size\", without a window); nothing else can run "
                     "while it is up. The call may have partly run.")


def script_error_text(res: dict, code: str | None = None) -> str | None:
    """One-line summary of a Script Errors alert this job raised, or None."""
    raw = res.get("script_error")
    if not raw:
        return None
    from vwmcp.screenshot import summarize_error_output
    return summarize_error_output(raw, code) or raw[:300]


class ScriptAlertError(VWError):
    """The job ran to the end but a vs.* call in it raised the Script Errors
    alert. `value` is what the helper returned (it may have changed the
    document)."""

    def __init__(self, message: str, stdout: str = "", value=None):
        super().__init__(message, "", stdout)
        self.value = value


def raise_for_result(res: dict, allow_script_error: bool = False) -> dict:
    if not res.get("ok"):
        raise VWError(res.get("error") or "unknown error", res.get("traceback"), res.get("stdout"))
    err = None if allow_script_error else script_error_text(res)
    if err:
        raise ScriptAlertError(f"Vectorworks raised the Script Errors alert during this call: {err}. "
                               + SCRIPT_ERROR_NOTE, res.get("stdout"), res.get("value"))
    return res


def call_result(bridge: Bridge, fn: str, timeout: float | None = None,
                document: dict | None = None, allow_dialogs: bool = False,
                allow_script_error: bool = False, **kwargs) -> dict:
    """Run vwlib.<fn>(**kwargs) in Vectorworks; return the full bridge result
    (value, stdout, ...). Raises VWError if the helper itself raised.

    vwlib travels inline until the bridge's version is known, then by
    reference (the bridge compiles it once per Vectorworks session).
    `document` and `allow_dialogs` are job options, never vwlib arguments.
    allow_script_error: return a result whose job raised the Script Errors
    alert (res["script_error"]) instead of raising VWError."""
    # json.dumps -> repr gives a Python string literal, safe for any content.
    tail = f"import json as _json\nresult = {fn}(**_json.loads({json.dumps(kwargs)!r}))\n"
    opts = {"timeout": timeout, "document": document, "allow_dialogs": allow_dialogs}
    if bridge.supports_libs():
        res = bridge.run(tail, libs=[bridge.lib_ref("vwlib", VWLIB_SOURCE)], **opts)
    else:
        res = bridge.run(f"{VWLIB_SOURCE}\n{tail}", **opts)
    return raise_for_result(res, allow_script_error)


def call(bridge: Bridge, fn: str, document: dict | None = None, **kwargs):
    """Run vwlib.<fn>(**kwargs) in Vectorworks and return its value."""
    return call_result(bridge, fn, document=document, **kwargs)["value"]
