#!/usr/bin/env python3
"""3D CITY WORLD SIMULATOR dashboard: runs the project's .sh files in web terminals.

Usage: python3 dashboard.py [--port 8080] [--no-browser]
Needs only the Python standard library (Linux).
"""
import argparse
import base64
import fcntl
import json
import os
import pty
import queue
import select
import signal
import struct
import subprocess
import termios
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
HISTORY_BYTES = 256 * 1024

STATIC = {
    "/": ("dashboard.html", "text/html; charset=utf-8"),
    "/vendor/xterm.js": ("vendor/xterm.js", "text/javascript; charset=utf-8"),
    "/vendor/addon-fit.js": ("vendor/addon-fit.js", "text/javascript; charset=utf-8"),
    "/vendor/xterm.css": ("vendor/xterm.css", "text/css; charset=utf-8"),
}


class Hub:
    """Sends terminal events to every open browser tab."""

    def __init__(self):
        self.lock = threading.RLock()
        self.clients = set()

    def publish(self, event):
        with self.lock:
            for client in list(self.clients):
                try:
                    client.put_nowait(event)
                except queue.Full:
                    # Too slow: drop it. The browser reconnects and gets the history.
                    self.clients.discard(client)


hub = Hub()


def session_pids(sid):
    """Live processes in a terminal session, including background ones (Gazebo)."""
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            stat = Path("/proc", entry, "stat").read_text()
        except OSError:
            continue
        fields = stat.rsplit(")", 1)[1].split()  # state, ppid, pgrp, session, ...
        if fields[0] != "Z" and int(fields[3]) == sid:
            pids.append(int(entry))
    return pids


def end_session(sid, steps):
    """Send each signal in turn until every process in the session has exited."""
    for sig, timeout in steps:
        for pid in session_pids(sid):
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not session_pids(sid):
                return
            time.sleep(0.1)


class Terminal:
    def __init__(self, key, script):
        self.key = key
        self.script = script
        self.state = "idle"  # idle | running | stopping | exited
        self.code = None
        self.history = bytearray()
        self.size = (24, 80)
        self.master = None
        self.proc = None

    # All state below is guarded by hub.lock, so snapshots and live output never overlap.

    def snapshot(self):
        return {
            "type": "snapshot", "id": self.key, "state": self.state, "code": self.code,
            "data": base64.b64encode(self.history).decode(),
        }

    def set_state(self, state, code=None):
        with hub.lock:
            self.state, self.code = state, code
            hub.publish({"type": "state", "id": self.key, "state": state, "code": code})

    def output(self, data):
        with hub.lock:
            self.history += data
            del self.history[:-HISTORY_BYTES]
            hub.publish({"type": "output", "id": self.key,
                         "data": base64.b64encode(data).decode()})

    def run(self):
        with hub.lock:
            if self.state in ("running", "stopping"):
                return
            master, slave = pty.openpty()
            try:
                os.set_blocking(master, False)
                self.master = master
                self.resize(*self.size)
                # setsid --ctty gives the script its own session and a real terminal.
                self.proc = subprocess.Popen(
                    ["setsid", "--ctty", "bash", str(HERE / self.script)],
                    stdin=slave, stdout=slave, stderr=slave, cwd=HERE,
                    env={**os.environ, "TERM": "xterm-256color"},
                )
            except OSError:
                self.master = None
                os.close(master)
                raise
            finally:
                os.close(slave)
            self.history.clear()
            self.state, self.code = "running", None
            hub.publish(self.snapshot())
            threading.Thread(target=self._pump, args=(master, self.proc), daemon=True).start()

    def _pump(self, master, proc):
        exited_at = None
        while True:
            if proc.poll() is not None:
                exited_at = exited_at or time.monotonic()
                if time.monotonic() - exited_at > 0.5:
                    break  # a background process may keep the terminal open forever
            if not select.select([master], [], [], 0.1)[0]:
                if exited_at:
                    break
                continue
            try:
                data = os.read(master, 65536)
            except BlockingIOError:
                continue
            except OSError:  # every process closed the terminal
                proc.wait()
                break
            self.output(data)

        self.set_state("stopping")
        end_session(proc.pid, [(signal.SIGTERM, 3), (signal.SIGKILL, 1)])
        with hub.lock:
            self.master = None
            os.close(master)
            self.set_state("exited", proc.returncode)

    def stop(self):
        with hub.lock:
            if self.state not in ("running", "stopping"):
                return
            self.set_state("stopping")
            sid = self.proc.pid
        end_session(sid, [(signal.SIGINT, 5), (signal.SIGTERM, 3), (signal.SIGKILL, 1)])

    def write(self, text):
        with hub.lock:
            if self.master is not None:
                try:
                    os.write(self.master, text.encode())
                except OSError:
                    pass  # the script is not reading its input

    def resize(self, rows, cols):
        with hub.lock:
            self.size = (rows, cols)
            if self.master is not None:
                fcntl.ioctl(self.master, termios.TIOCSWINSZ,
                            struct.pack("HHHH", rows, cols, 0, 0))


TERMINALS = {t.key: t for t in (
    Terminal("px4", "run_px4.sh"),
    Terminal("agent", "run_XRCCEAgent.sh"),
    Terminal("code", "run_code.sh"),
)}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", content_type="text/plain; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        """Other websites must not be able to drive these terminals."""
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (
            origin is None or origin in {f"http://{h}" for h in hosts})

    def do_GET(self):
        if not self.allowed():
            return self.reply(403)
        if self.path == "/events":
            return self.events()
        if self.path not in STATIC:
            return self.reply(404)
        name, content_type = STATIC[self.path]
        self.reply(200, (HERE / name).read_bytes(), content_type)

    def events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        client = queue.Queue(maxsize=2000)
        with hub.lock:
            for terminal in TERMINALS.values():
                client.put_nowait(terminal.snapshot())
            hub.clients.add(client)
        try:
            while client in hub.clients:
                try:
                    message = f"data: {json.dumps(client.get(timeout=15))}\n\n"
                except queue.Empty:
                    message = ": keep-alive\n\n"
                self.wfile.write(message.encode())
        except OSError:
            pass  # tab closed
        finally:
            with hub.lock:
                hub.clients.discard(client)

    def do_POST(self):
        if not self.allowed() or self.headers.get("Content-Type") != "application/json":
            return self.reply(403)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            terminal = TERMINALS[body["id"]]
            if self.path == "/run":
                terminal.run()
            elif self.path == "/stop":
                threading.Thread(target=terminal.stop, daemon=True).start()
            elif self.path == "/input":
                terminal.write(str(body["data"]))
            elif self.path == "/resize":
                terminal.resize(min(max(int(body["rows"]), 2), 1000),
                                min(max(int(body["cols"]), 2), 1000))
            else:
                return self.reply(404)
        except (KeyError, TypeError, ValueError):
            return self.reply(400)
        except OSError as error:
            return self.reply(500, str(error).encode())
        self.reply(204)


class Server(ThreadingHTTPServer):
    daemon_threads = True


def interrupt(*_):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description="3D CITY WORLD SIMULATOR dashboard")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    args = parser.parse_args()

    try:
        server = Server(("127.0.0.1", args.port), Handler)
    except OSError as error:
        parser.exit(1, f"Cannot use port {args.port}: {error.strerror}. Try --port 8081\n")

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    url = f"http://localhost:{args.port}"
    print(f"Dashboard: {url}  (Ctrl+C to quit and stop all scripts)", flush=True)
    if not args.no_browser:
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, signal.SIG_IGN)
        try:
            print("\nStopping scripts...", flush=True)
        except OSError:
            pass  # the launching terminal was closed
        stoppers = [threading.Thread(target=t.stop) for t in TERMINALS.values()]
        for thread in stoppers:
            thread.start()
        for thread in stoppers:
            thread.join()


if __name__ == "__main__":
    main()
