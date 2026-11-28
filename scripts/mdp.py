#!/usr/bin/env python3
"""Small stdlib client for the MDP station MCP server (streamable HTTP).

Usage:
  mdp.py tools                      list tools with their input schemas (JSON)
  mdp.py call <tool> '<json args>'  call a tool and print the result JSON

Importable:
  from mdp import call, list_tools
  result = call("health", {})

The bearer token is read at runtime from ~/.claude.json
["mcpServers"]["mdp"]["headers"]["Authorization"]. It is never printed,
logged or written. Exit codes: 0 ok, 1 tool returned isError, 2 usage,
3 HTTP or transport error, 4 JSON-RPC error.
"""

import json
import os
import ssl
import sys
import urllib.error
import urllib.request

URL = os.environ.get("MDP_URL", "https://mdp-station-2.tail1f333f.ts.net:8443/mcp")
PROTOCOL = "2025-06-18"
TIMEOUT = float(os.environ.get("MDP_TIMEOUT", "30"))
CLAUDE_JSON = os.path.expanduser("~/.claude.json")


class MDPError(Exception):
    """Raised for HTTP, transport or JSON-RPC failures. Never holds the token."""

    def __init__(self, message, code=3):
        super().__init__(message)
        self.code = code


class ToolError(Exception):
    """Raised when a tool result has isError true. .result holds the result."""

    def __init__(self, result):
        super().__init__("tool returned isError")
        self.result = result


def _auth_header():
    try:
        with open(CLAUDE_JSON) as f:
            value = json.load(f)["mcpServers"]["mdp"]["headers"]["Authorization"]
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise MDPError(f"cannot read the mdp Authorization header from {CLAUDE_JSON} ({type(exc).__name__})")
    if not isinstance(value, str) or not value.startswith("Bearer "):
        raise MDPError("the mdp Authorization header is not a Bearer value")
    return value


def _parse_body(raw, content_type):
    """Return a list of JSON-RPC messages from a JSON or SSE body."""
    text = raw.decode("utf-8", errors="replace")
    if not text.strip():
        return []
    if "text/event-stream" in (content_type or ""):
        messages, data = [], []
        for line in text.splitlines():
            if line.startswith("data:"):
                data.append(line[5:].lstrip())
            elif line.strip() == "" and data:
                messages.append(json.loads("\n".join(data)))
                data = []
        if data:
            messages.append(json.loads("\n".join(data)))
        return messages
    obj = json.loads(text)
    return obj if isinstance(obj, list) else [obj]


class Session:
    def __init__(self, url=URL, timeout=TIMEOUT):
        self.url = url
        self.timeout = timeout
        self._auth = _auth_header()
        self.session_id = None
        self._next_id = 0
        self._ctx = ssl.create_default_context()

    def _post(self, payload):
        headers = {
            "Authorization": self._auth,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL,
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        req = urllib.request.Request(self.url, data=json.dumps(payload).encode(), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx) as resp:
                sid = resp.headers.get("Mcp-Session-Id")
                if sid:
                    self.session_id = sid
                return _parse_body(resp.read(), resp.headers.get("Content-Type"))
        except urllib.error.HTTPError as exc:
            body = exc.read()[:500].decode("utf-8", errors="replace")
            raise MDPError(f"HTTP {exc.code} {exc.reason}: {body}")
        except urllib.error.URLError as exc:
            raise MDPError(f"transport error: {exc.reason}")
        except TimeoutError:
            raise MDPError(f"timed out after {self.timeout}s")
        except ValueError as exc:
            raise MDPError(f"unparseable response body: {exc}")

    def request(self, method, params=None):
        self._next_id += 1
        rid = self._next_id
        msgs = self._post({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        for m in msgs:
            if m.get("id") == rid:
                if "error" in m:
                    raise MDPError(f"JSON-RPC error: {json.dumps(m['error'])}", code=4)
                return m.get("result")
        raise MDPError(f"no response for request id {rid} to {method}")

    def notify(self, method, params=None):
        payload = {"jsonrpc": "2.0", "method": method}
        if params:
            payload["params"] = params
        self._post(payload)

    def initialize(self):
        result = self.request("initialize", {
            "protocolVersion": PROTOCOL,
            "capabilities": {},
            "clientInfo": {"name": "mdp-cli", "version": "0.1"},
        })
        self.notify("notifications/initialized")
        return result


_session = None


def _get_session():
    global _session
    if _session is None:
        s = Session()
        s.initialize()
        _session = s
    return _session


def list_tools():
    s = _get_session()
    tools, cursor = [], None
    while True:
        res = s.request("tools/list", {"cursor": cursor} if cursor else {})
        tools.extend(res.get("tools", []))
        cursor = res.get("nextCursor")
        if not cursor:
            return tools


def call(tool, args=None):
    """Call a tool. Returns the result dict; raises ToolError on isError."""
    res = _get_session().request("tools/call", {"name": tool, "arguments": args or {}})
    if res and res.get("isError"):
        raise ToolError(res)
    return res


def result_payload(result):
    """Best-effort decode: structuredContent, else JSON text content, else the raw result."""
    if not result:
        return result
    if "structuredContent" in result:
        return result["structuredContent"]
    texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
    if len(texts) == 1:
        try:
            return json.loads(texts[0])
        except ValueError:
            return texts[0]
    return result


def main(argv):
    if len(argv) >= 1 and argv[0] == "tools":
        print(json.dumps(list_tools(), indent=2))
        return 0
    if len(argv) in (2, 3) and argv[0] == "call":
        try:
            args = json.loads(argv[2]) if len(argv) == 3 else {}
        except ValueError as exc:
            print(f"bad JSON args: {exc}", file=sys.stderr)
            return 2
        try:
            res = call(argv[1], args)
        except ToolError as exc:
            print(json.dumps(exc.result, indent=2))
            print("error: tool returned isError", file=sys.stderr)
            return 1
        print(json.dumps(res, indent=2))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except MDPError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(exc.code)
