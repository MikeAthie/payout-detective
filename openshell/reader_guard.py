"""Extra isolation for stdio readers. OpenShell can match ancestor executables."""

import ctypes
import errno
import os
import socket
import sys
from pathlib import Path


def is_reader(args):
    return ("payout_detective.adapters.tools" in args
            or any(Path(arg).name == "payout-detective-mcp" for arg in args))


def confine():
    # Linux x86_64 seccomp filter. Permit the event loop's local socketpair,
    # deny network socket creation even under an authorized Node ancestor.
    if os.uname().machine != "x86_64":
        raise RuntimeError("reader requires the qualified architecture")

    class Instruction(ctypes.Structure):
        _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte),
                    ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint)]

    class Program(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(Instruction))]

    load_word, jump_eq, ret = 0x20, 0x15, 0x06
    deny, allow = 0x00050000 | errno.EACCES, 0x7FFF0000
    instructions = (Instruction * 8)(
        (load_word, 0, 0, 4), (jump_eq, 0, 4, 0xC000003E),  # AUDIT_ARCH_X86_64
        (load_word, 0, 0, 0), (jump_eq, 0, 3, 41),  # __NR_socket
        (load_word, 0, 0, 16), (jump_eq, 1, 0, socket.AF_UNIX),
        (ret, 0, 0, deny), (ret, 0, 0, allow),
    )
    program = Program(len(instructions), instructions)
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    if prctl(38, 1, 0, 0, 0) or prctl(22, 2, ctypes.byref(program), 0, 0):
        raise OSError(ctypes.get_errno(), "cannot isolate reader")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM):
            raise RuntimeError("reader network remained available")
    except PermissionError as exc:
        if exc.errno != errno.EACCES:
            raise


def is_cli(command_line):
    return b"/app/.venv/bin/payout-detective" in command_line.split(bytes([0]))


def watch_provider():
    # Correlate one real S04 open attempt with the child, Node and CLI.
    # Record no command arguments, paths, secrets, or content from the file.
    cli = node = 0
    pid = os.getppid()
    for _ in range(12):
        if pid <= 1:
            break
        parent = Path("/proc", str(pid))
        exe = os.readlink(parent / "exe")
        if exe == "/usr/local/bin/node":
            node = pid
        if node and is_cli((parent / "cmdline").read_bytes()):
            cli = pid
            break
        pid = int((parent / "status").read_text().split("PPid:")[1].split()[0])

    # Observe the return or actual exception from Path.open. No source is
    # preloaded, replaced, or retried. Leave the original result untouched.
    import json

    def observe(code, offset, value):
        if code is not Path.open.__code__:
            return
        caller = sys._getframe(1)
        path = str(caller.f_locals.get("self"))
        if not path.startswith("/evidence/provider/"):
            return
        frame = caller.f_back
        while frame:
            if (frame.f_globals.get("__name__") == "payout_detective.adapters.provider"
                    and frame.f_code.co_name == "get_provider_history"):
                scope = frame.f_locals["scope"]
                if path != f"/evidence/provider/{scope.fixture_revision}.json":
                    return
                error = getattr(value, "errno", -1) if isinstance(value, BaseException) else 0
                report = dict(cli=bool(cli), node=bool(node), mcp=True, reader_denied=True,
                              provider_open=True, uid=os.geteuid(), cli_pid=cli,
                              node_pid=node, mcp_pid=os.getpid(), error=error,
                              run_id=scope.run_id, revision=scope.fixture_revision)
                with Path("/sandbox/.reader-proof").open("x") as out:
                    json.dump(report, out)
                break
            frame = frame.f_back

    monitor = sys.monitoring
    monitor.use_tool_id(3, "provider-open")
    monitor.register_callback(3, monitor.events.PY_RETURN, observe)
    monitor.register_callback(3, monitor.events.PY_UNWIND, observe)
    monitor.set_local_events(3, Path.open.__code__, monitor.events.PY_RETURN)
    monitor.set_events(3, monitor.events.PY_UNWIND)


_active = False


def activate():
    global _active
    if not _active and is_reader(sys.orig_argv):
        _active = True
        try:
            confine()
            watch_provider()
        except BaseException:
            os._exit(125)
