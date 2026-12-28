"""Windows-only, single-window capture for an explicitly approved task.

PrintWindow is the only capture path. It never falls back to a monitor grab.
Unsupported or unreadable windows fail closed before an image is encoded.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import psutil
from PIL import Image, ImageDraw


PASSWORD_APPS = frozenset({
    "1password.exe", "bitwarden.exe", "keepass.exe", "keepassxc.exe",
    "dashlane.exe", "lastpass.exe", "protonpass.exe", "credentialuibroker.exe",
})
OWN_APPS = frozenset({"sixteen.exe", "julie-ui.exe"})
MAX_WINDOW_PIXELS = 8_000_000
MAX_ELEMENTS = 500


@dataclass(frozen=True)
class WindowBinding:
    hwnd: int
    pid: int
    process_started: float
    title: str
    app: str

    def display(self) -> dict:
        return {"id": str(self.hwnd), "title": self.title, "app": self.app}


def _apis():
    if os.name != "nt":
        raise RuntimeError("Single-window capture is available on Windows only")
    import win32gui
    import win32process
    return win32gui, win32process


def bind_window(hwnd: int) -> WindowBinding:
    """Bind a visible top-level HWND to its process identity."""
    win32gui, win32process = _apis()
    if not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
        raise ValueError("Window is not visible")
    title = win32gui.GetWindowText(hwnd).strip()
    if not title:
        raise ValueError("Window has no title")
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    if right <= left or bottom <= top or (right - left) * (bottom - top) > MAX_WINDOW_PIXELS:
        raise ValueError("Window size is unsupported")
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    if pid == os.getpid():
        raise ValueError("Sixteen cannot capture its own window")
    process = psutil.Process(pid)
    app = process.name()
    if app.lower() in PASSWORD_APPS | OWN_APPS:
        raise ValueError("Password-manager windows cannot be shared")
    return WindowBinding(hwnd, pid, process.create_time(), title, app)


def list_windows() -> list[WindowBinding]:
    """List shareable candidates for the user's explicit selection."""
    win32gui, _ = _apis()
    found: list[WindowBinding] = []

    def collect(hwnd, _):
        try:
            found.append(bind_window(hwnd))
        except (ValueError, OSError, psutil.Error):
            pass

    win32gui.EnumWindows(collect, None)
    return found[:50]


def _secure_rects(binding: WindowBinding, origin: tuple[int, int]) -> list[tuple[int, int, int, int]]:
    """Read UIA before upload; an unreadable tree is an error, not permission."""
    import uiautomation as auto
    import pythoncom

    pythoncom.CoInitialize()
    try:
        root = auto.ControlFromHandle(binding.hwnd)
        if root is None:
            raise RuntimeError("Window accessibility tree is unavailable")
        queue = [root]
        rects = []
        seen = 0
        while queue:
            control = queue.pop(0)
            seen += 1
            if seen > MAX_ELEMENTS:
                raise RuntimeError("Window accessibility tree is too large to verify")
            # Reading IsPassword can fail for custom controls. Refuse the
            # frame instead of assuming a field contains no secret.
            is_password = bool(control.IsPassword)
            if is_password:
                box = control.BoundingRectangle
                if box is None:
                    raise RuntimeError("Password field has no bounds")
                rects.append((box.left - origin[0], box.top - origin[1],
                              box.right - origin[0], box.bottom - origin[1]))
                continue  # Never inspect values or descendants of a secure field.
            queue.extend(control.GetChildren() or [])
        return rects
    finally:
        pythoncom.CoUninitialize()


def capture_window(binding: WindowBinding) -> Image.Image:
    """Return a masked image of exactly the bound HWND or raise an error."""
    win32gui, _ = _apis()
    import ctypes
    import win32ui

    current = bind_window(binding.hwnd)
    if (current.pid, current.process_started, current.title) != (
        binding.pid, binding.process_started, binding.title
    ):
        raise RuntimeError("Selected window changed or closed")
    left, top, right, bottom = win32gui.GetWindowRect(binding.hwnd)
    width, height = right - left, bottom - top
    rects = _secure_rects(binding, (left, top))
    source_hdc = win32gui.GetWindowDC(binding.hwnd)
    if not source_hdc:
        raise RuntimeError("Could not capture selected window")
    source = win32ui.CreateDCFromHandle(source_hdc)
    target = source.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    try:
        bitmap.CreateCompatibleBitmap(source, width, height)
        target.SelectObject(bitmap)
        if ctypes.windll.user32.PrintWindow(binding.hwnd, target.GetSafeHdc(), 2) != 1:
            raise RuntimeError("Selected window does not support private capture")
        image = Image.frombuffer("RGB", (width, height), bitmap.GetBitmapBits(True), "raw", "BGRX", 0, 1).copy()
        if image.getbbox() is None:
            raise RuntimeError("Selected window returned an empty frame")
    finally:
        win32gui.DeleteObject(bitmap.GetHandle())
        target.DeleteDC()
        source.DeleteDC()
        win32gui.ReleaseDC(binding.hwnd, source_hdc)
    draw = ImageDraw.Draw(image)
    for rect in rects:
        draw.rectangle(rect, fill="black")
    # Recheck process identity and window presence after capture.
    if bind_window(binding.hwnd) != binding:
        raise RuntimeError("Selected window changed during capture")
    return image
