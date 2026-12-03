"""Run the PDF worker in a contained child process.

Windows
    The worker is created suspended with a restricted copy of the user's
    token: every privilege except change-notify is removed and the integrity
    level is lowered to Low. A Low-integrity process can read the PDF and the
    Python installation but cannot write to the user's files, the registry
    hive or other processes at Medium integrity, and cannot send window
    messages to them. Before the worker runs any code it is placed in a Job
    Object with a per-process memory ceiling, a one-process limit (it cannot
    start children), kill-on-close (an abandoned or crashed server never
    leaves a decoder running), die-on-unhandled-exception and UI restrictions
    (no clipboard, desktop switching, global atoms or system settings). Only
    its three standard handles are inherited. If containment cannot be established, the worker is not started.

POSIX
    An address-space limit and a zero core-size limit are applied before exec,
    the worker gets its own session, and its priority is lowered.

Every run has a wall-clock deadline and can be cancelled. The worker still
runs as the same user account and can open network connections; an
AppContainer (or a separate account) would be required to remove those.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import threading
import time
from typing import Any, BinaryIO, Sequence


WORKER = Path(__file__).with_name("pdf_worker.py")
_MAX_OUTPUT_BYTES = 256 * 1024 * 1024
_LIMITS_FAILED = 125
_POSIX_BOOTSTRAP = """
import os
import sys

try:
    import resource

    memory_limit = int(sys.argv[2])
    resource.setrlimit(resource.RLIMIT_AS, (memory_limit, memory_limit))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.nice(5)
    os.execv(sys.argv[3], sys.argv[3:])
except (ImportError, OSError, ValueError):
    sys.exit(int(sys.argv[1]))
"""
log = logging.getLogger("rag_pdf.sandbox")
_isolation: str | None = None


class SandboxError(RuntimeError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def isolation_level() -> str | None:
    """How the most recent worker was isolated: ``low_integrity``, ``job`` or ``rlimit``."""

    return _isolation


# --------------------------------------------------------------------------- Windows


@dataclass
class _Job:
    handle: Any = None

    def close(self) -> None:
        if self.handle:
            import ctypes

            ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(self.handle)
            self.handle = None


def _create_job(memory_limit: int) -> _Job:
    import ctypes
    from ctypes import wintypes

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
        ]

    class EXTENDED(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        raise SandboxError("sandbox_unavailable")
    job = _Job(handle)
    info = EXTENDED()
    info.BasicLimitInformation.LimitFlags = 0x100 | 0x8 | 0x2000 | 0x400  # memory, active process, kill on close, die on exception
    info.BasicLimitInformation.ActiveProcessLimit = 1
    info.ProcessMemoryLimit = memory_limit
    if not kernel32.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
        job.close()
        raise SandboxError("sandbox_unavailable")
    ui = wintypes.DWORD(0xFF)  # JOB_OBJECT_UILIMIT_*: handles, clipboard, system parameters, display, atoms, desktop, exit
    if not kernel32.SetInformationJobObject(handle, 4, ctypes.byref(ui), ctypes.sizeof(ui)):
        job.close()
        raise SandboxError("sandbox_unavailable")
    return job


def _assign(job: _Job, process_handle: int) -> None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    if not kernel32.AssignProcessToJobObject(job.handle, process_handle):
        raise SandboxError("sandbox_unavailable")



def _low_integrity_token() -> Any:
    """Return a primary token: the caller's, without privileges, at Low integrity."""

    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.CreateRestrictedToken.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetLengthSid.argtypes = [ctypes.c_void_p]
    advapi32.GetLengthSid.restype = wintypes.DWORD
    advapi32.SetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    own = wintypes.HANDLE()
    access = 0x0001 | 0x0002 | 0x0008 | 0x0080  # assign primary, duplicate, query, adjust default
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), access, ctypes.byref(own)):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken")
    restricted = wintypes.HANDLE()
    try:
        if not advapi32.CreateRestrictedToken(own, 0x1, 0, None, 0, None, 0, None, ctypes.byref(restricted)):  # DISABLE_MAX_PRIVILEGE
            raise OSError(ctypes.get_last_error(), "CreateRestrictedToken")
    finally:
        kernel32.CloseHandle(own)
    sid = ctypes.c_void_p()
    if not advapi32.ConvertStringSidToSidW("S-1-16-4096", ctypes.byref(sid)):  # Low mandatory level
        kernel32.CloseHandle(restricted)
        raise OSError(ctypes.get_last_error(), "ConvertStringSidToSid")
    try:
        label = SID_AND_ATTRIBUTES(sid, 0x20)  # SE_GROUP_INTEGRITY
        size = ctypes.sizeof(label) + advapi32.GetLengthSid(sid)
        if not advapi32.SetTokenInformation(restricted, 25, ctypes.byref(label), size):  # TokenIntegrityLevel
            kernel32.CloseHandle(restricted)
            raise OSError(ctypes.get_last_error(), "SetTokenInformation")
    finally:
        kernel32.LocalFree(sid)
    return restricted


class _ContainedProcess:
    """The small part of the ``subprocess.Popen`` interface the sandbox uses."""

    def __init__(self, handle: int, pid: int, stdin: BinaryIO, stdout: BinaryIO, job: _Job) -> None:
        self._handle = handle
        self.pid = pid
        self.stdin = stdin
        self.stdout = stdout
        self.job = job
        self.returncode: int | None = None

    def poll(self) -> int | None:
        import _winapi

        if self.returncode is None and _winapi.WaitForSingleObject(self._handle, 0) == _winapi.WAIT_OBJECT_0:
            self.returncode = _winapi.GetExitCodeProcess(self._handle)
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        import _winapi

        if self.returncode is not None:
            return self.returncode
        millis = _winapi.INFINITE if timeout is None else max(0, int(timeout * 1000))
        if _winapi.WaitForSingleObject(self._handle, millis) == _winapi.WAIT_TIMEOUT:
            raise subprocess.TimeoutExpired("pdf-worker", timeout or 0)
        self.returncode = _winapi.GetExitCodeProcess(self._handle)
        return self.returncode

    def kill(self) -> None:
        import _winapi

        if self.poll() is None:
            try:
                _winapi.TerminateProcess(self._handle, 1)
            except OSError:
                pass

    def close(self) -> None:
        import _winapi

        for stream in (self.stdin, self.stdout):
            try:
                stream.close()
            except OSError:
                pass
        if self._handle:
            _winapi.CloseHandle(self._handle)
            self._handle = 0
        self.job.close()


def _spawn_windows(argv: Sequence[str], *, cwd: Path, env: dict[str, str], memory_limit: int) -> _ContainedProcess:
    import ctypes
    from ctypes import wintypes
    import _winapi
    import msvcrt

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
            ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE),
        ]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                    ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t)]
    kernel32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                                   ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
    kernel32.ResumeThread.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi32.CreateProcessAsUserW.argtypes = [
        wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL,
        wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(PROCESS_INFORMATION)]

    token = job = child_in = parent_in = parent_out = child_out = null_fd = None
    attributes_initialized = False
    info = PROCESS_INFORMATION()
    try:
        token = _low_integrity_token()
        job = _create_job(memory_limit)
        child_in, parent_in = _winapi.CreatePipe(None, 0)
        parent_out, child_out = _winapi.CreatePipe(None, 0)
        null_fd = os.open(os.devnull, os.O_WRONLY)
        child_handles = (child_in, child_out, msvcrt.get_osfhandle(null_fd))
        for handle in child_handles:
            os.set_handle_inheritable(handle, True)
        size = ctypes.c_size_t()
        kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attributes = ctypes.create_string_buffer(size.value)
        if not kernel32.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)):
            raise OSError(ctypes.get_last_error(), "InitializeProcThreadAttributeList")
        attributes_initialized = True
        inherit = (wintypes.HANDLE * 3)(*child_handles)
        if not kernel32.UpdateProcThreadAttribute(attributes, 0, 0x20002, inherit, ctypes.sizeof(inherit), None, None):
            raise OSError(ctypes.get_last_error(), "UpdateProcThreadAttribute")  # PROC_THREAD_ATTRIBUTE_HANDLE_LIST

        startup = STARTUPINFOEXW()
        startup.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        startup.StartupInfo.dwFlags = 0x100  # STARTF_USESTDHANDLES
        startup.StartupInfo.hStdInput, startup.StartupInfo.hStdOutput, startup.StartupInfo.hStdError = child_handles
        startup.lpAttributeList = ctypes.addressof(attributes)
        block = "".join(f"{key}={value}\0" for key, value in sorted(env.items(), key=lambda item: item[0].upper())) + "\0"
        environment = ctypes.create_unicode_buffer(block, len(block))
        command = ctypes.create_unicode_buffer(subprocess.list2cmdline(list(argv)))
        flags = 0x4 | 0x08000000 | 0x4000 | 0x400 | 0x80000  # suspended, no window, below normal, unicode env, extended info
        if not advapi32.CreateProcessAsUserW(token, argv[0], command, None, None, True, flags, environment, str(cwd),
                                             ctypes.byref(startup), ctypes.byref(info)):
            raise OSError(ctypes.get_last_error(), "CreateProcessAsUser")
    except BaseException:
        if job is not None:
            job.close()
        for handle in (parent_in, parent_out):
            if handle is not None:
                _winapi.CloseHandle(handle)
        raise
    finally:
        if attributes_initialized:
            kernel32.DeleteProcThreadAttributeList(attributes)
        for handle in (child_in, child_out):
            if handle is not None:
                _winapi.CloseHandle(handle)
        if null_fd is not None:
            os.close(null_fd)
        if token is not None:
            kernel32.CloseHandle(token)

    process = _ContainedProcess(int(info.hProcess), int(info.dwProcessId),
                                open(msvcrt.open_osfhandle(parent_in, 0), "wb", buffering=0),
                                open(msvcrt.open_osfhandle(parent_out, 0), "rb", buffering=0), job)
    try:
        _assign(job, int(info.hProcess))  # before the first instruction of the worker runs
        if kernel32.ResumeThread(info.hThread) != 1:
            raise SandboxError("sandbox_unavailable")
    except SandboxError:
        process.kill()
        process.wait()
        process.close()
        kernel32.CloseHandle(info.hThread)
        raise
    kernel32.CloseHandle(info.hThread)
    return process


# --------------------------------------------------------------------------- common


def _environment(temp_dir: Path) -> dict[str, str]:
    keep = {"SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "COMSPEC", "LANG", "LC_ALL"}
    env = {key: value for key, value in os.environ.items() if key.upper() in keep}
    env.update({"TEMP": str(temp_dir), "TMP": str(temp_dir), "TMPDIR": str(temp_dir), "PYTHONUTF8": "1"})
    return env


def interpreter() -> str:
    """The interpreter that runs contained code.

    A Windows venv ``python.exe`` is a redirector that starts the base
    interpreter as a child, which the one-process job limit would refuse (and
    which would otherwise escape it), so the base interpreter is used and
    given this environment's package directories explicitly.
    """

    return getattr(sys, "_base_executable", None) or sys.executable


def spawn_contained(argv: Sequence[str], *, cwd: Path, env: dict[str, str], memory_limit: int) -> Any:
    """Start ``argv`` under the containment described in the module docstring."""

    global _isolation
    if os.name == "nt":
        try:
            process = _spawn_windows(argv, cwd=cwd, env=env, memory_limit=memory_limit)
            _isolation = "low_integrity"
            return process
        except (OSError, SandboxError) as exc:
            raise SandboxError("sandbox_unavailable") from exc

    # Run Python only after exec, where locks from the threaded server cannot be inherited.
    launcher = [interpreter(), "-I", "-S", "-B", "-c", _POSIX_BOOTSTRAP, str(_LIMITS_FAILED), str(memory_limit), *argv]
    try:
        process = subprocess.Popen(launcher, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   cwd=cwd, env=env, start_new_session=True)
    except OSError as exc:
        raise SandboxError("sandbox_unavailable") from exc
    _isolation = "rlimit"
    return process


def _release(process: Any) -> None:
    if process.poll() is None:
        process.kill()
        process.wait()
    if isinstance(process, _ContainedProcess):
        process.close()
    else:
        for stream in (process.stdin, process.stdout):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        job = getattr(process, "job", None)
        if job is not None:
            job.close()


def run_worker(request: dict, *, temp_dir: Path, timeout: float, memory_limit: int,
               cancel: threading.Event | None = None) -> dict:
    """Run one extraction request and return the worker's JSON result."""
    temp_dir.mkdir(parents=True, exist_ok=True)
    paths = sysconfig.get_paths()
    request = {**request, "site_packages": list(dict.fromkeys([paths["purelib"], paths["platlib"]]))}
    process = spawn_contained([interpreter(), "-I", "-B", "-X", "utf8", str(WORKER)],
                              cwd=temp_dir, env=_environment(temp_dir), memory_limit=memory_limit)
    reader: threading.Thread | None = None
    try:
        output: list[bytes] = []
        reader = threading.Thread(target=lambda: output.append(process.stdout.read(_MAX_OUTPUT_BYTES + 1)), daemon=True)
        reader.start()
        try:
            process.stdin.write(json.dumps(request).encode("utf-8"))
            process.stdin.close()
        except OSError:
            pass  # the worker died before reading its request; reported from its exit status below
        deadline = time.monotonic() + timeout
        while True:
            if cancel is not None and cancel.is_set():
                raise SandboxError("cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SandboxError("extraction_timeout")
            try:
                process.wait(timeout=min(0.25, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
        reader.join(timeout=10)
        data = output[0] if output else b""
        if os.name == "posix" and process.returncode == _LIMITS_FAILED:
            raise SandboxError("sandbox_unavailable")
        if process.returncode != 0:
            raise SandboxError("pdf_too_complex" if data == b"" else "extraction_failed")
        if len(data) > _MAX_OUTPUT_BYTES:
            raise SandboxError("pdf_too_complex")
        try:
            result = json.loads(data)
        except ValueError as exc:
            raise SandboxError("extraction_failed") from exc
        if not isinstance(result, dict):
            raise SandboxError("extraction_failed")
        return result
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        if reader is not None:
            reader.join(timeout=5)
        _release(process)
