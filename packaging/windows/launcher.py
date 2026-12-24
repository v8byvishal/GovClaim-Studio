"""One-click Windows GUI launcher for GovClaim Studio (no console window).

Double-clicking ``GovClaim Studio.exe``:
  1. enforces a single launcher instance (named Windows mutex),
  2. starts ONLY its own backend child ``GovClaimStudio\\GovClaimStudio.exe``
     with CREATE_NO_WINDOW and captures stdout/stderr to diagnostic logs,
  3. polls ``http://127.0.0.1:8765/api/health`` until the server is ready,
  4. opens the default browser automatically,
  5. shows a small status window with a prominent ``Exit GovClaim Studio``
     button (with confirmation) that gracefully stops ONLY that backend,
     releases port 8765, and closes the launcher.

Diagnostic logs are written to ``%LOCALAPPDATA%\\GovClaimStudio\\logs``.
Stdlib-only (ctypes Win32 + urllib + subprocess); no tkinter, Node or Python
installation required at runtime because everything is bundled by PyInstaller.
"""
from __future__ import annotations

import ctypes
import datetime as _dt
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

URL = "http://127.0.0.1:8765"
HEALTH = URL + "/api/health"
READY_TIMEOUT = 90
PID_NAME = "govclaim.pid"
MUTEX_NAME = "Local\\GovClaimStudio_OneClick_Launcher"
WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_APP_BACKEND_DIED = 0x8001
WM_APP_SILENT_EXIT = 0x8002
BUTTON_EXIT = 1001
IDYES = 6
MB_OK = 0x00000000
MB_YESNO = 0x00000004
MB_ICONERROR = 0x00000010
MB_ICONWARNING = 0x00000030
MB_ICONINFORMATION = 0x00000040
MB_SETFOREGROUND = 0x00010000
MB_TOPMOST = 0x00040000
CREATE_NO_WINDOW = 0x08000000
ERROR_ALREADY_EXISTS = 183

_log_lock = threading.Lock()
_mutex_handle = None
_proc: subprocess.Popen | None = None
_hwnd = None
_shutting_down = False
_log_dir: Path | None = None
_user32 = None
_kernel32 = None


def _data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Local"
    return root / "GovClaimStudio"


def _log_path() -> Path:
    global _log_dir
    _log_dir = _data_dir() / "logs"
    _log_dir.mkdir(parents=True, exist_ok=True)
    path = _log_dir / "launcher.log"
    try:
        if path.is_file() and path.stat().st_size > 1_000_000:
            path.replace(_log_dir / "launcher.log.old")
    except OSError:
        pass
    return path


def log(msg: str) -> None:
    line = f"{_dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [launcher] {msg}"
    with _log_lock:
        try:
            with _log_path().open("a", encoding="utf-8", errors="replace") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
    print(line, flush=True)


def _backend_log() -> Path:
    path = _data_dir() / "logs" / "backend.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _log_tail(path: Path, limit: int = 1800) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-limit:]
    except OSError:
        return "(no diagnostic log available)"


def _msgbox(text: str, caption: str = "GovClaim Studio", style: int = MB_OK | MB_ICONERROR) -> int:
    log(f"dialog: {caption}: {text.splitlines()[0] if text else ''}")
    if os.name == "nt":
        try:
            return int(_user32.MessageBoxW(None, text, caption,
                                           style | MB_SETFOREGROUND | MB_TOPMOST))
        except Exception:
            pass
    print(f"{caption}: {text}", flush=True)
    return IDYES


def _healthy(timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(HEALTH, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            body = json.loads(resp.read().decode("utf-8", "replace"))
            return body.get("status") == "ok"
    except Exception:
        return False


def _acquire_single_instance() -> bool:
    global _mutex_handle
    if os.name != "nt":
        return True
    try:
        _mutex_handle = _kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if _mutex_handle and ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            return False
    except Exception as exc:
        log(f"single-instance mutex check failed: {exc}")
        raise
    return True


def _release_single_instance() -> None:
    global _mutex_handle
    if _mutex_handle and os.name == "nt":
        try:
            _kernel32.ReleaseMutex(_mutex_handle)
            _kernel32.CloseHandle(_mutex_handle)
        except Exception:
            pass
        _mutex_handle = None


def _find_backend() -> Path | None:
    here = Path(getattr(sys, "_MEIPASS", None) or Path(__file__).resolve().parent)
    candidates = [
        here / "GovClaimStudio" / "GovClaimStudio.exe",
        here / "GovClaimStudio.exe",
        Path(sys.executable).resolve().parent / "GovClaimStudio" / "GovClaimStudio.exe",
        Path(sys.executable).resolve().parent / "GovClaimStudio.exe",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _start_backend(backend: Path) -> tuple[subprocess.Popen | None, str]:
    log_file = _backend_log()
    try:
        fh = log_file.open("a", encoding="utf-8", errors="replace")
        fh.write(f"\n--- launcher start {_dt.datetime.now().isoformat()} ---\n")
        fh.flush()
        flags = CREATE_NO_WINDOW if os.name == "nt" else 0
        # The launcher owns browser auto-open; prevent the backend from
        # opening a second tab (frozen server checks this env var).
        env = dict(os.environ)
        env["GOVCLAIM_NO_BROWSER"] = "1"
        proc = subprocess.Popen(
            [str(backend)], stdout=fh, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, creationflags=flags, close_fds=True,
            env=env,
        )
        log(f"started backend PID {proc.pid}: {backend}")
        return proc, ""
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _wait_ready(proc: subprocess.Popen | None) -> tuple[bool, str]:
    deadline = time.time() + READY_TIMEOUT
    while time.time() < deadline:
        if _healthy():
            return True, ""
        if proc is not None and proc.poll() is not None:
            tail = _log_tail(_backend_log())
            return False, (f"The local server stopped during startup "
                           f"(exit code {proc.returncode}).\n\n"
                           f"Details saved in:\n{_log_dir / 'backend.log'}\n\n"
                           f"{tail[-700:]}")
        time.sleep(0.5)
    return False, (f"The local server did not become ready within {READY_TIMEOUT} seconds.\n\n"
                   f"Details saved in:\n{_log_dir / 'backend.log'}\n\n"
                   f"{_log_tail(_backend_log())[-700:]}")


def _open_browser_async() -> None:
    def _go():
        try:
            ok = webbrowser.open(URL + "/")
            log(f"default browser open requested: {bool(ok)}")
            if not ok:
                log(f"browser did not open automatically; URL is {URL}/")
        except Exception as exc:
            log(f"browser open failed: {exc}")
    threading.Thread(target=_go, daemon=True).start()


def _stop_backend(proc: subprocess.Popen | None) -> None:
    global _shutting_down
    if _shutting_down:
        return
    _shutting_down = True
    log("shutdown requested")
    if proc is not None and proc.poll() is None:
        pid = proc.pid
        try:
            proc.terminate()
            proc.wait(timeout=8)
            log(f"backend PID {pid} terminated gracefully")
        except Exception:
            log(f"backend PID {pid} did not exit gracefully; stopping only that PID")
            try:
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
                               timeout=20)
            except Exception as exc:
                log(f"taskkill PID {pid} failed: {exc}")
    # Wait until port 8765 is released (never kill unrelated processes).
    deadline = time.time() + 10
    while time.time() < deadline and _healthy(timeout=0.6):
        time.sleep(0.4)
    pid_file = _data_dir() / PID_NAME
    try:
        if pid_file.is_file():
            pid_file.unlink()
    except OSError:
        pass
    log("shutdown complete; port released")


# ---------------------------------------------------------------------------
# Minimal Win32 status window (no black console, no GUI toolkit dependency)
# ---------------------------------------------------------------------------

def _window(message: str) -> None:
    global _hwnd, _user32
    if os.name != "nt":
        log(message)
        return
    from ctypes import wintypes

    user32 = _user32
    kernel32 = _kernel32

    # LRESULT is LONG_PTR (pointer-width signed); ctypes.wintypes does not
    # define it on Python 3.13, so use c_ssize_t explicitly.
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
        ]

    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR,
                                       wintypes.LPCWSTR, wintypes.DWORD,
                                       ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int,
                                       wintypes.HWND, wintypes.HMENU,
                                       wintypes.HINSTANCE, wintypes.LPVOID]
    user32.GetMessageW.argtypes = [wintypes.LPMSG, wintypes.HWND,
                                   wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [wintypes.LPMSG]
    user32.DispatchMessageW.argtypes = [wintypes.LPMSG]
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                      wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.MessageBoxW.restype = ctypes.c_int
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                    wintypes.WPARAM, wintypes.LPARAM]
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.UpdateWindow.argtypes = [wintypes.HWND]
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]

    def wndproc(hwnd, umsg, wparam, lparam):
        if umsg == WM_COMMAND and (wparam & 0xFFFF) == BUTTON_EXIT:
            if _msgbox("Exit GovClaim Studio?\n\nThe local server will stop and the browser "
                       "page will no longer work. Any unsaved work will be lost.",
                       "Exit GovClaim Studio", MB_YESNO | MB_ICONWARNING) == IDYES:
                _stop_backend(_proc)
                user32.DestroyWindow(hwnd)
            return 0
        if umsg == WM_APP_SILENT_EXIT:
            log("silent exit requested by backend watcher")
            _stop_backend(_proc)
            user32.DestroyWindow(hwnd)
            return 0
        if umsg == WM_APP_BACKEND_DIED:
            _msgbox("GovClaim Studio stopped unexpectedly.\n\n"
                    f"Details saved in:\n{_log_dir / 'backend.log'}\n\n"
                    f"{_log_tail(_backend_log())[-900:]}",
                    "GovClaim Studio — Error", MB_OK | MB_ICONERROR)
            _stop_backend(_proc)
            user32.DestroyWindow(hwnd)
            return 0
        if umsg == WM_CLOSE:
            if _msgbox("Close GovClaim Studio?\n\nThis stops the local server.",
                       "Exit GovClaim Studio", MB_YESNO | MB_ICONWARNING) == IDYES:
                _stop_backend(_proc)
                user32.DestroyWindow(hwnd)
            return 0
        if umsg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, umsg, wparam, lparam)

    callback = WNDPROC(wndproc)  # keep alive
    wc = WNDCLASSW()
    wc.style = 0
    wc.lpfnWndProc = callback
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.hbrBackground = ctypes.c_void_p(6)  # COLOR_BTNFACE + 1
    wc.lpszClassName = "GovClaimStudioStatusWindow"
    user32.RegisterClassW(ctypes.byref(wc))

    sw = user32.GetSystemMetrics(0)  # SM_CXSCREEN
    sh = user32.GetSystemMetrics(1)  # SM_CYSCREEN
    w, h = 440, 175
    x, y = (sw - w) // 2, (sh - h) // 2
    WS_OVERLAPPEDWINDOW = 0x00CF0000
    hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "GovClaim Studio — Running",
                                  WS_OVERLAPPEDWINDOW, x, y, w, h,
                                  None, None, wc.hInstance, None)
    if not hwnd:
        raise ctypes.WinError(ctypes.get_last_error())
    _hwnd = hwnd

    class RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                    ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    rc = RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rc))
    WS_VISIBLE_CHILD = 0x10000000 | 0x40000000
    SS_LEFT = 0x0000
    BS_PUSHBUTTON = 0x0000
    label = user32.CreateWindowExW(0, "STATIC", message,
                                   WS_VISIBLE_CHILD | SS_LEFT,
                                   18, 18, rc.right - 36, 65,
                                   hwnd, None, wc.hInstance, None)
    btn = user32.CreateWindowExW(0, "BUTTON", "Exit GovClaim Studio",
                                 WS_VISIBLE_CHILD | BS_PUSHBUTTON,
                                 (rc.right - 190) // 2, 95, 190, 38,
                                 hwnd, ctypes.c_void_p(BUTTON_EXIT),
                                 wc.hInstance, None)
    user32.ShowWindow(hwnd, 1)
    user32.UpdateWindow(hwnd)

    # Watch backend from a background thread; notify main UI if it dies.
    def _watch():
        while not _shutting_down:
            if _proc is not None and _proc.poll() is not None:
                # STOP_GOVCLAIM_STUDIO.bat removes the PID file before
                # stopping the backend — treat that as an intentional stop,
                # not a crash (no error dialog).
                intentional = not (_data_dir() / PID_NAME).is_file()
                log(f"backend exited (code {_proc.returncode}); intentional={intentional}")
                if hwnd:
                    user32.PostMessageW(
                        hwnd,
                        WM_APP_SILENT_EXIT if intentional else WM_APP_BACKEND_DIED,
                        0, 0)
                return
            time.sleep(1.0)

    threading.Thread(target=_watch, daemon=True).start()

    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    _hwnd = None


def main() -> int:
    global _user32, _kernel32, _proc
    started = False
    log("launcher starting")
    if os.name == "nt":
        from ctypes import wintypes
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _kernel32.CreateMutexW.restype = wintypes.HANDLE
        _kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        _kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR,
                                        wintypes.LPCWSTR, wintypes.UINT]
        _user32.MessageBoxW.restype = ctypes.c_int
        _user32.FindWindowW.restype = wintypes.HWND
        _user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        if not _acquire_single_instance():
            log("duplicate launcher refused by single-instance mutex; focusing running app")
            try:
                hwnd_existing = _user32.FindWindowW(None, "GovClaim Studio — Running")
                if hwnd_existing:
                    _user32.ShowWindow(hwnd_existing, 9)  # SW_RESTORE
                    _user32.SetForegroundWindow(hwnd_existing)
                ok = webbrowser.open(URL + "/")
                log(f"duplicate launch reopened browser: {bool(ok)}")
            except Exception as exc:
                log(f"duplicate launch focus/browser error: {type(exc).__name__}: {exc}")
            return 0

    try:
        if _healthy(timeout=1.0):
            log("backend already healthy — opening browser without starting a duplicate")
            _open_browser_async()
            _msgbox("GovClaim Studio is already running and opening in your browser.",
                    "GovClaim Studio", MB_OK | MB_ICONINFORMATION)
            return 0

        backend = _find_backend()
        if backend is None:
            error = ("GovClaim Studio could not find its application engine.\n\n"
                     "Extract the FULL portable ZIP into one folder and double-click "
                     "'GovClaim Studio.exe' there.\n\n"
                     f"Details saved in:\n{_log_dir / 'launcher.log'}")
            _msgbox(error, "GovClaim Studio — Cannot Start")
            return 1

        _proc, start_err = _start_backend(backend)
        started = _proc is not None
        if _proc is None:
            _msgbox(f"GovClaim Studio could not start its local server.\n\n{start_err}\n\n"
                    f"Details saved in:\n{_log_dir / 'launcher.log'}",
                    "GovClaim Studio — Cannot Start")
            return 1

        ready, err = _wait_ready(_proc)
        if not ready:
            _msgbox("GovClaim Studio could not start.\n\n" + err,
                    "GovClaim Studio — Cannot Start")
            _stop_backend(_proc)
            return 1

        log("backend ready; opening browser and showing status window")
        _open_browser_async()
        _window("GovClaim Studio is running.\n\n"
                f"Open in your browser: {URL}/\n"
                "This computer only (127.0.0.1).\n\n"
                "Use 'Exit GovClaim Studio' below to stop the application cleanly.")
        return 0
    except Exception as exc:
        log(f"unexpected launcher error: {type(exc).__name__}: {exc}")
        _msgbox(f"GovClaim Studio could not start.\n\n{type(exc).__name__}: {exc}\n\n"
                f"Details saved in:\n{_log_dir / 'launcher.log'}",
                "GovClaim Studio — Cannot Start")
        _stop_backend(_proc)
        return 1
    finally:
        if started:
            _stop_backend(_proc)
        _release_single_instance()


if __name__ == "__main__":
    raise SystemExit(main())
