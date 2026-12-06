"""Diagnóstico de Cajas de Escritorio: guarda el resultado en %APPDATA%\\CajasEscritorio\\diagnostico.txt"""
import ctypes
import json
import os
import sys
import traceback
from pathlib import Path

out_dir = Path(os.environ["APPDATA"]) / "CajasEscritorio"
lines = []


def log(*a):
    lines.append(" ".join(str(x) for x in a))


try:
    log("python:", sys.executable)
    log("version:", sys.version)
    log("cwd:", os.getcwd())
    log("es admin:", bool(ctypes.windll.shell32.IsUserAnAdmin()))
    sys.path.insert(0, str(Path(__file__).resolve().parent))

    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import QFileInfo
    from PySide6.QtWidgets import QApplication, QFileIconProvider
    log("PySide6:", pyside_version)
    app = QApplication([])

    hr = ctypes.windll.ole32.CoInitializeEx(None, 2)
    log("CoInitializeEx(STA) ->", hex(hr & 0xFFFFFFFF), "(0x0/0x1 ok, 0x80010106 = ya estaba en MTA)")

    import cajas_escritorio as ce

    cfg = json.loads((out_dir / "config.json").read_text(encoding="utf-8"))
    items = [p for b in cfg["boxes"] for p in b["items"]]

    class SHFILEINFOW(ctypes.Structure):
        _fields_ = [("hIcon", ctypes.c_void_p), ("iIcon", ctypes.c_int),
                    ("dwAttributes", ctypes.c_uint32), ("szDisplayName", ctypes.c_wchar * 260),
                    ("szTypeName", ctypes.c_wchar * 80)]
    shgfi = ctypes.windll.shell32.SHGetFileInfoW
    shgfi.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(SHFILEINFOW), ctypes.c_uint, ctypes.c_uint]
    shgfi.restype = ctypes.c_void_p

    for p in items:
        log("\n=== ", p)
        log("existe:", os.path.exists(p), "| atributos:", hex(ctypes.windll.kernel32.GetFileAttributesW(p) & 0xFFFFFFFF))
        sfi = SHFILEINFOW()
        r = shgfi(p, 0, ctypes.byref(sfi), ctypes.sizeof(sfi), 0x4000 | 0x400 | 0x200)  # SYSICONINDEX|TYPENAME|DISPLAYNAME
        log("SHGetFileInfo ->", r, "| iIcon:", sfi.iIcon, "| tipo:", sfi.szTypeName, "| nombre:", sfi.szDisplayName)
        try:
            ic = ce.shell_icon(p, 48)
            log("shell_icon:", "None" if ic is None else f"ok, tamaños {[ (s.width(), s.height()) for s in ic.availableSizes()]}")
        except Exception:
            log("shell_icon EXCEPCIÓN:\n" + traceback.format_exc())
        qic = QFileIconProvider().icon(QFileInfo(p))
        log("QFileIconProvider tamaños:", [(s.width(), s.height()) for s in qic.availableSizes()])

    # prueba de apertura (solo el primero)
    if items:
        se = ctypes.windll.shell32.ShellExecuteW
        se.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
        se.restype = ctypes.c_void_p
        r = se(None, "open", items[0], None, None, 1)
        log("\nShellExecuteW(open) ->", r, "(>32 = ok)")
except Exception:
    log("ERROR:\n" + traceback.format_exc())

out_dir.mkdir(parents=True, exist_ok=True)
(out_dir / "diagnostico.txt").write_text("\n".join(lines), encoding="utf-8")
print("\n".join(lines))
print("\nListo. Guardado en", out_dir / "diagnostico.txt")
input("Enter para cerrar...")
