



from __future__ import annotations

import os
import platform
import sys

GB = 1024 ** 3


def _cpu() -> str:
    name = ""
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                name = str(winreg.QueryValueEx(k, "ProcessorNameString")[0])
        elif sys.platform == "darwin":
            import ctypes
            lib, buf, n = ctypes.CDLL(None), ctypes.create_string_buffer(256), ctypes.c_size_t(256)
            if lib.sysctlbyname(b"machdep.cpu.brand_string", buf, ctypes.byref(n), None, 0) == 0:
                name = buf.value.decode("utf8", "replace")
        else:
            with open("/proc/cpuinfo", encoding="utf8", errors="replace") as f:
                name = next((ln.split(":", 1)[1] for ln in f if ln.startswith("model name")), "")
    except Exception:
        pass
    return " ".join(name.split()) or platform.machine()


def _memory() -> tuple[float, float | None] | None:

    try:
        if sys.platform == "win32":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + \
                           [(n, ctypes.c_ulonglong) for n in ("total", "free", "page", "page_free", "virt", "virt_free", "ext")]
            s = Status()
            s.length = ctypes.sizeof(s)
            return (s.total / GB, s.free / GB) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else None
        page = os.sysconf("SC_PAGE_SIZE")
        free = None if sys.platform == "darwin" else os.sysconf("SC_AVPHYS_PAGES") * page / GB
        return os.sysconf("SC_PHYS_PAGES") * page / GB, free
    except Exception:
        return None


def _graphics() -> list[str]:


    if sys.platform != "win32":
        return []
    out: list[str] = []
    try:
        import ctypes
        import winreg

        class Device(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("name", ctypes.c_wchar * 32), ("text", ctypes.c_wchar * 128),
                        ("flags", ctypes.c_ulong), ("id", ctypes.c_wchar * 128), ("key", ctypes.c_wchar * 128)]
        seen, i = set(), 0
        while i < 64:
            d = Device()
            d.cb = ctypes.sizeof(d)
            if not ctypes.windll.user32.EnumDisplayDevicesW(None, i, ctypes.byref(d), 0):
                break
            i += 1
            name = " ".join(d.text.split())
            if not name or name in seen or d.flags & 0x8:
                continue
            seen.add(name)
            size = 0
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, d.key.split("Machine\\", 1)[-1]) as k:
                    size = int(winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0])
            except (OSError, ValueError, TypeError):
                pass
            out.append(name + (f" ({size / GB:.0f} GB)" if size >= GB else ""))
    except Exception:
        pass
    return out


def lines() -> list[str]:
    out = [f"processor: {_cpu()} ({os.cpu_count() or '?'} threads)"]
    m = _memory()
    if m:
        out.append(f"memory: {m[0]:.0f} GB" + (f" ({m[1]:.1f} GB free now)" if m[1] is not None else ""))
    g = _graphics()
    if g:
        out.append("graphics: " + ", ".join(g))
    return out
