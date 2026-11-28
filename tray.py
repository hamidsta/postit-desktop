"""Icone dans la zone de notification de Windows (pres de l'horloge).

Implementation en ``ctypes`` pur (``Shell_NotifyIconW``), sans dependance.
Les messages de l'icone arrivent sur une fenetre cachee creee dans le meme
thread que tkinter : la boucle d'evenements de Tk les distribue.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

WM_TRAY = 0x8000 + 1  # WM_APP + 1
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
NIM_ADD, NIM_DELETE = 0, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HANDLE),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wintypes.HANDLE),
    ]


class TrayIcon:
    """An icon in the Windows notification area.

    Parameters
    ----------
    icon_path : Path
        ``.ico`` file to show; the default application icon is used if it
        cannot be loaded.
    tooltip : str
        Text shown when hovering the icon (max 127 characters).
    on_left : callable
        Called (no arguments) on a left click. It runs inside a Win32 window
        procedure: it must not call tkinter, only record the click.
    on_right : callable
        Called (no arguments) on a right click.

    Raises
    ------
    OSError
        If the hidden window or the icon cannot be created.

    Examples
    --------
    >>> icon = TrayIcon(Path("postit.ico"), "Post-it", show, menu)  # doctest: +SKIP
    >>> icon.remove()  # doctest: +SKIP
    """

    def __init__(
        self,
        icon_path: Path,
        tooltip: str,
        on_left: Callable[[], None],
        on_right: Callable[[], None],
    ) -> None:
        self._on_left, self._on_right = on_left, on_right
        self._user32 = u = ctypes.WinDLL("user32", use_last_error=True)
        self._shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u.DefWindowProcW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        u.DefWindowProcW.restype = LRESULT
        u.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HANDLE,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        u.CreateWindowExW.restype = wintypes.HWND
        u.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        u.LoadImageW.restype = wintypes.HANDLE
        u.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPVOID]
        u.LoadIconW.restype = wintypes.HANDLE
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
        u.RegisterClassW.restype = wintypes.ATOM
        u.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        u.RegisterWindowMessageW.restype = wintypes.UINT
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        self._shell32.Shell_NotifyIconW.argtypes = [
            wintypes.DWORD,
            ctypes.POINTER(_NOTIFYICONDATAW),
        ]
        self._shell32.Shell_NotifyIconW.restype = wintypes.BOOL

        self._taskbar_created = u.RegisterWindowMessageW("TaskbarCreated")
        self._proc = WNDPROC(self._wndproc)  # garder une reference vivante
        hinst = kernel32.GetModuleHandleW(None)
        cls = _WNDCLASSW()
        cls.lpfnWndProc = self._proc
        cls.hInstance = hinst
        cls.lpszClassName = f"PostItTray{id(self)}"
        if not u.RegisterClassW(ctypes.byref(cls)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = u.CreateWindowExW(
            0, cls.lpszClassName, "Post-it", 0, 0, 0, 0, 0, None, None, hinst, None
        )
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())

        hicon = u.LoadImageW(None, str(icon_path), 1, 0, 0, 0x10 | 0x40)
        if not hicon:
            hicon = u.LoadIconW(None, 32512)  # IDI_APPLICATION
        self._data = data = _NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        data.hWnd = self.hwnd
        data.uID = 1
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        data.uCallbackMessage = WM_TRAY
        data.hIcon = hicon
        data.szTip = tooltip[:127]
        self.visible = False
        self._add()
        if not self.visible:
            u.DestroyWindow(self.hwnd)
            raise OSError("Shell_NotifyIconW(NIM_ADD) a echoue")

    def _add(self) -> None:
        self.visible = bool(
            self._shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._data))
        )

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        try:
            if msg == WM_TRAY:
                if lparam == WM_LBUTTONUP:
                    self._on_left()
                elif lparam == WM_RBUTTONUP:
                    self._user32.SetForegroundWindow(hwnd)
                    self._on_right()
                return 0
            if msg == self._taskbar_created:  # l'Explorateur a redemarre
                self._add()
                return 0
        except Exception:  # ne jamais laisser une exception remonter dans Win32
            logger.exception("erreur dans l'icone de notification")
        return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def remove(self) -> None:
        """Remove the icon and destroy its hidden window (idempotent)."""
        if self.hwnd:
            self._shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._data))
            self._user32.DestroyWindow(self.hwnd)
            self.hwnd = None
            self.visible = False
