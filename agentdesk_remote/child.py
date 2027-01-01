"""Persistent stdio MCP child with restart-on-crash."""

from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import threading
import time
from typing import Any


class ChildError(RuntimeError):
    """Raised when the stdio MCP child cannot answer."""


class StdioChild:
    def __init__(self, command: list[str], env: dict[str, str] | None = None):
        if not command:
            raise ChildError("MCP child command is empty")
        self.command = list(command)
        self.env = dict(os.environ if env is None else env)
        self._proc: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()
        self._next_id = 1
        self._initialized = False
        self._init_result: dict[str, Any] | None = None
        self._stderr_thread: threading.Thread | None = None
        self._stdout_buf = bytearray()

    def start(self) -> None:
        with self._lock:
            self._start_locked()

    def close(self) -> None:
        with self._lock:
            self._stop_locked()

    def request(self, method: str, params: dict | None = None, timeout: float = 60.0) -> Any:
        with self._lock:
            self._ensure_locked()
            if method != "initialize" and not self._initialized:
                self._initialize_locked()
            return self._request_locked(method, params or {}, timeout)

    def notify(self, method: str, params: dict | None = None) -> None:
        with self._lock:
            self._ensure_locked()
            self._write_locked({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def initialize(self, client_info: dict | None = None) -> dict:
        with self._lock:
            self._ensure_locked()
            return self._initialize_locked(client_info)

    def _initialize_locked(self, client_info: dict | None = None) -> dict:
        if self._initialized and self._init_result is not None:
            return self._init_result
        result = self._request_locked(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": client_info or {"name": "agentdesk-remote", "version": "0.1.0"},
            },
            30.0,
        )
        self._write_locked({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._initialized = True
        self._init_result = result
        return result

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _ensure_locked(self) -> None:
        if self._proc is None or self._proc.poll() is not None:
            self._start_locked()

    def _start_locked(self) -> None:
        self._stop_locked()
        self._stdout_buf.clear()
        self._proc = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            env=self.env,
        )
        self._initialized = False
        self._init_result = None
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._stderr_thread.start()
        time.sleep(0.05)
        if self._proc.poll() is not None:
            raise ChildError(f"MCP child exited immediately: {self.command!r}")

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._initialized = False
        self._init_result = None
        self._stdout_buf.clear()
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)

    def _drain_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        for raw in proc.stderr:
            text = raw.decode(errors="replace").rstrip()
            if text:
                print(f"agentdesk-remote child: {text}", file=sys.stderr)

    def _write_locked(self, message: dict) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise ChildError("MCP child is not running")
        try:
            proc.stdin.write(json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n")
            proc.stdin.flush()
        except OSError as exc:
            self._initialized = False
            raise ChildError(f"failed to write to MCP child: {exc}") from exc

    def _request_locked(self, method: str, params: dict, timeout: float) -> Any:
        req_id = self._next_id
        self._next_id += 1
        self._write_locked({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        deadline = time.time() + timeout
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise ChildError(f"MCP child timed out on {method}")
            message = self._read_locked(remaining)
            if message.get("id") != req_id:
                continue
            if "error" in message:
                error = message["error"]
                raise ChildError(error.get("message") or str(error))
            return message.get("result")

    def _read_locked(self, timeout: float) -> dict:
        proc = self._proc
        if proc is None or proc.stdout is None:
            raise ChildError("MCP child is not running")
        deadline = time.time() + timeout
        fd = proc.stdout.fileno()
        while True:
            line = self._pop_line()
            if line is not None:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    return message
                continue
            remaining = deadline - time.time()
            if remaining <= 0:
                raise ChildError("MCP child timed out waiting for a reply")
            if proc.poll() is not None and not self._stdout_buf:
                self._initialized = False
                raise ChildError("MCP child exited")
            ready, _, _ = select.select([fd], [], [], min(0.2, remaining))
            if not ready:
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                if proc.poll() is not None:
                    self._initialized = False
                    raise ChildError("MCP child exited")
                continue
            self._stdout_buf.extend(chunk)

    def _pop_line(self) -> str | None:
        newline = self._stdout_buf.find(b"\n")
        if newline < 0:
            return None
        line = bytes(self._stdout_buf[:newline])
        del self._stdout_buf[: newline + 1]
        return line.decode("utf-8", errors="replace").strip()
