#!/usr/bin/env python3
"""
CLI wrapper and batch runner for Compositor's stdio MCP binary (`compositor-mcp`).

Zero external dependencies (Python 3 standard library only). Useful when an agent
has shell access and wants to:
  - Run a multi-step MCP workflow in a single shell call (`batch`) with $N / $prev
    JSON path references (saving LLM round-trips and tokens).
  - Save a `preview` image directly to a local PNG file (`preview --out ...`).
  - Search tools, inspect schemas, or call single Compositor tools from scripts.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


BUNDLE_ID = "com.wonderassembly.compositor"
REF_PATTERN = re.compile(r"^\$(prev|\d+)((?:\.[A-Za-z0-9_]+|\[\d+\])*)$")


def locate_mcp_binary(explicit: str | None = None) -> str:
    """Locate `compositor-mcp` from explicit path, env var, running app, /Applications, or Spotlight."""
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env_bin = os.environ.get("COMPOSITOR_MCP_BIN")
    if env_bin:
        candidates.append(env_bin)

    # 1. Running Compositor.app takes priority (matches MCPConnect.launcher).
    try:
        ps = subprocess.run(
            ["/bin/ps", "-axo", "comm="],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        for line in ps.stdout.splitlines():
            line = line.strip()
            if line.endswith("/Contents/MacOS/Compositor"):
                app_dir = line[: -len("/Contents/MacOS/Compositor")]
                candidates.append(f"{app_dir}/Contents/MacOS/compositor-mcp")
                break
    except OSError:
        pass

    # 2. Standard install locations.
    candidates.extend([
        "/Applications/Compositor.app/Contents/MacOS/compositor-mcp",
        str(Path.home() / "Applications/Compositor.app/Contents/MacOS/compositor-mcp"),
    ])

    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path

    # 3. Spotlight fallback.
    try:
        md = subprocess.run(
            ["/usr/bin/mdfind", f'kMDItemCFBundleIdentifier == "{BUNDLE_ID}"'],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        for line in md.stdout.splitlines():
            candidate = os.path.join(line.strip(), "Contents/MacOS/compositor-mcp")
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    except OSError:
        pass

    raise FileNotFoundError(
        "Could not locate compositor-mcp. Install Compositor.app in /Applications, "
        "pass --bin /path/to/compositor-mcp, or set COMPOSITOR_MCP_BIN."
    )


class MCPClient:
    """Minimal line-delimited JSON-RPC 2.0 client over stdio for `compositor-mcp`."""

    def __init__(self, binary: str, app_path: str | None = None, timeout: int | None = None):
        cmd = [binary]
        if app_path:
            cmd.extend(["--app", app_path])
        if timeout is not None:
            cmd.extend(["--timeout", str(timeout)])
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._id = 0

    def __enter__(self) -> "MCPClient":
        self.request(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "compositor-skill-cli", "version": "1.0.0"},
            },
        )
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self._id += 1
        req_id = self._id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"compositor-mcp closed unexpectedly. {stderr.strip()}".strip())
        msg = json.loads(line)
        if "error" in msg:
            err = msg["error"]
            raise RuntimeError(f"JSON-RPC error {err.get('code')}: {err.get('message')}")
        return msg.get("result", {})

    def call_meta(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
            raise RuntimeError(" ".join(t for t in texts if t) or "Tool call failed.")
        return result


def extract_payload(result: dict[str, Any]) -> Any:
    if "structuredContent" in result:
        return result["structuredContent"]
    for item in result.get("content", []):
        if item.get("type") == "text":
            try:
                return json.loads(item["text"])
            except json.JSONDecodeError:
                return {"text": item["text"]}
    return result


def save_image_from_result(result: dict[str, Any], out_path: str) -> dict[str, Any]:
    for item in result.get("content", []):
        if item.get("type") == "image" and item.get("data"):
            raw = base64.b64decode(item["data"])
            dest = Path(out_path).expanduser().resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
            return {
                "path": str(dest),
                "bytes": len(raw),
                "mimeType": item.get("mimeType", "image/png"),
            }
    raise RuntimeError("Tool response did not contain image data.")


def resolve_ref(expr: str, results: list[Any]) -> Any:
    match = REF_PATTERN.match(expr)
    if not match:
        return expr
    head, tail = match.group(1), match.group(2)
    if head == "prev":
        if not results:
            raise ValueError(f"Cannot resolve {expr}: no previous step result.")
        current = results[-1]
    else:
        idx = int(head)
        if idx < 0 or idx >= len(results):
            raise ValueError(f"Cannot resolve {expr}: step {idx} has not run yet.")
        current = results[idx]

    for token in re.findall(r"\.([A-Za-z0-9_]+)|\[(\d+)\]", tail):
        key, arr_idx = token
        if key:
            if not isinstance(current, dict) or key not in current:
                raise ValueError(f"Cannot resolve {expr}: missing key '{key}'.")
            current = current[key]
        else:
            pos = int(arr_idx)
            if not isinstance(current, list) or pos >= len(current):
                raise ValueError(f"Cannot resolve {expr}: index [{pos}] out of range.")
            current = current[pos]
    return current


def interpolate(obj: Any, results: list[Any]) -> Any:
    if isinstance(obj, str):
        return resolve_ref(obj, results)
    if isinstance(obj, list):
        return [interpolate(item, results) for item in obj]
    if isinstance(obj, dict):
        return {k: interpolate(v, results) for k, v in obj.items()}
    return obj


def cmd_locate(args: argparse.Namespace) -> int:
    print(locate_mcp_binary(args.bin))
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    binary = locate_mcp_binary(args.bin)
    params: dict[str, Any] = {}
    if args.query:
        params["query"] = args.query
    if args.category:
        params["category"] = args.category
    with MCPClient(binary, args.app, args.timeout) as client:
        data = extract_payload(client.call_meta("search_compositor_tools", params))
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        for item in data.get("tools", []):
            req = "project_id" if item.get("requires_project_id") else "global"
            ro = "ro" if item.get("read_only") else "rw"
            print(f"{item['name']:<20} [{item['category']:<10} {req:<10} {ro}] {item['description']}")
    return 0


def cmd_schema(args: argparse.Namespace) -> int:
    binary = locate_mcp_binary(args.bin)
    with MCPClient(binary, args.app, args.timeout) as client:
        data = extract_payload(client.call_meta("get_tool_schema", {"name": args.name}))
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


def cmd_call(args: argparse.Namespace) -> int:
    binary = locate_mcp_binary(args.bin)
    if args.args_file:
        tool_args = json.loads(Path(args.args_file).read_text(encoding="utf-8"))
    elif args.args:
        tool_args = json.loads(args.args)
    else:
        tool_args = {}
    if not isinstance(tool_args, dict):
        raise ValueError("--args must decode to a JSON object.")

    with MCPClient(binary, args.app, args.timeout) as client:
        res = client.call_meta("invoke_compositor_tool", {"name": args.name, "args": tool_args})
    if args.save_preview:
        info = save_image_from_result(res, args.save_preview)
        print(json.dumps(info, indent=2))
    else:
        print(json.dumps(extract_payload(res), indent=2, ensure_ascii=False))
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    binary = locate_mcp_binary(args.bin)
    with MCPClient(binary, args.app, args.timeout) as client:
        res = client.call_meta(
            "invoke_compositor_tool",
            {"name": "preview", "args": {"project_id": args.project_id}},
        )
    info = save_image_from_result(res, args.out)
    print(json.dumps(info, indent=2))
    return 0


def cmd_batch(args: argparse.Namespace) -> int:
    raw_text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
    steps = json.loads(raw_text)
    if not isinstance(steps, list):
        raise ValueError("Batch input must be a JSON array of {name, args?, save_preview?} objects.")

    binary = locate_mcp_binary(args.bin)
    results: list[Any] = []
    report: list[dict[str, Any]] = []

    with MCPClient(binary, args.app, args.timeout) as client:
        for idx, step in enumerate(steps):
            if not isinstance(step, dict) or "name" not in step:
                raise ValueError(f"Step {idx} must be an object with a 'name' key.")
            name = step["name"]
            step_args = interpolate(step.get("args", {}), results)
            try:
                res = client.call_meta("invoke_compositor_tool", {"name": name, "args": step_args})
                if "save_preview" in step:
                    payload = save_image_from_result(res, step["save_preview"])
                else:
                    payload = extract_payload(res)
                results.append(payload)
                report.append({"step": idx, "name": name, "ok": True, "result": payload})
            except Exception as exc:
                results.append(None)
                report.append({"step": idx, "name": name, "ok": False, "error": str(exc)})
                if not args.continue_on_error:
                    print(json.dumps({"completed": idx, "total": len(steps), "steps": report}, indent=2, ensure_ascii=False))
                    return 1

    print(json.dumps({"completed": len(steps), "total": len(steps), "steps": report}, indent=2, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="CLI controller for Compositor's MCP server.")
    p.add_argument("--bin", help="Explicit path to compositor-mcp binary.")
    p.add_argument("--app", help="Explicit path to Compositor.app.")
    p.add_argument("--timeout", type=int, help="Per-request timeout in seconds (5-300).")

    sub = p.add_subparsers(dest="command", required=True)

    sp_loc = sub.add_parser("locate", help="Print the located compositor-mcp binary path.")
    sp_loc.set_defaults(func=cmd_locate)

    sp_search = sub.add_parser("search", help="Search available Compositor tools.")
    sp_search.add_argument("query", nargs="?", default="", help="Optional keyword query.")
    sp_search.add_argument("--category", help="Optional category filter.")
    sp_search.add_argument("--json", action="store_true", help="Output raw JSON.")
    sp_search.set_defaults(func=cmd_search)

    sp_schema = sub.add_parser("schema", help="Print full JSON schema for a Compositor tool.")
    sp_schema.add_argument("name", help="Exact Compositor tool name.")
    sp_schema.set_defaults(func=cmd_schema)

    sp_call = sub.add_parser("call", help="Invoke a single Compositor tool.")
    sp_call.add_argument("name", help="Exact Compositor tool name.")
    sp_call.add_argument("--args", help="JSON object string of arguments.")
    sp_call.add_argument("--args-file", help="Path to JSON file containing arguments.")
    sp_call.add_argument("--save-preview", help="If calling preview, save PNG to this path.")
    sp_call.set_defaults(func=cmd_call)

    sp_prev = sub.add_parser("preview", help="Render canvas preview and save directly to a PNG file.")
    sp_prev.add_argument("project_id", help="Active project UUID.")
    sp_prev.add_argument("--out", required=True, help="Output PNG path.")
    sp_prev.set_defaults(func=cmd_preview)

    sp_batch = sub.add_parser("batch", help="Run a JSON array of tool steps in one MCP session.")
    sp_batch.add_argument("--file", help="Path to JSON file of steps (reads stdin if omitted).")
    sp_batch.add_argument("--continue-on-error", action="store_true", help="Keep running subsequent steps on error.")
    sp_batch.set_defaults(func=cmd_batch)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
