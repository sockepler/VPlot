"""Model Context Protocol server on stdio with the tools vplot_inspect and vplot_render.

It needs no MCP SDK: one JSON-RPC 2.0 message per line on stdin and stdout.

    claude mcp add vplot -- vplot mcp
"""

import json
import sys

from . import __version__
from .render import SPEC_SCHEMA, UsageError, VPlotError, inspect_path, render_spec

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_FORMAT = {"enum": ["auto", "csv", "vcsv", "psf"]}
TOOLS = [
    {"name": "vplot_inspect",
     "description": "List the signals of a waveform file (CSV, VCSV, Spectre PSF ASCII) with "
                    "units, ranges and X spacing; the values of a result without a sweep; or "
                    "the result files of a directory. Call it before vplot_render to get the "
                    "exact signal names.",
     "inputSchema": {"type": "object", "required": ["path"], "properties": {
         "path": {"type": "string", "description": "Absolute path of a file or directory."},
         "input_format": _FORMAT}}},
    {"name": "vplot_render",
     "description": "Write figures from a figure spec without a display. The default preset "
                    "\"lab\" gives one plot per SVG file (serif bold, thick curves, legend, "
                    "English text, at most 1 MB). Returns the written paths with axis labels "
                    "and limits; add \"preview\": true to get a PNG to look at.",
     "inputSchema": {"type": "object", "required": ["spec"], "properties": {
         "spec": {key: value for key, value in SPEC_SCHEMA.items() if key != "$schema"},
         "base_dir": {"type": "string",
                      "description": "Start of relative paths in the spec. Prefer absolute "
                                     "paths; the default is the server's directory."}}}},
]


def _call_tool(name, arguments):
    try:
        required = next(tool for tool in TOOLS if tool["name"] == name)["inputSchema"]["required"]
        missing = [key for key in required if key not in arguments]
        if missing:
            raise UsageError(f"{name}: missing argument {missing[0]!r}",
                             hint=f"Arguments: {', '.join(required)} (required)")
        if name == "vplot_inspect":
            payload = inspect_path(arguments["path"], arguments.get("input_format"))
        else:
            payload = render_spec(arguments["spec"], arguments.get("base_dir"))
        payload = {"ok": True, **payload}
    except VPlotError as exc:
        payload = {"ok": False, "error": {"code": exc.code, "message": str(exc),
                                          "hint": exc.hint}}
    except Exception as exc:
        payload = {"ok": False, "error": {"code": VPlotError.code,
                                          "message": f"{type(exc).__name__}: {exc}",
                                          "hint": None}}
    return {"content": [{"type": "text", "text": json.dumps(payload)}],
            "isError": not payload["ok"]}


def handle(message):
    """Return the response to one JSON-RPC message, or None for a notification."""
    if not isinstance(message, dict) or "id" not in message:
        return None
    method, params = message.get("method"), message.get("params") or {}
    error = None
    if method == "initialize":
        wanted = params.get("protocolVersion")
        result = {
            "protocolVersion": wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "vplot", "version": __version__},
            "instructions": "Inspect a waveform file, then render figures from a spec. "
                            "Use absolute paths.",
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        if params.get("name") in [tool["name"] for tool in TOOLS]:
            result = _call_tool(params["name"], params.get("arguments") or {})
        else:
            error = {"code": -32602, "message": f"Unknown tool: {params.get('name')}"}
    else:
        error = {"code": -32601, "message": f"Method not found: {method}"}
    response = {"jsonrpc": "2.0", "id": message["id"]}
    response.update({"error": error} if error else {"result": result})
    return response


def serve(stdin=None, stdout=None):
    """Answer messages until stdin closes. Stray prints go to stderr, not into the protocol."""
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    saved, sys.stdout = sys.stdout, sys.stderr
    try:
        for line in stdin:
            if not line.strip():
                continue
            try:
                response = handle(json.loads(line))
            except ValueError:
                response = {"jsonrpc": "2.0", "id": None,
                            "error": {"code": -32700, "message": "Parse error"}}
            if response is not None:
                stdout.write(json.dumps(response) + "\n")
                stdout.flush()
    finally:
        sys.stdout = saved
    return 0
