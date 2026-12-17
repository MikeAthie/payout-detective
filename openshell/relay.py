"""Optional private relay for a WSL-hosted QEMU guest and Windows recorder."""

import os
import socket
import socketserver
import subprocess
import sys
import threading
from pathlib import Path

RECORDER = ("127.0.0.1", 11434)
NAT = ("10.0.2.2", 31434)  # QEMU user networking's host-loopback alias


def listen(role):
    if role not in {"guest", "wsl"}:
        raise ValueError("only local relays")
    return ("127.0.0.1", 11434 if role == "guest" else 31434)


def pump(src, dest):
    try:
        while chunk := (os.read(src.fileno(), 65536) if src is sys.stdin.buffer else src.read1(65536)):
            dest.write(chunk)
            dest.flush()
    except OSError:
        pass
    finally:
        dest.close()


def pipe(client, outgoing, incoming):
    client.settimeout(300)
    thread = threading.Thread(target=pump, args=(client.makefile("rb"), outgoing), daemon=True)
    thread.start()
    pump(incoming, client.makefile("wb"))
    client.shutdown(socket.SHUT_RDWR)
    thread.join(timeout=2)


class Proxy(socketserver.BaseRequestHandler):
    def handle(self):
        if sys.argv[1] == "guest":
            with socket.create_connection(NAT, timeout=300) as guest:
                pipe(self.request, guest.makefile("wb"), guest.makefile("rb"))
        else:
            # Invoke this same file on Windows. No listener on the Windows LAN.
            script = subprocess.check_output(["wslpath", "-w", str(Path(__file__).resolve())],
                                             text=True).strip()
            with subprocess.Popen([sys.argv[2], "-I", script, "windows"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                try:
                    pipe(self.request, proc.stdin, proc.stdout)
                finally:
                    if proc.poll() is None:
                        proc.terminate()


if __name__ == "__main__":
    if sys.argv[1] == "windows":
        with socket.create_connection(RECORDER, timeout=300) as target:
            thread = threading.Thread(target=pump, args=(sys.stdin.buffer, target.makefile("wb")),
                                      daemon=True)
            thread.start()
            pump(target.makefile("rb"), sys.stdout.buffer)
    else:
        socketserver.ThreadingTCPServer.allow_reuse_address = True
        with socketserver.ThreadingTCPServer(listen(sys.argv[1]), Proxy) as server:
            server.serve_forever()
