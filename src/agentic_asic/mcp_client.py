"""Robust stdio JSON-RPC 2.0 MCP Client for agentic-asic."""

import json
import os
import subprocess
import signal
import time
from collections import deque
from queue import Empty, Queue
import threading
from typing import Any, Dict, List, Optional
from agentic_asic import __version__


class MCPClientSession:
    """Manages an active stdio connection to a Model Context Protocol server."""

    def __init__(
        self,
        command: List[str],
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        timeout: float = 60.0,
    ):
        self.command = command
        self.cwd = cwd
        self.env = os.environ.copy() if env is None else env
        self._lines = Queue()
        self._errors = deque(maxlen=20)
        self.timeout = timeout
        self.proc: Optional[subprocess.Popen] = None
        self._msg_id = 0
        self._lock = threading.Lock()
        self.server_info: Dict[str, Any] = {}
        self._start()

    def _start(self) -> None:
        self.proc = subprocess.Popen(
            self.command,
            cwd=self.cwd,
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            errors="replace",
            start_new_session=(os.name == "posix"),
        )

        def read_stdout(stream):
            try:
                for line in stream:
                    self._lines.put(line)
            finally:
                self._lines.put(None)

        self._readers = [
            threading.Thread(target=read_stdout, args=(self.proc.stdout,), daemon=True),
            threading.Thread(
                target=self._errors.extend, args=(self.proc.stderr,), daemon=True
            ),
        ]
        for reader in self._readers:
            reader.start()
        try:
            self._initialize()
        except BaseException:
            self.close()
            raise

    def _initialize(self) -> None:
        init_req = {
            "jsonrpc": "2.0",
            "id": self._get_next_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {
                    "name": "agentic-asic",
                    "version": __version__,
                },
            },
        }
        resp = self._send_request(init_req)
        self.server_info = resp.get("result", {}).get("serverInfo", {})

        # Send notifications/initialized per MCP specification
        notify_init = {
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        }
        self._send_notification(notify_init)

    def _get_next_id(self) -> int:
        with self._lock:
            self._msg_id += 1
            return self._msg_id

    def _send_notification(self, payload: Dict[str, Any]) -> None:
        if not self.proc or not self.proc.stdin:
            raise RuntimeError("MCP process not running")
        line = json.dumps(payload) + "\n"
        self.proc.stdin.write(line)
        self.proc.stdin.flush()

    def _send_request(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not self.proc or not self.proc.stdin or not self.proc.stdout:
            raise RuntimeError("MCP process not running")

        target_id = payload.get("id")
        line = json.dumps(payload) + "\n"
        self.proc.stdin.write(line)
        self.proc.stdin.flush()

        tool_budget = payload.get("params", {}).get("arguments", {}).get("timeout_ms")
        budget = (
            max(self.timeout, tool_budget / 1000 + 10) if tool_budget else self.timeout
        )
        deadline = time.monotonic() + budget
        while True:
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise Empty
                out_line = self._lines.get(timeout=remaining)
            except Empty:
                self.close()
                raise TimeoutError(
                    f"MCP {payload['method']} exceeded {budget}s"
                ) from None
            if not out_line:
                # Process exited or stdout closed
                stderr_output = "".join(self._errors)[-4096:]
                raise RuntimeError(
                    f"MCP process terminated unexpectedly while awaiting response to id={target_id}. "
                    f"Stderr: {stderr_output.strip()}"
                )
            out_line = out_line.strip()
            if not out_line:
                continue
            try:
                msg = json.loads(out_line)
                if msg.get("id") == target_id:
                    if "error" in msg:
                        raise RuntimeError(f"MCP JSON-RPC Error: {msg['error']}")
                    return msg
            except json.JSONDecodeError:
                # Non-JSON debug output from server
                continue

    def list_tools(self) -> List[Dict[str, Any]]:
        """List all tools registered by the MCP server."""
        req = {
            "jsonrpc": "2.0",
            "id": self._get_next_id(),
            "method": "tools/list",
            "params": {},
        }
        resp = self._send_request(req)
        return resp.get("result", {}).get("tools", [])

    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        """Call an MCP tool and return its payload."""
        req = {
            "jsonrpc": "2.0",
            "id": self._get_next_id(),
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": arguments or {},
            },
        }
        resp = self._send_request(req)
        result = resp.get("result", {})
        if result.get("isError"):
            raise RuntimeError(
                f"{name} returned an MCP error: {str(result.get('content'))[:1024]}"
            )
        content_list = result.get("content", [])
        if not content_list:
            return {}

        first_text = content_list[0].get("text", "")
        # Attempt to parse as JSON; fallback to raw text string
        try:
            return json.loads(first_text)
        except (json.JSONDecodeError, TypeError):
            return first_text

    def close(self) -> None:
        """Gracefully terminate the MCP session."""
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass
        if proc.poll() is None:
            try:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGTERM)
                else:
                    proc.terminate()
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except ProcessLookupError:
                pass
        proc.wait()
        for reader in self._readers:
            reader.join(timeout=1)
        proc.stdout.close()
        proc.stderr.close()


class MCPServerLocator:
    """Discovers and resolves binary paths for the 8 EDA MCP servers."""

    SERVERS = {
        "review": "mcp-rtl-review",
        "verilog": "mcp-verilog",
        "cocotb": "mcp-cocotb",
        "yosys": "mcp-yosys",
        "openroad": "mcp-openroad",
        "gds": "mcp-gds",
        "formal": "mcp-formal",
        "fpga": "mcp-fpga",
    }

    @classmethod
    def resolve(cls, server_key: str) -> Optional[List[str]]:
        repo_name = cls.SERVERS.get(server_key, server_key)
        env_var = f"MCP_{server_key.upper()}_PATH"
        if env_var in os.environ:
            path = os.path.abspath(os.environ[env_var])
            return ["node", path] if os.path.isfile(path) else None
        if os.environ.get("ASIC_EXPLICIT_SERVERS") == "1":
            return None

        # Check sibling directories relative to current repo or script
        script_dir = os.path.dirname(os.path.abspath(__file__))
        candidates = [
            os.path.join(script_dir, "..", "..", "..", repo_name, "dist", "index.js"),
            os.path.join(os.getcwd(), "..", repo_name, "dist", "index.js"),
        ]
        for c in candidates:
            abs_c = os.path.abspath(c)
            if os.path.isfile(abs_c):
                return ["node", abs_c]

        return None
