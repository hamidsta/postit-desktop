"""Ombre portee floue sous le post-it.

tkinter ne sait pas dessiner de pixels semi-transparents sur le bureau.
L'ombre est donc une seconde fenetre Win32, placee juste derriere le
post-it, dont l'image a une transparence par pixel
(``UpdateLayeredWindow``). Elle laisse passer les clics. ``ctypes`` pur.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes

logger = logging.getLogger(__name__)

_H = ctypes.c_void_p  # tous les handles Win32


def shadow_pixels(width: int, height: int, radius: int, opacity: float) -> bytes:
    """Render a soft black rectangle shadow as premultiplied BGRA pixels.

    The alpha fades from ``opacity`` in the middle to 0 at the edges over
    ``2 * radius`` pixels (smoothstep), which also rounds the corners.

    Parameters
    ----------
    width, height : int
        Image size in pixels (both >= 1).
    radius : int
        Blur radius in pixels (>= 1).
    opacity : float
        Alpha of the darkest part, between 0 and 1.

    Returns
    -------
    bytes
        ``width * height * 4`` bytes, rows top to bottom, each pixel
        ``(0, 0, 0, alpha)``.

    Raises
    ------
    ValueError
        If a size or the radius is below 1, or opacity is outside [0, 1].

    Examples
    --------
    >>> px = shadow_pixels(40, 40, 5, 0.5)
    >>> len(px), px[3] < 5, px[(20 * 40 + 20) * 4 + 3]
    (6400, True, 128)
    """
    if width < 1 or height < 1 or radius < 1:
        raise ValueError(f"taille ou rayon invalide : {width}x{height}, r={radius}")
    if not 0.0 <= opacity <= 1.0:
        raise ValueError(f"opacite hors de [0, 1] : {opacity}")

    def falloff(n: int) -> list[float]:
        out = []
        for i in range(n):
            t = min(1.0, (min(i, n - 1 - i) + 0.5) / (2 * radius))
            out.append(t * t * (3 - 2 * t))
        return out

    fx, fy = falloff(width), falloff(height)
    peak = opacity * 255
    cache: dict[float, bytes] = {}
    rows = []
    for f in fy:
        row = cache.get(f)
        if row is None:
            buf = bytearray(width * 4)
            buf[3::4] = bytes(round(peak * f * v) for v in fx)
            row = cache[f] = bytes(buf)
        rows.append(row)
    return b"".join(rows)


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class Shadow:
    """A click-through, per-pixel-alpha shadow window kept behind an owner.

    Parameters
    ----------
    radius : int
        Blur radius in pixels; the shadow extends this far past the rect.
    offset : tuple of int
        ``(dx, dy)`` shift of the shadow relative to the rect, in pixels.
    opacity : float
        Alpha of the darkest part, between 0 and 1.

    Raises
    ------
    OSError
        If the shadow window cannot be created.

    Examples
    --------
    >>> shadow = Shadow(16, (2, 7), 0.4)  # doctest: +SKIP
    >>> shadow.place(owner_hwnd, 100, 100, 300, 300)  # doctest: +SKIP
    >>> shadow.destroy()  # doctest: +SKIP
    """

    def __init__(self, radius: int, offset: tuple[int, int], opacity: float) -> None:
        self.radius, self.offset, self.opacity = radius, offset, opacity
        self._size: tuple[int, int] | None = None
        self._u = u = ctypes.WinDLL("user32", use_last_error=True)
        self._g = g = ctypes.WinDLL("gdi32", use_last_error=True)
        u.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            _H,
            _H,
            _H,
            _H,
        ]
        u.CreateWindowExW.restype = _H
        u.GetDC.argtypes, u.GetDC.restype = [_H], _H
        u.ReleaseDC.argtypes = [_H, _H]
        u.DestroyWindow.argtypes = [_H]
        u.ShowWindow.argtypes = [_H, ctypes.c_int]
        u.SetWindowPos.argtypes = [_H, _H] + [ctypes.c_int] * 4 + [wintypes.UINT]
        u.UpdateLayeredWindow.argtypes = [
            _H,
            _H,
            ctypes.POINTER(wintypes.POINT),
            ctypes.POINTER(wintypes.SIZE),
            _H,
            ctypes.POINTER(wintypes.POINT),
            wintypes.DWORD,
            ctypes.POINTER(_BLENDFUNCTION),
            wintypes.DWORD,
        ]
        u.UpdateLayeredWindow.restype = wintypes.BOOL
        g.CreateCompatibleDC.argtypes, g.CreateCompatibleDC.restype = [_H], _H
        g.CreateDIBSection.argtypes = [
            _H,
            ctypes.POINTER(_BITMAPINFOHEADER),
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p),
            _H,
            wintypes.DWORD,
        ]
        g.CreateDIBSection.restype = _H
        g.SelectObject.argtypes, g.SelectObject.restype = [_H, _H], _H
        g.DeleteObject.argtypes = [_H]
        g.DeleteDC.argtypes = [_H]

        # WS_POPUP ; LAYERED | TRANSPARENT (clics) | TOOLWINDOW | NOACTIVATE
        ex_style = 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000
        self.hwnd = u.CreateWindowExW(
            ex_style, "Static", "", 0x80000000, 0, 0, 1, 1, None, None, None, None
        )
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())

    def _paint(self, width: int, height: int) -> None:
        u, g = self._u, self._g
        header = _BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        header.biWidth, header.biHeight = width, -height  # haut vers bas
        header.biPlanes, header.biBitCount = 1, 32
        bits = ctypes.c_void_p()
        screen = u.GetDC(None)
        mem = g.CreateCompatibleDC(screen)
        bitmap = g.CreateDIBSection(
            mem, ctypes.byref(header), 0, ctypes.byref(bits), None, 0
        )
        try:
            if not bitmap or not bits:
                raise ctypes.WinError(ctypes.get_last_error())
            pixels = shadow_pixels(width, height, self.radius, self.opacity)
            ctypes.memmove(bits, pixels, len(pixels))
            old = g.SelectObject(mem, bitmap)
            blend = _BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, AC_SRC_ALPHA
            ok = u.UpdateLayeredWindow(
                self.hwnd,
                screen,
                None,
                ctypes.byref(wintypes.SIZE(width, height)),
                mem,
                ctypes.byref(wintypes.POINT(0, 0)),
                0,
                ctypes.byref(blend),
                2,  # ULW_ALPHA
            )
            g.SelectObject(mem, old)
            if not ok:
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            if bitmap:
                g.DeleteObject(bitmap)
            g.DeleteDC(mem)
            u.ReleaseDC(None, screen)

    def place(self, owner: int, x: int, y: int, width: int, height: int) -> None:
        """Show the shadow under the rect ``(x, y, width, height)``.

        Parameters
        ----------
        owner : int
            Window handle the shadow must stay directly behind.
        x, y, width, height : int
            Screen rectangle (pixels) of the object casting the shadow.
        """
        if not self.hwnd or width < 1 or height < 1:
            return
        r = self.radius
        size = (width + 2 * r, height + 2 * r)
        if size != self._size:
            self._paint(*size)
            self._size = size
        # SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW
        self._u.SetWindowPos(
            self.hwnd,
            owner,
            x - r + self.offset[0],
            y - r + self.offset[1],
            0,
            0,
            0x0001 | 0x0010 | 0x0040,
        )

    def hide(self) -> None:
        """Hide the shadow (it reappears on the next :meth:`place`)."""
        if self.hwnd:
            self._u.ShowWindow(self.hwnd, 0)

    def destroy(self) -> None:
        """Destroy the shadow window (idempotent)."""
        if self.hwnd:
            self._u.DestroyWindow(self.hwnd)
            self.hwnd = None
