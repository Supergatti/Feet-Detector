"""Native Windows HiDPI folder picker (IFileOpenDialog) with guaranteed foreground activation."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
import threading

_ACTIVE_LOCK = threading.Lock()
_ACTIVE_OWNER_HWND: int | None = None


def enable_hidpi() -> None:
    """Enable Per-Monitor V2 HiDPI awareness so native dialogs render crisp on 125%-200%+ displays."""
    if sys.platform != "win32":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (DPI_AWARENESS_CONTEXT)-4
    for fn_name in ("SetProcessDpiAwarenessContext", "SetThreadDpiAwarenessContext"):
        fn = getattr(user32, fn_name, None)
        if fn is not None:
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_void_p if "Thread" in fn_name else wintypes.BOOL
            try:
                fn(ctypes.c_void_p(-4))
            except Exception:
                pass
    try:
        ctypes.WinDLL("shcore", use_last_error=True).SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


enable_hidpi()


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    def __init__(self, text: str) -> None:
        super().__init__()
        ole32 = ctypes.WinDLL("ole32")
        ole32.CLSIDFromString.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_GUID)]
        ole32.CLSIDFromString.restype = ctypes.c_long
        ole32.CLSIDFromString(text, ctypes.byref(self))


def focus_active_picker() -> bool:
    """If a folder picker is already open, bring its popup window to the foreground."""
    if sys.platform != "win32":
        return False
    with _ACTIVE_LOCK:
        owner = _ACTIVE_OWNER_HWND
    if not owner:
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    if not user32.IsWindow(owner):
        return False
    user32.GetLastActivePopup.argtypes = [wintypes.HWND]
    user32.GetLastActivePopup.restype = wintypes.HWND
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
    ]
    user32.SetWindowPos.restype = wintypes.BOOL

    target = user32.GetLastActivePopup(owner) or owner
    user32.ShowWindow(target, 9)  # SW_RESTORE
    # HWND_TOPMOST = -1, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW = 0x0043
    user32.SetWindowPos(target, wintypes.HWND(-1), 0, 0, 0, 0, 0x0043)
    user32.BringWindowToTop(target)
    user32.SetForegroundWindow(target)
    return True


def _create_topmost_owner() -> int:
    """Create a 1x1 transparent topmost owner HWND on the active browser monitor and focus it."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
    user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    cx, cy = 320, 240
    fg = user32.GetForegroundWindow()
    rc = wintypes.RECT()
    if fg and user32.GetWindowRect(fg, ctypes.byref(rc)):
        cx = (rc.left + rc.right) // 2
        cy = (rc.top + rc.bottom) // 2

    # WS_EX_TOPMOST (0x8) | WS_EX_TOOLWINDOW (0x80) | WS_EX_LAYERED (0x80000), WS_POPUP (0x80000000)
    hwnd = user32.CreateWindowExW(
        0x00080088, "STATIC", "FeetDetectorFolderOwner", 0x80000000,
        cx, cy, 1, 1, None, None, None, None,
    )
    if not hwnd:
        return 0
    user32.SetLayeredWindowAttributes(hwnd, 0, 1, 0x2)  # LWA_ALPHA = 2
    user32.ShowWindow(hwnd, 5)  # SW_SHOW

    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = False
    if fg_tid and fg_tid != cur_tid:
        attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(cur_tid, fg_tid, False)
    return int(hwnd)


def _destroy_owner(hwnd: int) -> None:
    if not hwnd:
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.DestroyWindow(wintypes.HWND(hwnd))


def _select_com_sta(initial: Path, title: str, dry_run: bool = False) -> str:
    """Open modern Windows Explorer IFileOpenDialog (FOS_PICKFOLDERS) on the current STA thread."""
    global _ACTIVE_OWNER_HWND
    enable_hidpi()
    ole32 = ctypes.WinDLL("ole32")
    shell32 = ctypes.WinDLL("shell32")

    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID), ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    shell32.SHCreateItemFromParsingName.argtypes = [
        wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p),
    ]
    shell32.SHCreateItemFromParsingName.restype = ctypes.c_long

    clsid_dialog = _GUID("{DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7}")
    iid_dialog = _GUID("{d57c7288-d4ad-4768-be02-9d969532d960}")
    iid_shell_item = _GUID("{43826d1e-e718-42ee-bc55-a1e261c37bfe}")

    hr_init = ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
    need_uninit = hr_init in (0, 1)  # S_OK or S_FALSE
    dlg = ctypes.c_void_p()
    owner_hwnd = 0
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid_dialog), None, 1, ctypes.byref(iid_dialog), ctypes.byref(dlg),
        )
        if hr < 0 or not dlg.value:
            raise OSError(f"CoCreateInstance failed: {hr:#x}")

        vtbl = ctypes.cast(ctypes.cast(dlg, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        Release = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtbl[2])
        Show = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.HWND)(vtbl[3])
        SetOptions = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.DWORD)(vtbl[9])
        GetOptions = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD))(vtbl[10])
        SetFolder = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(vtbl[12])
        SetTitle = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)(vtbl[17])
        SetOkButtonLabel = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)(vtbl[18])
        GetResult = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(vtbl[20])

        try:
            opts = wintypes.DWORD()
            GetOptions(dlg, ctypes.byref(opts))
            # FOS_PICKFOLDERS (0x20) | FOS_FORCEFILESYSTEM (0x40) | FOS_PATHMUSTEXIST (0x800) | FOS_NOCHANGEDIR (0x8)
            SetOptions(dlg, opts.value | 0x20 | 0x40 | 0x800 | 0x8)
            SetTitle(dlg, title)
            SetOkButtonLabel(dlg, "选择此文件夹")

            start_dir = initial if initial.is_dir() else Path.home()
            folder_item = ctypes.c_void_p()
            if shell32.SHCreateItemFromParsingName(
                str(start_dir), None, ctypes.byref(iid_shell_item), ctypes.byref(folder_item)
            ) == 0 and folder_item.value:
                try:
                    SetFolder(dlg, folder_item)
                finally:
                    f_vtbl = ctypes.cast(
                        ctypes.cast(folder_item, ctypes.POINTER(ctypes.c_void_p))[0],
                        ctypes.POINTER(ctypes.c_void_p),
                    )
                    ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(f_vtbl[2])(folder_item)

            owner_hwnd = _create_topmost_owner()
            with _ACTIVE_LOCK:
                _ACTIVE_OWNER_HWND = owner_hwnd

            if dry_run:
                return str(start_dir)

            # Use non-raising WinDLL view for Show() because user cancellation returns HRESULT 0x800704C7 (< 0)
            hr_show = Show(dlg, wintypes.HWND(owner_hwnd))
            if hr_show != 0:
                return ""

            res_item = ctypes.c_void_p()
            if GetResult(dlg, ctypes.byref(res_item)) != 0 or not res_item.value:
                return ""
            r_vtbl = ctypes.cast(
                ctypes.cast(res_item, ctypes.POINTER(ctypes.c_void_p))[0],
                ctypes.POINTER(ctypes.c_void_p),
            )
            GetDisplayName = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)
            )(r_vtbl[5])
            ReleaseItem = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(r_vtbl[2])
            try:
                name_ptr = ctypes.c_void_p()
                # SIGDN_FILESYSPATH = 0x80058000
                if GetDisplayName(res_item, 0x80058000, ctypes.byref(name_ptr)) == 0 and name_ptr.value:
                    try:
                        return ctypes.wstring_at(name_ptr.value)
                    finally:
                        ole32.CoTaskMemFree(name_ptr)
                return ""
            finally:
                ReleaseItem(res_item)
        finally:
            Release(dlg)
    finally:
        with _ACTIVE_LOCK:
            if _ACTIVE_OWNER_HWND == owner_hwnd:
                _ACTIVE_OWNER_HWND = None
        _destroy_owner(owner_hwnd)
        if need_uninit:
            ole32.CoUninitialize()


def select(initial: Path, title: str = "选择图库目录", dry_run: bool = False) -> str:
    """Open native HiDPI folder picker in a dedicated STA thread (fast, crisp, topmost)."""
    if sys.platform != "win32":
        import tkinter as tk
        from tkinter import filedialog
        window = tk.Tk()
        window.withdraw()
        window.attributes("-topmost", True)
        try:
            return filedialog.askdirectory(
                parent=window,
                title=title,
                initialdir=str(initial if initial.is_dir() else Path.home()),
                mustexist=True,
            ) or ""
        finally:
            window.destroy()

    box: list[str] = [""]
    err: list[BaseException] = []

    def _worker() -> None:
        try:
            box[0] = _select_com_sta(initial, title=title, dry_run=dry_run)
        except BaseException as exc:
            err.append(exc)

    t = threading.Thread(target=_worker, name="win32-folder-picker", daemon=True)
    t.start()
    t.join()
    if err:
        raise err[0]
    return box[0]


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        out = select(Path.cwd(), dry_run=True)
        print("SELF_TEST_OK:", out)
    else:
        arg = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home()
        sys.stdout.buffer.write((select(arg) or "").encode("utf-8"))
