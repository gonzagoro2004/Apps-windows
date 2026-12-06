"""
Cajas de Escritorio
-------------------
Cajas personalizables para el escritorio de Windows (estilo Fences / iTop Easy Desktop),
pero SIN agrupado automático: vos decidís qué va en cada caja.

- Arrastrá archivos, carpetas o accesos directos desde el escritorio o el Explorador a una caja.
- Doble clic en un elemento: lo abre.  Doble clic en el título: contrae / expande la caja.
- Arrastrá el título para mover la caja. Si la soltás cerca de un borde de la pantalla
  (arriba, abajo, izquierda o derecha) se ancla a ese borde.
- Arrastrá los bordes de la caja para cambiarle el tamaño.
- Clic derecho en el título o en una zona vacía: menú de la caja (personalizar, anclar, etc.).
- Ícono junto al reloj: crear cajas, mostrar/ocultar, iniciar con Windows, salir.

Requisitos:  Python 3.9+  y  pip install PySide6
Configuración guardada en: %APPDATA%\\CajasEscritorio\\config.json
"""

import ctypes
import json
import struct
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import traceback


def _fatal(msg: str):
    """Muestra un error aunque no haya consola (pythonw) ni Qt disponible, y lo guarda en un log."""
    try:
        d = Path(os.environ.get("APPDATA", str(Path.home()))) / "CajasEscritorio"
        d.mkdir(parents=True, exist_ok=True)
        (d / "error.log").write_text(msg, encoding="utf-8")
    except OSError:
        pass
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, msg[-1500:], "Cajas de Escritorio - Error", 0x10)
    else:
        print(msg, file=sys.stderr)


try:
    import PySide6  # noqa: F401
except ImportError:
    _fatal("Falta la librería PySide6.\n\nAbrí una terminal (sin administrador) y ejecutá:\n\n"
           f'"{sys.executable}" -m pip install PySide6')
    sys.exit(1)

from PySide6.QtCore import (QEasingCurve, QFileInfo, QLockFile, QMimeData, QPoint,
                            QPropertyAnimation, QRect, QRectF, QSize, QStandardPaths, Qt,
                            QTimer, QUrl)
from PySide6.QtGui import (QAction, QColor, QCursor, QDesktopServices, QDrag,
                           QGuiApplication, QIcon, QImage, QPainter, QPainterPath, QPen,
                           QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QColorDialog,
                               QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QBoxLayout, QFileIconProvider, QFormLayout, QFrame, QInputDialog, QLabel,
                               QLineEdit, QListView, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QPushButton, QSlider, QSpinBox, QSystemTrayIcon,
                               QVBoxLayout, QWidget)

APP_NAME = "Cajas de Escritorio"
CONFIG_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "CajasEscritorio"
CONFIG_FILE = CONFIG_DIR / "config.json"
CONFIG_VERSION = 2
IS_WIN = sys.platform == "win32"

ROLE_PATH = Qt.ItemDataRole.UserRole
BORDER = 6          # zona (px) del borde que sirve para redimensionar
TITLE_H = 28        # alto de la barra de título
SNAP = 40           # distancia (px) a un borde de pantalla para anclarse
MIN_W, MIN_H = 120, 80
HOVER_TICK_MS = 100   # cada cuánto se revisa la posición del cursor
HOVER_OPEN_MS = 150   # tiempo con el cursor encima antes de abrirse
HOVER_CLOSE_MS = 500  # tiempo con el cursor afuera antes de contraerse
ANIM_MS = 160         # duración de la animación

EDGES = [("none", "Libre (sin anclar)"), ("top", "Arriba"), ("bottom", "Abajo"),
         ("left", "Izquierda"), ("right", "Derecha")]

DEFAULT_BOX = {
    "title": "Nueva caja",
    "x": 200, "y": 200, "w": 340, "h": 220,
    "color": "#1E1E1E",       # fondo
    "text_color": "#FFFFFF",
    "opacity": 70,            # % de opacidad del fondo
    "icon_size": 48,
    "radius": 10,             # redondeo de esquinas
    "edge": "none",           # none / top / bottom / left / right
    "collapsed": False,
    "locked": False,
    "hide_originals": True,   # ocultar del escritorio los archivos que están en la caja
    "auto_collapse": False,   # contraída; se abre sola al pasar el cursor
    "items": [],
}
DEFAULT_SETTINGS = {"pin_to_desktop": True, "visible": True}


# --------------------------------------------------------------------------------------
# Funciones de Windows (ctypes)
# --------------------------------------------------------------------------------------
if IS_WIN:
    import winreg

    _k32 = ctypes.windll.kernel32
    _u32 = ctypes.windll.user32
    _sh32 = ctypes.windll.shell32
    _k32.GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
    _k32.GetFileAttributesW.restype = ctypes.c_uint32
    _k32.SetFileAttributesW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
    _k32.SetFileAttributesW.restype = ctypes.c_int
    _u32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    _u32.FindWindowW.restype = ctypes.c_void_p
    _u32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    _u32.SetWindowLongPtrW.restype = ctypes.c_void_p
    _sh32.SHChangeNotify.argtypes = [ctypes.c_long, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_void_p]
    _sh32.SHChangeNotify.restype = None

FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_NORMAL = 0x80
INVALID_ATTRS = 0xFFFFFFFF
GWLP_HWNDPARENT = -8
SHCNE_UPDATEDIR = 0x00001000
SHCNE_ASSOCCHANGED = 0x08000000
SHCNF_PATHW = 0x0005
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


RECYCLE_BIN = "::{645FF040-5081-101B-9F08-00AA002F954E}"
VIRTUAL_NAMES = {   # por si Windows no devuelve el nombre traducido
    "645FF040-5081-101B-9F08-00AA002F954E": "Papelera de reciclaje",
    "20D04FE0-3AEA-1069-A2D8-08002B30309D": "Este equipo",
    "F02C1A0D-BE21-4350-88B0-7367FC96EF3C": "Red",
    "5399E694-6CE5-4D6C-8FCE-1D8870FDCBA0": "Panel de control",
    "26EE0668-A00A-44D7-9371-BEB064C98683": "Panel de control",
    "59031A47-3F72-44A7-89C5-5595FE6B30EE": "Archivos del usuario",
}
CIDA_FORMAT = "Shell IDList Array"
INTERNAL_MIME = "application/x-cajas-escritorio-paths"


def is_virtual(p: str) -> bool:
    """Elementos especiales del escritorio que no son archivos (Papelera, Este equipo...)."""
    return p.startswith("::{")


def virtual_clsid(p: str) -> str:
    return p[3:-1].upper()


def norm(p: str) -> str:
    if is_virtual(p):
        return p.upper()
    return os.path.normpath(os.path.abspath(p))


def item_exists(p: str) -> bool:
    return is_virtual(p) or os.path.exists(p)


def parse_cida(data: bytes):
    """Lee el formato 'Shell IDList Array' de un arrastre del Explorador y devuelve los
    elementos especiales del escritorio (los que no tienen ruta de archivo)."""
    out = []
    try:
        cidl = struct.unpack_from("<I", data, 0)[0]
        offsets = struct.unpack_from(f"<{cidl + 1}I", data, 4)
        if struct.unpack_from("<H", data, offsets[0])[0] != 0:
            return out                      # la carpeta padre no es el escritorio
        for o in offsets[1:]:
            size = struct.unpack_from("<H", data, o)[0]
            if size >= 20 and data[o + 2] == 0x1F:
                clsid = str(uuid.UUID(bytes_le=bytes(data[o + 4:o + 20]))).upper()
                out.append("::{%s}" % clsid)
    except (struct.error, IndexError, ValueError):
        pass
    return out


def same_path(a: str, b: str) -> bool:
    return os.path.normcase(norm(a)) == os.path.normcase(norm(b))


def desktop_dirs():
    dirs = [QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)]
    public = os.environ.get("PUBLIC")
    if public:
        dirs.append(os.path.join(public, "Desktop"))
    return [d for d in dirs if d]


def is_on_desktop(path: str) -> bool:
    if is_virtual(path):
        return True
    parent = os.path.dirname(norm(path))
    return any(same_path(parent, d) for d in desktop_dirs())


def set_hidden(path: str, hidden: bool):
    """Marca/desmarca el atributo 'oculto' de un archivo. Es reversible y no mueve nada.
    Devuelve False si Windows no lo permitió (p. ej. escritorio público sin ser administrador)."""
    if not IS_WIN:
        return True
    if is_virtual(path):
        return set_virtual_hidden(path, hidden)
    attrs = _k32.GetFileAttributesW(path)
    if attrs == INVALID_ATTRS:
        return True          # no existe: nada que hacer
    new = (attrs | FILE_ATTRIBUTE_HIDDEN) if hidden else (attrs & ~FILE_ATTRIBUTE_HIDDEN)
    if new == 0:
        new = FILE_ATTRIBUTE_NORMAL
    if new != attrs:
        return bool(_k32.SetFileAttributesW(path, new))
    return True


HIDE_ICONS_KEYS = [r"Software\Microsoft\Windows\CurrentVersion\Explorer\HideDesktopIcons\NewStartPanel",
                   r"Software\Microsoft\Windows\CurrentVersion\Explorer\HideDesktopIcons\ClassicStartMenu"]


def set_virtual_hidden(path: str, hidden: bool) -> bool:
    """Oculta/muestra Papelera, Este equipo, etc. con el mismo ajuste que
    'Configuración de iconos del escritorio' de Windows."""
    name = "{%s}" % virtual_clsid(path)
    try:
        for key in HIDE_ICONS_KEYS:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, 1 if hidden else 0)
        return True
    except OSError:
        return False


def virtual_display_name(path: str) -> str:
    clsid = virtual_clsid(path)
    if IS_WIN:
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"CLSID\{%s}" % clsid) as k:
                try:
                    src = winreg.QueryValueEx(k, "LocalizedString")[0]
                    buf = ctypes.create_unicode_buffer(260)
                    if ctypes.windll.shlwapi.SHLoadIndirectString(src, buf, 260, None) == 0 and buf.value:
                        return buf.value
                except OSError:
                    pass
        except OSError:
            pass
    return VIRTUAL_NAMES.get(clsid, "Elemento del sistema")


def recycle_bin_has_items() -> bool:
    if not IS_WIN:
        return False

    class SHQUERYRBINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]
    info = SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) != 0:
        return False
    return info.i64NumItems > 0


def virtual_icon_source(path: str):
    """(archivo, índice) del ícono de un elemento especial, leído del registro de Windows."""
    if not IS_WIN:
        return None, 0
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"CLSID\{%s}\DefaultIcon" % virtual_clsid(path)) as k:
            value = None
            if norm(path) == RECYCLE_BIN:
                try:
                    value = winreg.QueryValueEx(k, "Full" if recycle_bin_has_items() else "Empty")[0]
                except OSError:
                    value = None
            if not value:
                value = winreg.QueryValueEx(k, "")[0]
    except OSError:
        return None, 0
    file, _, idx = os.path.expandvars(value).rpartition(",")
    if not file:
        file, idx = idx, "0"
    try:
        index = int(idx)
    except ValueError:
        index = 0
    return file.strip().strip('"'), index


def explorer_shows_hidden() -> bool:
    if not IS_WIN:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced") as k:
            return winreg.QueryValueEx(k, "Hidden")[0] == 1
    except OSError:
        return False


# ---- Lectura de accesos directos (.lnk / .url) sin depender del shell ----
def _expand(s):
    return os.path.expandvars(s) if s else s


def _cstr(data, off, wide=False):
    if wide:
        end = off
        while end + 1 < len(data) and data[end:end + 2] != b"\0\0":
            end += 2
        return data[off:end].decode("utf-16-le", "replace")
    end = data.find(b"\0", off)
    raw = data[off:end if end >= 0 else len(data)]
    try:
        return raw.decode("mbcs")
    except LookupError:          # (fuera de Windows, para pruebas)
        return raw.decode("cp1252", "replace")


def _parse_idlist(d, off, end):
    """Reconstruye la ruta a partir de la lista de elementos del shell (LinkTargetIDList).
    Soporta el caso típico: Este equipo -> unidad (C:\\) -> carpetas -> archivo."""
    drive = ""
    parts = []
    while off + 2 <= end:
        size = struct.unpack_from("<H", d, off)[0]
        if size == 0:
            break
        item = d[off:off + size]
        off += size
        if len(item) < 3:
            continue
        kind = item[2]
        if kind & 0x70 == 0x20:                        # unidad: "C:\\"
            drive = item[3:].split(b"\0")[0].decode("ascii", "replace")
        elif kind & 0x70 == 0x30 and drive:            # carpeta o archivo
            short = item[14:].split(b"\0")[0].decode("cp1252", "replace")
            name = short
            sig = item.find(b"\x04\x00\xef\xbe")      # bloque de extensión BEEF0004 (nombre largo)
            if sig >= 4:
                b = sig - 4
                version = struct.unpack_from("<H", item, b + 2)[0]
                start = b + {9: 46, 8: 42, 7: 38}.get(version, 46 if version > 9 else 20)
                long_name = _cstr(item, start, True) if start < len(item) else ""
                if long_name and all(ch.isprintable() for ch in long_name):
                    name = long_name
            if name:
                parts.append(name)
    if not drive:
        return ""
    return os.path.join(drive, *parts) if parts else drive


def parse_lnk(path):
    """Lee un acceso directo .lnk (formato MS-SHLLINK) sin usar COM.
    Devuelve dict con target, args, workdir, icon, icon_index (o None si no se puede)."""
    try:
        with open(path, "rb") as f:
            d = f.read()
    except OSError:
        return None
    if len(d) < 0x4C or struct.unpack_from("<I", d, 0)[0] != 0x4C:
        return None
    flags = struct.unpack_from("<I", d, 0x14)[0]
    icon_index = struct.unpack_from("<i", d, 0x38)[0]
    unicode = bool(flags & 0x80)
    off = 0x4C
    idlist_target = ""
    if flags & 0x01:                                   # HasLinkTargetIDList
        n = struct.unpack_from("<H", d, off)[0]
        try:
            idlist_target = _parse_idlist(d, off + 2, off + 2 + n)
        except (struct.error, IndexError):
            idlist_target = ""
        off += 2 + n
    target = ""
    if flags & 0x02:                                   # HasLinkInfo
        li = off
        li_size, li_hdr, li_flags, _vol, base_off, _net, suffix_off = struct.unpack_from("<7I", d, li)
        if li_flags & 0x01:
            if li_hdr >= 0x24:
                base_u, suffix_u = struct.unpack_from("<2I", d, li + 28)
                target = _cstr(d, li + base_u, True) + _cstr(d, li + suffix_u, True)
            else:
                target = _cstr(d, li + base_off) + _cstr(d, li + suffix_off)
        off += li_size
    strings = {}
    for bit, name in ((0x04, "name"), (0x08, "relpath"), (0x10, "workdir"),
                      (0x20, "args"), (0x40, "icon")):
        if flags & bit:
            n = struct.unpack_from("<H", d, off)[0]
            off += 2
            if unicode:
                strings[name] = d[off:off + 2 * n].decode("utf-16-le", "replace")
                off += 2 * n
            else:
                strings[name] = d[off:off + n].decode("cp1252", "replace")
                off += n
    env_target = env_icon = ""
    while off + 8 <= len(d):                           # ExtraData
        size, sig = struct.unpack_from("<II", d, off)
        if size < 8:
            break
        if sig in (0xA0000001, 0xA0000007) and size >= 0x314:
            val = d[off + 268:off + 268 + 520].decode("utf-16-le", "replace").split("\0")[0]
            if sig == 0xA0000001:
                env_target = val
            else:
                env_icon = val
        off += size
    # Candidatos en orden de confianza; se usa el primero que exista en el disco.
    candidates = [target, _expand(env_target), idlist_target]
    rel = strings.get("relpath")
    if rel:
        candidates.append(os.path.normpath(os.path.join(os.path.dirname(path), rel)))
        if strings.get("workdir"):
            candidates.append(os.path.normpath(os.path.join(_expand(strings["workdir"]), rel)))
    candidates = [c for c in candidates if c]
    target = next((c for c in candidates if os.path.exists(c)), candidates[0] if candidates else "")
    icon = _expand(env_icon or strings.get("icon", ""))
    return {"target": target, "args": strings.get("args", ""),
            "workdir": _expand(strings.get("workdir", "")),
            "icon": icon, "icon_index": icon_index}


def parse_url(path):
    """Lee IconFile / IconIndex / URL de un acceso directo de internet (.url)."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    info = {"url": "", "icon": "", "icon_index": 0}
    for line in text.splitlines():
        k, _, v = line.partition("=")
        k = k.strip().lower()
        if k == "url":
            info["url"] = v.strip()
        elif k == "iconfile":
            info["icon"] = _expand(v.strip())
        elif k == "iconindex":
            try:
                info["icon_index"] = int(v.strip())
            except ValueError:
                pass
    return info


# ---- Íconos reales de Windows (los mismos que muestra el Explorador) ----
if IS_WIN:
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                    ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]

    def _guid(s):
        h = s.replace("-", "")
        g = _GUID(int(h[0:8], 16), int(h[8:12], 16), int(h[12:16], 16))
        for i in range(8):
            g.Data4[i] = int(h[16 + 2 * i:18 + 2 * i], 16)
        return g

    class _SHFILEINFOW(ctypes.Structure):
        _fields_ = [("hIcon", ctypes.c_void_p), ("iIcon", ctypes.c_int),
                    ("dwAttributes", ctypes.c_uint32), ("szDisplayName", ctypes.c_wchar * 260),
                    ("szTypeName", ctypes.c_wchar * 80)]

    class _ICONINFO(ctypes.Structure):
        _fields_ = [("fIcon", ctypes.c_int), ("xHotspot", ctypes.c_uint32),
                    ("yHotspot", ctypes.c_uint32), ("hbmMask", ctypes.c_void_p),
                    ("hbmColor", ctypes.c_void_p)]

    class _BITMAP(ctypes.Structure):
        _fields_ = [("bmType", ctypes.c_long), ("bmWidth", ctypes.c_long),
                    ("bmHeight", ctypes.c_long), ("bmWidthBytes", ctypes.c_long),
                    ("bmPlanes", ctypes.c_uint16), ("bmBitsPixel", ctypes.c_uint16),
                    ("bmBits", ctypes.c_void_p)]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_long),
                    ("biHeight", ctypes.c_long), ("biPlanes", ctypes.c_uint16),
                    ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                    ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_uint32),
                    ("biClrImportant", ctypes.c_uint32)]

    _gdi32 = ctypes.windll.gdi32
    _sh32.SHGetFileInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32,
                                     ctypes.POINTER(_SHFILEINFOW), ctypes.c_uint, ctypes.c_uint]
    _sh32.SHGetFileInfoW.restype = ctypes.c_void_p
    _sh32.SHGetImageList.argtypes = [ctypes.c_int, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
    _sh32.SHGetImageList.restype = ctypes.c_long
    _u32.GetIconInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ICONINFO)]
    _u32.GetIconInfo.restype = ctypes.c_int
    _u32.DestroyIcon.argtypes = [ctypes.c_void_p]
    _u32.GetDC.argtypes = [ctypes.c_void_p]
    _u32.GetDC.restype = ctypes.c_void_p
    _u32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _gdi32.GetObjectW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    _gdi32.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                                 ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    _gdi32.GetDIBits.restype = ctypes.c_int
    _gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
    _u32.PrivateExtractIconsW.argtypes = [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                          ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint),
                                          ctypes.c_uint, ctypes.c_uint]
    _u32.PrivateExtractIconsW.restype = ctypes.c_uint
    _sh32.ShellExecuteW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                    ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
    _sh32.ShellExecuteW.restype = ctypes.c_void_p

    _IID_IImageList = _guid("46EB5926-582E-4017-9FDF-E8998DAA0950")
    _GetIconProto = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int,
                                       ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))
    _image_lists = {}
    SHGFI_SYSICONINDEX = 0x4000
    SHIL_LARGE, SHIL_EXTRALARGE, SHIL_JUMBO = 0, 2, 4   # 32, 48 y 256 px
    ILD_TRANSPARENT = 0x1

    def _image_list(shil):
        if shil not in _image_lists:
            ppv = ctypes.c_void_p()
            hr = _sh32.SHGetImageList(shil, ctypes.byref(_IID_IImageList), ctypes.byref(ppv))
            _image_lists[shil] = ppv if hr == 0 and ppv.value else None
        return _image_lists[shil]

    def _hicon_to_qimage(hicon):
        ii = _ICONINFO()
        if not _u32.GetIconInfo(hicon, ctypes.byref(ii)):
            return None
        try:
            if not ii.hbmColor:
                return None
            bm = _BITMAP()
            _gdi32.GetObjectW(ii.hbmColor, ctypes.sizeof(bm), ctypes.byref(bm))
            w, h = bm.bmWidth, bm.bmHeight
            hdr = _BITMAPINFOHEADER()
            hdr.biSize = ctypes.sizeof(hdr)
            hdr.biWidth, hdr.biHeight = w, -h      # negativo = de arriba hacia abajo
            hdr.biPlanes, hdr.biBitCount = 1, 32
            buf = (ctypes.c_ubyte * (w * h * 4))()
            hdc = _u32.GetDC(None)
            try:
                _gdi32.GetDIBits(hdc, ii.hbmColor, 0, h, buf, ctypes.byref(hdr), 0)
                data = bytearray(buf)
                if not any(data[3::4]):            # ícono viejo sin canal alfa: usar la máscara
                    mask = (ctypes.c_ubyte * (w * h * 4))()
                    _gdi32.GetDIBits(hdc, ii.hbmMask, 0, h, mask, ctypes.byref(hdr), 0)
                    data[3::4] = bytes(0 if v else 255 for v in bytes(mask)[0::4])
            finally:
                _u32.ReleaseDC(None, hdc)
            return QImage(bytes(data), w, h, w * 4, QImage.Format.Format_ARGB32).copy()
        finally:
            if ii.hbmColor:
                _gdi32.DeleteObject(ii.hbmColor)
            if ii.hbmMask:
                _gdi32.DeleteObject(ii.hbmMask)

    def _only_small_content(img: QImage, limit=64):
        """El tamaño 'jumbo' devuelve íconos chicos dibujados en una esquina; lo detectamos."""
        w, h = img.width(), img.height()
        if w <= limit:
            return False
        alpha = bytes(img.constBits())[3::4]
        for y in range(h):
            row = alpha[y * w:(y + 1) * w]
            if (y >= limit and any(row)) or any(row[limit:]):
                return False
        return True

    def _extract_icon(file: str, index: int, size: int):
        """Saca el ícono directamente de un .exe/.dll/.ico, al tamaño pedido."""
        if not file or not os.path.exists(file):
            return None
        px = min(256, max(32, size * 2))     # el doble, para pantallas con escala
        hicon = ctypes.c_void_p()
        icon_id = ctypes.c_uint()
        n = _u32.PrivateExtractIconsW(file, index, px, px, ctypes.byref(hicon), ctypes.byref(icon_id), 1, 0)
        if n in (0, 0xFFFFFFFF) or not hicon.value:
            return None
        try:
            img = _hicon_to_qimage(hicon)
        finally:
            _u32.DestroyIcon(hicon)
        if img is None or img.isNull():
            return None
        return QIcon(QPixmap.fromImage(img))

    def _icon_source(path: str):
        """Devuelve (archivo, índice) de donde sacar el ícono, resolviendo accesos directos."""
        if is_virtual(path):
            return virtual_icon_source(path)
        ext = os.path.splitext(path)[1].lower()
        if ext == ".lnk":
            info = parse_lnk(path)
            if info:
                if info["icon"]:
                    return info["icon"], info["icon_index"]
                if info["target"]:
                    return info["target"], 0
        elif ext == ".url":
            info = parse_url(path)
            if info and info["icon"]:
                return info["icon"], info["icon_index"]
        elif ext in (".exe", ".ico", ".dll"):
            return path, 0
        return None, 0

    def shell_icon(path: str, size: int):
        file, index = _icon_source(path)
        if file:
            icon = _extract_icon(file, index, size)
            if icon is None and os.path.exists(file) and not same_path(file, path):
                icon = _sysimage_icon(file, size)     # p. ej. un acceso directo a un documento
            if icon is not None:
                return icon
        if os.path.splitext(path)[1].lower() in (".lnk", ".url"):
            return None
        return _sysimage_icon(path, size)

    def _sysimage_icon(path: str, size: int):
        sfi = _SHFILEINFOW()
        if not _sh32.SHGetFileInfoW(path, 0, ctypes.byref(sfi), ctypes.sizeof(sfi), SHGFI_SYSICONINDEX):
            return None
        if sfi.iIcon == 0 and not os.path.isdir(path):
            return None        # 0 = ícono genérico de "archivo desconocido"
        order = [SHIL_LARGE] if size <= 32 else [SHIL_EXTRALARGE] if size <= 48 \
            else [SHIL_JUMBO, SHIL_EXTRALARGE]
        for shil in order:
            il = _image_list(shil)
            if il is None:
                continue
            vtable = ctypes.cast(ctypes.cast(il, ctypes.POINTER(ctypes.c_void_p))[0],
                                 ctypes.POINTER(ctypes.c_void_p))
            get_icon = _GetIconProto(vtable[10])     # IImageList::GetIcon
            hicon = ctypes.c_void_p()
            if get_icon(il, sfi.iIcon, ILD_TRANSPARENT, ctypes.byref(hicon)) != 0 or not hicon.value:
                continue
            try:
                img = _hicon_to_qimage(hicon)
            finally:
                _u32.DestroyIcon(hicon)
            if img is None or img.isNull():
                continue
            if shil == SHIL_JUMBO and _only_small_content(img):
                continue
            return QIcon(QPixmap.fromImage(img))
        return None
else:
    def shell_icon(path: str, size: int):
        return None


def refresh_desktop():
    if not IS_WIN:
        return
    for d in desktop_dirs():
        _sh32.SHChangeNotify(SHCNE_UPDATEDIR, SHCNF_PATHW, d, None)
    _sh32.SHChangeNotify(SHCNE_ASSOCCHANGED, 0, None, None)


def pin_window_to_desktop(widget: QWidget, pin: bool):
    """Hace que la ventana sea 'propiedad' del escritorio (Progman), así queda siempre
    por encima del fondo/íconos pero debajo de las demás ventanas y sobrevive a Win+D."""
    if not IS_WIN:
        return
    try:
        hwnd = int(widget.winId())
        owner = _u32.FindWindowW("Progman", None) if pin else None
        _u32.SetWindowLongPtrW(hwnd, GWLP_HWNDPARENT, owner)
    except Exception:
        pass


def autostart_command() -> str:
    if getattr(sys, "frozen", False):          # si se empaqueta con PyInstaller
        return f'"{sys.executable}"'
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")         # sin ventana de consola
    if pyw.exists():
        exe = pyw
    return f'"{exe}" "{Path(__file__).resolve()}"'


def autostart_enabled() -> bool:
    if not IS_WIN:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool):
    if not IS_WIN:
        return
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass


def open_path(path: str):
    """Abre un elemento como si se le hiciera doble clic en el escritorio."""
    if is_virtual(path):
        subprocess.Popen(["explorer.exe", "shell:" + path])
        return
    if not os.path.exists(path):
        QMessageBox.warning(None, APP_NAME, f"No se encuentra:\n{path}")
        return
    if not IS_WIN:
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        return
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".lnk", ".url"):
        r = _sh32.ShellExecuteW(None, "open", path, None, os.path.dirname(path), 1)
        if r is not None and r > 32:
            return
    # Los accesos directos (y cualquier cosa que falle arriba) los abre el propio Explorador,
    # que es quien los resuelve igual que al hacer doble clic en el escritorio.
    try:
        subprocess.Popen(["explorer.exe", path])
    except OSError as e:
        QMessageBox.warning(None, APP_NAME, f"No se pudo abrir:\n{path}\n\n{e}")


def show_in_folder(path: str):
    if IS_WIN:
        subprocess.Popen(f'explorer /select,"{path}"')
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


def display_name(path: str) -> str:
    if is_virtual(path):
        return virtual_display_name(path)
    p = Path(path)
    if p.suffix.lower() in (".lnk", ".url"):
        return p.stem
    return p.name or str(p)


# --------------------------------------------------------------------------------------
# Configuración
# --------------------------------------------------------------------------------------
class Store:
    def __init__(self):
        self.data = {"version": CONFIG_VERSION, "settings": dict(DEFAULT_SETTINGS), "boxes": []}
        self.load()

    def load(self):
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.data["settings"].update(raw.get("settings", {}))
        old_version = raw.get("version", 1)
        for b in raw.get("boxes", []):
            box = dict(DEFAULT_BOX)
            box.update(b)
            if old_version < 2:
                box["hide_originals"] = True   # ahora viene activado por defecto
            box["items"] = list(b.get("items", []))
            box.setdefault("id", uuid.uuid4().hex)
            self.data["boxes"].append(box)

    def save(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, CONFIG_FILE)


# --------------------------------------------------------------------------------------
# Lista de íconos dentro de cada caja
# --------------------------------------------------------------------------------------
class ItemList(QListWidget):
    def __init__(self, box: "BoxWindow"):
        super().__init__(box)
        self.box = box
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)   # (esto apaga el drag; lo reactivamos abajo)
        self.setWrapping(True)
        self.setWordWrap(True)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self.itemDoubleClicked.connect(lambda it: open_path(it.data(ROLE_PATH)))

    # ---- arrastrar desde la caja ----
    def mimeTypes(self):
        return ["text/uri-list", INTERNAL_MIME]

    def mimeData(self, items):
        paths = [i.data(ROLE_PATH) for i in items]
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(p) for p in paths if not is_virtual(p)])
        md.setData(INTERNAL_MIME, json.dumps(paths).encode("utf-8"))
        return md

    @staticmethod
    def _paths_from(md: QMimeData):
        if md.hasFormat(INTERNAL_MIME):         # arrastre entre cajas
            try:
                return [str(p) for p in json.loads(bytes(md.data(INTERNAL_MIME)).decode("utf-8"))]
            except ValueError:
                pass
        paths = [norm(u.toLocalFile()) for u in md.urls() if u.isLocalFile() and u.toLocalFile()]
        for fmt in md.formats():                # Papelera, Este equipo, etc.
            if CIDA_FORMAT in fmt:
                paths += parse_cida(bytes(md.data(fmt)))
                break
        return paths

    @staticmethod
    def _acceptable(md: QMimeData):
        return md.hasUrls() or md.hasFormat(INTERNAL_MIME) or any(CIDA_FORMAT in f for f in md.formats())

    def supportedDropActions(self):
        return Qt.DropAction.CopyAction | Qt.DropAction.LinkAction | Qt.DropAction.MoveAction

    def startDrag(self, actions):
        items = self.selectedItems()
        if not items:
            return
        drag = QDrag(self)
        drag.setMimeData(self.mimeData(items))
        drag.setPixmap(items[0].icon().pixmap(self.iconSize()))
        # Por defecto "vínculo": si se suelta en el Explorador crea un acceso directo,
        # nunca mueve el archivo original.
        self.box._dragging = True
        try:
            drag.exec(Qt.DropAction.LinkAction | Qt.DropAction.CopyAction, Qt.DropAction.LinkAction)
        finally:
            self.box._dragging = False

    # ---- soltar en la caja ----
    @staticmethod
    def _safe_action(event):
        # Nunca aceptamos "Mover": si devolviéramos MoveAction, el Explorador podría
        # borrar el archivo original creyendo que lo trasladamos.
        possible = event.possibleActions()
        if possible & Qt.DropAction.LinkAction:
            return Qt.DropAction.LinkAction
        return Qt.DropAction.CopyAction

    def dragEnterEvent(self, event):
        if self._acceptable(event.mimeData()):
            event.setDropAction(self._safe_action(event))
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        paths = self._paths_from(event.mimeData())
        if not paths:
            event.ignore()
            return
        target = self.itemAt(event.position().toPoint())
        row = self.row(target) if target else self.count()
        src = event.source()
        if src is self:
            self.box.reorder(paths, row)
        else:
            if isinstance(src, ItemList):          # se movió de otra caja a esta
                src.box.remove_paths(paths)
            self.box.add_paths(paths, row)
        event.setDropAction(self._safe_action(event))
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete:
            self.box.remove_paths([i.data(ROLE_PATH) for i in self.selectedItems()])
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            for i in self.selectedItems():
                open_path(i.data(ROLE_PATH))
        else:
            super().keyPressEvent(event)

    def _context_menu(self, pos):
        item = self.itemAt(pos)
        gpos = self.viewport().mapToGlobal(pos)
        if item is None:
            self.box.show_box_menu(gpos)
            return
        if not item.isSelected():
            self.clearSelection()
            item.setSelected(True)
        paths = [i.data(ROLE_PATH) for i in self.selectedItems()]
        m = QMenu(self)
        m.addAction("Abrir", lambda: [open_path(p) for p in paths])
        if len(paths) == 1 and not is_virtual(paths[0]):
            m.addAction("Mostrar en la carpeta", lambda: show_in_folder(paths[0]))
        if len(paths) == 1 and norm(paths[0]) == RECYCLE_BIN:
            m.addAction("Vaciar papelera", self.box.ctl.empty_recycle_bin)
        m.addAction("Quitar de la caja", lambda: self.box.remove_paths(paths))
        m.addSeparator()
        sub = m.addMenu("Caja")
        self.box.fill_box_menu(sub)
        m.exec(gpos)


class TitleBar(QWidget):
    """Título de la caja. En las cajas ancladas a los lados se dibuja vertical (de arriba a abajo)."""

    def __init__(self, parent):
        super().__init__(parent)
        self.text = ""
        self.color = QColor("#FFFFFF")
        self.vertical = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        f = self.font()
        f.setBold(True)
        f.setPointSize(10)
        self.setFont(f)

    def set_vertical(self, vertical: bool):
        self.vertical = vertical
        if vertical:
            self.setMinimumSize(TITLE_H, 0)
            self.setMaximumSize(TITLE_H, 16777215)
        else:
            self.setMinimumSize(0, TITLE_H)
            self.setMaximumSize(16777215, TITLE_H)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setPen(self.color)
        p.setFont(self.font())
        fm = p.fontMetrics()
        if self.vertical:
            # letras derechas, una debajo de la otra, centradas en la franja
            step = max(1, int(fm.height() * 0.85))
            chars = [ch for ch in self.text if ch != "\n"]
            fits = max(0, (self.height() - 10) // step)
            if len(chars) > fits:
                chars = chars[:max(0, fits - 1)] + ["⋮"]
            y = (self.height() - len(chars) * step) // 2
            for ch in chars:
                if ch != " ":
                    p.drawText(QRect(0, y, self.width(), step), Qt.AlignmentFlag.AlignCenter, ch)
                y += step
            return
        text = fm.elidedText(self.text, Qt.TextElideMode.ElideRight, max(0, self.width() - 10))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, text)


def screens_key() -> str:
    """Identifica la configuración de pantallas actual (p. ej. 'solo laptop' o 'laptop + monitor')."""
    parts = []
    for scr in QGuiApplication.screens():
        g = scr.geometry()
        parts.append(f"{scr.name()}@{g.x()},{g.y()},{g.width()}x{g.height()}")
    return "|".join(sorted(parts))


def nearest_screen(rect: QRect):
    best, best_d = None, None
    c = rect.center()
    for scr in QGuiApplication.screens():
        g = scr.availableGeometry()
        dx = max(g.left() - c.x(), 0, c.x() - g.right())
        dy = max(g.top() - c.y(), 0, c.y() - g.bottom())
        d = dx * dx + dy * dy
        if best_d is None or d < best_d:
            best, best_d = scr, d
    return best


# --------------------------------------------------------------------------------------
# Ventana de cada caja
# --------------------------------------------------------------------------------------
class BoxWindow(QWidget):
    def __init__(self, ctl: "Controller", cfg: dict):
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                 | Qt.WindowType.WindowStaysOnBottomHint)
        super().__init__(None, flags)
        self.ctl = ctl
        self.cfg = cfg
        self._op = None   # operación de mouse en curso
        self._anim = None
        self._dragging = False   # arrastrando elementos desde esta caja
        self._in_ms = 0
        self._out_ms = 0
        self._hover_timer = QTimer(self)
        self._hover_timer.setInterval(HOVER_TICK_MS)
        self._hover_timer.timeout.connect(self._check_hover)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setMinimumSize(self.collapsed_height(), self.collapsed_height())

        self.title = TitleBar(self)
        self.list = ItemList(self)
        self.list.setMinimumSize(1, 1)   # permite animar hasta quedar solo el título

        self.lay = QBoxLayout(QBoxLayout.Direction.TopToBottom, self)
        self.lay.setContentsMargins(BORDER, BORDER, BORDER, BORDER)
        self.lay.setSpacing(2)

        self.apply_layout()
        self.apply_style()
        self.rebuild_items()
        if self.cfg["auto_collapse"]:
            self.cfg["collapsed"] = True
        self.apply_geometry_from_cfg()
        self.update_hover_timer()

    # ---------- helpers de geometría ----------
    def collapsed_height(self):
        """Grosor de la caja contraída (alto si es horizontal, ancho si es vertical)."""
        return TITLE_H + 2 * BORDER

    def is_vertical(self):
        return self.cfg["edge"] in ("left", "right")

    def current_screen(self, rect: QRect = None):
        rect = rect if rect is not None else self.geometry()
        return QGuiApplication.screenAt(rect.center()) or nearest_screen(rect) \
            or QGuiApplication.primaryScreen()

    def screen_rect(self, rect: QRect = None) -> QRect:
        return self.current_screen(rect).availableGeometry()

    def glue(self):
        """Pega la caja al borde al que está anclada y la mantiene dentro de la pantalla."""
        g = self._glued(QRect(self.geometry()))
        if g.topLeft() != self.geometry().topLeft():
            self.move(g.topLeft())

    def _glued(self, g: QRect) -> QRect:
        s = self.screen_rect(g)
        g.setWidth(min(g.width(), s.width()))
        g.setHeight(min(g.height(), s.height()))
        edge = self.cfg["edge"]
        if edge == "top":
            g.moveTop(s.top())
        elif edge == "bottom":
            g.moveBottom(s.bottom())
        elif edge == "left":
            g.moveLeft(s.left())
        elif edge == "right":
            g.moveRight(s.right())
        g.moveLeft(max(s.left(), min(g.left(), s.right() - g.width() + 1)))
        g.moveTop(max(s.top(), min(g.top(), s.bottom() - g.height() + 1)))
        return g

    def detect_edge(self):
        s = self.screen_rect()
        g = self.geometry()
        d = {"top": abs(g.top() - s.top()), "bottom": abs(g.bottom() - s.bottom()),
             "left": abs(g.left() - s.left()), "right": abs(g.right() - s.right())}
        edge = min(d, key=d.get)
        return edge if d[edge] <= SNAP else "none"

    def store_geometry(self):
        if self.ctl.reconfiguring:          # mientras Windows reacomoda pantallas, no guardar
            return
        g = self.geometry()
        c = self.cfg
        ch = self.collapsed_height()
        if not c["collapsed"]:
            c["x"], c["y"], c["w"], c["h"] = g.x(), g.y(), g.width(), g.height()
        elif self.is_vertical():
            # contraída de costado: guardamos el tamaño abierto, pegado al mismo borde
            c["y"], c["h"] = g.y(), g.height()
            c["x"] = g.x() - (c["w"] - ch) if c["edge"] == "right" else g.x()
        else:
            c["x"], c["w"] = g.x(), g.width()
            c["y"] = g.y() - (c["h"] - ch) if c["edge"] == "bottom" else g.y()
        self.remember_layout()
        self.ctl.request_save()

    def remember_layout(self):
        """Guarda la posición para la configuración de pantallas actual."""
        c = self.cfg
        scr = self.current_screen(QRect(c["x"], c["y"], c["w"], c["h"]))
        a = scr.availableGeometry()
        c.setdefault("layouts", {})[self.ctl.layout_key] = {
            "x": c["x"], "y": c["y"], "w": c["w"], "h": c["h"], "edge": c["edge"],
            "screen": scr.name(), "area": [a.x(), a.y(), a.width(), a.height()]}

    def restore_layout(self, key: str, previous_key: str):
        """Al cambiar de pantallas: usa la posición recordada para esa configuración o,
        si es nueva, ubica la caja en la misma posición relativa que tenía."""
        c = self.cfg
        layouts = c.setdefault("layouts", {})
        saved = layouts.get(key)
        if saved:
            for k in ("x", "y", "w", "h", "edge"):
                c[k] = saved[k]
            return
        prev = layouts.get(previous_key) or {
            "x": c["x"], "y": c["y"], "w": c["w"], "h": c["h"], "edge": c["edge"],
            "screen": None, "area": None}
        screens = QGuiApplication.screens()
        target = next((s for s in screens if s.name() == prev.get("screen")), None) \
            or QGuiApplication.primaryScreen()
        a = target.availableGeometry()
        w, h = min(prev["w"], a.width()), min(prev["h"], a.height())
        if prev.get("area"):
            ox, oy, ow, oh = prev["area"]
            fx = (prev["x"] - ox) / max(1, ow - prev["w"])
            fy = (prev["y"] - oy) / max(1, oh - prev["h"])
        else:
            fx = fy = 0.5
        fx, fy = max(0.0, min(1.0, fx)), max(0.0, min(1.0, fy))
        c.update({"x": a.x() + round(fx * (a.width() - w)), "y": a.y() + round(fy * (a.height() - h)),
                  "w": w, "h": h, "edge": prev["edge"]})

    def target_rect(self) -> QRect:
        c = self.cfg
        ch = self.collapsed_height()
        if c["collapsed"]:
            # se contrae hacia el borde al que está anclada (el título queda pegado al borde)
            if c["edge"] == "left":
                r = QRect(c["x"], c["y"], ch, c["h"])
            elif c["edge"] == "right":
                r = QRect(c["x"] + c["w"] - ch, c["y"], ch, c["h"])
            elif c["edge"] == "bottom":
                r = QRect(c["x"], c["y"] + c["h"] - ch, c["w"], ch)
            else:
                r = QRect(c["x"], c["y"], c["w"], ch)
        else:
            r = QRect(c["x"], c["y"], max(MIN_W, c["w"]), max(MIN_H, c["h"]))
        return self._glued(r)

    def finish_animation(self):
        if self._anim is not None and self._anim.state() == QPropertyAnimation.State.Running:
            self._anim.stop()
            self.setGeometry(self._anim.endValue())
            self.list.setVisible(not self.cfg["collapsed"])

    def apply_geometry_from_cfg(self, animate=False):
        self.finish_animation()
        target = self.target_rect()
        collapsed = self.cfg["collapsed"]
        if not animate:
            self.list.setVisible(not collapsed)
            self.setGeometry(target)
            return
        if not collapsed:
            self.list.setVisible(True)
        anim = QPropertyAnimation(self, b"geometry", self)
        anim.setDuration(ANIM_MS)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.setStartValue(self.geometry())
        anim.setEndValue(target)
        anim.finished.connect(lambda: self.list.setVisible(not self.cfg["collapsed"]))
        self._anim = anim
        anim.start()

    # ---------- apariencia ----------
    def apply_layout(self):
        while self.lay.count():
            self.lay.takeAt(0)
        edge = self.cfg["edge"]
        vertical = self.is_vertical()
        self.lay.setDirection(QBoxLayout.Direction.LeftToRight if vertical
                              else QBoxLayout.Direction.TopToBottom)
        self.title.set_vertical(vertical)
        if edge in ("bottom", "right"):       # título del lado del borde
            self.lay.addWidget(self.list)
            self.lay.addWidget(self.title)
        else:
            self.lay.addWidget(self.title)
            self.lay.addWidget(self.list)
        self.list.setFlow(QListView.Flow.TopToBottom if vertical else QListView.Flow.LeftToRight)
        self.list.setWrapping(True)
        self.update()

    def apply_style(self):
        c = self.cfg
        s = int(c["icon_size"])
        self.title.text = c["title"]
        self.title.color = QColor(c["text_color"])
        self.title.update()
        self.list.setIconSize(QSize(s, s))
        self.list.setGridSize(QSize(s + 48, s + 40))
        self.list.setStyleSheet(
            f"QListWidget {{ background: transparent; color: {c['text_color']}; outline: 0; }}"
            "QListWidget::item { border-radius: 6px; padding: 2px; }"
            "QListWidget::item:hover { background: rgba(255,255,255,35); }"
            "QListWidget::item:selected { background: rgba(255,255,255,70); }")
        self.update()

    def paintEvent(self, event):
        c = self.cfg
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, c["radius"], c["radius"])
        bg = QColor(c["color"])
        bg.setAlpha(max(13, int(255 * c["opacity"] / 100)))  # nunca 0: si no, no recibe clics
        p.fillPath(path, bg)
        # franja del título algo más oscura
        p.setClipPath(path)
        tg = self.title.geometry()
        if c["edge"] == "bottom":
            band = QRect(0, tg.top() - 3, self.width(), self.height() - tg.top() + 3)
        elif c["edge"] == "left":
            band = QRect(0, 0, tg.right() + 3, self.height())
        elif c["edge"] == "right":
            band = QRect(tg.left() - 3, 0, self.width() - tg.left() + 3, self.height())
        else:
            band = QRect(0, 0, self.width(), tg.bottom() + 3)
        p.fillRect(band, QColor(0, 0, 0, 45))
        p.setClipping(False)
        p.setPen(QPen(QColor(255, 255, 255, 45), 1))
        p.drawPath(path)

    # ---------- elementos ----------
    def rebuild_items(self):
        self.list.clear()
        for path in self.cfg["items"]:
            it = QListWidgetItem(self.ctl.icon_for(path, int(self.cfg["icon_size"])), display_name(path))
            it.setData(ROLE_PATH, path)
            if is_virtual(path):
                it.setToolTip(display_name(path))
            elif os.path.exists(path):
                it.setToolTip(path)
            else:
                it.setToolTip(f"{path}\n(no se encuentra)")
                it.setForeground(QColor(150, 150, 150))
            self.list.addItem(it)

    def _index_of(self, path):
        for i, p in enumerate(self.cfg["items"]):
            if same_path(p, path):
                return i
        return -1

    def add_paths(self, paths, row=None):
        items = self.cfg["items"]
        row = len(items) if row is None else max(0, min(row, len(items)))
        changed_desktop = False
        failed = []
        for p in paths:
            if self._index_of(p) >= 0:
                continue
            items.insert(row, p)
            row += 1
            if self.cfg["hide_originals"] and is_on_desktop(p):
                if not set_hidden(p, True):
                    failed.append(p)
                changed_desktop = True
        if changed_desktop:
            refresh_desktop()
            self.ctl.report_hide_problems(failed)
        self.rebuild_items()
        self.ctl.request_save()

    def remove_paths(self, paths):
        changed_desktop = False
        for p in paths:
            i = self._index_of(p)
            if i < 0:
                continue
            removed = self.cfg["items"].pop(i)
            if self.cfg["hide_originals"] and is_on_desktop(removed) \
                    and not self.ctl.hidden_elsewhere(removed, self):
                set_hidden(removed, False)
                changed_desktop = True
        if changed_desktop:
            refresh_desktop()
        self.rebuild_items()
        self.ctl.request_save()

    def reorder(self, paths, row):
        items = self.cfg["items"]
        moving = [p for p in items if any(same_path(p, q) for q in paths)]
        before = sum(1 for p in items[:row] if p in moving)
        rest = [p for p in items if p not in moving]
        row = max(0, min(row - before, len(rest)))
        self.cfg["items"] = rest[:row] + moving + rest[row:]
        self.rebuild_items()
        self.ctl.request_save()

    def apply_hidden_state(self, hide: bool, refresh=True):
        failed = []
        for p in self.cfg["items"]:
            if is_on_desktop(p) and (hide or not self.ctl.hidden_elsewhere(p, self)):
                if not set_hidden(p, hide) and hide:
                    failed.append(p)
        if refresh:
            refresh_desktop()
            self.ctl.report_hide_problems(failed)
        return failed

    # ---------- acciones ----------
    def set_collapsed(self, collapsed: bool, animate=True):
        if collapsed == self.cfg["collapsed"]:
            return
        self.finish_animation()
        self.store_geometry()
        self.cfg["collapsed"] = collapsed
        if collapsed:
            self.list.clearSelection()
        self.apply_geometry_from_cfg(animate)
        self.ctl.request_save()

    # ---------- contraer / abrir al pasar el cursor ----------
    def set_auto_collapse(self, on: bool):
        self.cfg["auto_collapse"] = on
        self.update_hover_timer()
        if on and not self._cursor_inside():
            self.set_collapsed(True)
        self.ctl.request_save()

    def update_hover_timer(self):
        if self.cfg["auto_collapse"] and self.isVisible():
            self._in_ms = self._out_ms = 0
            self._hover_timer.start()
        else:
            self._hover_timer.stop()

    def _cursor_inside(self):
        return self.geometry().adjusted(-4, -4, 4, 4).contains(QCursor.pos())

    def _busy(self):
        # no contraer mientras se mueve/redimensiona, se arrastran elementos o hay un menú/diálogo
        return (self._op is not None or self._dragging
                or QApplication.activePopupWidget() is not None
                or QApplication.activeModalWidget() is not None)

    def _check_hover(self):
        if not self.cfg["auto_collapse"]:
            self._hover_timer.stop()
            return
        if self.ctl.reconfiguring:
            return
        if self._cursor_inside():
            self._out_ms = 0
            self._in_ms += HOVER_TICK_MS
            if self.cfg["collapsed"] and self._in_ms >= HOVER_OPEN_MS:
                self.set_collapsed(False)
        else:
            self._in_ms = 0
            if self._busy():
                self._out_ms = 0
                return
            self._out_ms += HOVER_TICK_MS
            if not self.cfg["collapsed"] and self._out_ms >= HOVER_CLOSE_MS:
                self.set_collapsed(True)

    def showEvent(self, event):
        super().showEvent(event)
        self.update_hover_timer()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._hover_timer.stop()

    def _adapt_orientation(self, edge: str):
        """Al pasar a un lateral la caja se vuelve vertical, y al pasar arriba/abajo, horizontal."""
        c = self.cfg
        if (edge in ("left", "right") and c["w"] > c["h"]) or \
                (edge in ("top", "bottom") and c["h"] > c["w"]):
            c["w"], c["h"] = c["h"], c["w"]

    def set_edge(self, edge: str):
        c = self.cfg
        self.store_geometry()
        self._adapt_orientation(edge)
        c["edge"] = edge
        self.apply_layout()
        self.apply_geometry_from_cfg()
        self.store_geometry()

    def rename(self):
        text, ok = QInputDialog.getText(None, APP_NAME, "Nombre de la caja:", text=self.cfg["title"])
        if ok:
            self.cfg["title"] = text.strip() or self.cfg["title"]
            self.apply_style()
            self.ctl.request_save()

    def add_files_dialog(self):
        files, _ = QFileDialog.getOpenFileNames(None, "Agregar a la caja", desktop_dirs()[0])
        if files:
            self.add_paths([norm(f) for f in files])

    def add_folder_dialog(self):
        d = QFileDialog.getExistingDirectory(None, "Agregar carpeta a la caja", desktop_dirs()[0])
        if d:
            self.add_paths([norm(d)])

    def edit_settings(self):
        dlg = BoxSettingsDialog(self.cfg)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        values = dlg.values()
        auto = values.pop("auto_collapse")
        hide_changed = values["hide_originals"] != self.cfg["hide_originals"]
        edge_changed = values["edge"] != self.cfg["edge"]
        new_edge = values.pop("edge")
        self.cfg.update(values)
        if hide_changed:
            self.apply_hidden_state(self.cfg["hide_originals"])
        self.apply_style()
        self.rebuild_items()
        if edge_changed:
            self.set_edge(new_edge)
        if auto != self.cfg["auto_collapse"]:
            self.set_auto_collapse(auto)
        self.update()
        self.ctl.request_save()

    def delete_box(self):
        r = QMessageBox.question(
            None, APP_NAME,
            f"¿Eliminar la caja «{self.cfg['title']}»?\n\n"
            "Los archivos NO se borran: solo desaparece la caja.")
        if r != QMessageBox.StandardButton.Yes:
            return
        if self.cfg["hide_originals"]:
            self.cfg["hide_originals"] = False
            self.apply_hidden_state(False)
        self.ctl.remove_box(self)

    def fill_box_menu(self, m: QMenu):
        m.addAction("Personalizar…", self.edit_settings)
        m.addAction("Renombrar…", self.rename)
        m.addAction("Agregar archivos…", self.add_files_dialog)
        m.addAction("Agregar carpeta…", self.add_folder_dialog)
        special = m.addMenu("Agregar elemento del sistema")
        for clsid in ("645FF040-5081-101B-9F08-00AA002F954E", "20D04FE0-3AEA-1069-A2D8-08002B30309D",
                      "F02C1A0D-BE21-4350-88B0-7367FC96EF3C", "26EE0668-A00A-44D7-9371-BEB064C98683",
                      "59031A47-3F72-44A7-89C5-5595FE6B30EE"):
            item = "::{%s}" % clsid
            a = special.addAction(display_name(item))
            a.setEnabled(self._index_of(item) < 0)
            a.triggered.connect(lambda _=False, it=item: self.add_paths([it]))
        dock = m.addMenu("Anclar a")
        for key, label in EDGES:
            a = dock.addAction(label)
            a.setCheckable(True)
            a.setChecked(self.cfg["edge"] == key)
            a.triggered.connect(lambda _=False, k=key: self.set_edge(k))
        m.addAction("Expandir" if self.cfg["collapsed"] else "Contraer",
                    lambda: self.set_collapsed(not self.cfg["collapsed"]))
        auto = m.addAction("Contraer automáticamente (abrir al pasar el cursor)")
        auto.setCheckable(True)
        auto.setChecked(self.cfg["auto_collapse"])
        auto.triggered.connect(self.set_auto_collapse)
        lock = m.addAction("Bloquear posición y tamaño")
        lock.setCheckable(True)
        lock.setChecked(self.cfg["locked"])
        lock.triggered.connect(self._toggle_lock)
        m.addSeparator()
        m.addAction("Nueva caja", self.ctl.new_box)
        m.addAction("Eliminar caja", self.delete_box)

    def _toggle_lock(self, checked):
        self.cfg["locked"] = checked
        self.ctl.request_save()

    def show_box_menu(self, global_pos):
        m = QMenu(self)
        self.fill_box_menu(m)
        m.exec(global_pos)

    # ---------- mouse: mover / redimensionar ----------
    def _edges_at(self, pos: QPoint):
        if self.cfg["locked"]:
            return (False, False, False, False)
        w, h = self.width(), self.height()
        l, r = pos.x() < BORDER, pos.x() > w - BORDER
        t, b = pos.y() < BORDER, pos.y() > h - BORDER
        if self.cfg["collapsed"]:            # contraída: solo a lo largo del título
            return (False, t, False, b) if self.is_vertical() else (l, False, r, False)
        return (l, t, r, b)

    def _cursor_for(self, e):
        l, t, r, b = e
        if (l and t) or (r and b):
            return Qt.CursorShape.SizeFDiagCursor
        if (r and t) or (l and b):
            return Qt.CursorShape.SizeBDiagCursor
        if l or r:
            return Qt.CursorShape.SizeHorCursor
        if t or b:
            return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.ArrowCursor

    def _in_title(self, pos: QPoint):
        return self.title.geometry().adjusted(-BORDER, -BORDER, BORDER, BORDER).contains(pos)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.finish_animation()
        pos = event.position().toPoint()
        gpos = event.globalPosition().toPoint()
        edges = self._edges_at(pos)
        if any(edges):
            self._op = ("resize", edges, QRect(self.geometry()), gpos)
        elif self._in_title(pos) and not self.cfg["locked"]:
            self._op = ("move", gpos - self.frameGeometry().topLeft())

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        gpos = event.globalPosition().toPoint()
        if self._op is None:
            self.setCursor(self._cursor_for(self._edges_at(pos)))
            return
        if self._op[0] == "move":
            self.move(gpos - self._op[1])
        else:
            _, (l, t, r, b), start, start_pos = self._op
            d = gpos - start_pos
            g = QRect(start)
            min_h = self.collapsed_height() if self.cfg["collapsed"] and not self.is_vertical() else MIN_H
            min_w = self.collapsed_height() if self.cfg["collapsed"] and self.is_vertical() else MIN_W
            if l:
                g.setLeft(min(g.left() + d.x(), g.right() - min_w))
            if r:
                g.setRight(max(g.right() + d.x(), g.left() + min_w))
            if t:
                g.setTop(min(g.top() + d.y(), g.bottom() - min_h))
            if b:
                g.setBottom(max(g.bottom() + d.y(), g.top() + min_h))
            self.setGeometry(g)

    def mouseReleaseEvent(self, event):
        if self._op is None:
            return
        kind = self._op[0]
        self._op = None
        if kind == "move":
            new_edge = self.detect_edge()
            if new_edge != self.cfg["edge"]:
                # si estaba contraída, guardamos con el borde viejo antes de cambiarlo
                self.store_geometry()
                self._adapt_orientation(new_edge)
                self.cfg["edge"] = new_edge
                self.apply_layout()
                self.apply_geometry_from_cfg()
        self.glue()
        self.store_geometry()

    def mouseDoubleClickEvent(self, event):
        if self._in_title(event.position().toPoint()):
            self.set_collapsed(not self.cfg["collapsed"])

    def contextMenuEvent(self, event):
        self.show_box_menu(event.globalPos())

    def leaveEvent(self, event):
        if self._op is None:
            self.unsetCursor()


# --------------------------------------------------------------------------------------
# Diálogo de personalización
# --------------------------------------------------------------------------------------
class BoxSettingsDialog(QDialog):
    def __init__(self, cfg: dict):
        super().__init__(None)
        self.setWindowTitle("Personalizar caja")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.colors = {"color": cfg["color"], "text_color": cfg["text_color"]}
        f = QFormLayout(self)

        self.title = QLineEdit(cfg["title"])
        f.addRow("Nombre:", self.title)

        self.bg_btn = QPushButton()
        self.bg_btn.clicked.connect(lambda: self._pick("color", self.bg_btn))
        f.addRow("Color de fondo:", self.bg_btn)

        self.fg_btn = QPushButton()
        self.fg_btn.clicked.connect(lambda: self._pick("text_color", self.fg_btn))
        f.addRow("Color del texto:", self.fg_btn)

        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(5, 100)
        self.opacity.setValue(int(cfg["opacity"]))
        f.addRow("Opacidad del fondo:", self.opacity)

        self.icon_size = QSpinBox()
        self.icon_size.setRange(16, 128)
        self.icon_size.setSingleStep(8)
        self.icon_size.setSuffix(" px")
        self.icon_size.setValue(int(cfg["icon_size"]))
        f.addRow("Tamaño de íconos:", self.icon_size)

        self.radius = QSpinBox()
        self.radius.setRange(0, 30)
        self.radius.setSuffix(" px")
        self.radius.setValue(int(cfg["radius"]))
        f.addRow("Redondeo de esquinas:", self.radius)

        self.edge = QComboBox()
        for key, label in EDGES:
            self.edge.addItem(label, key)
        self.edge.setCurrentIndex([k for k, _ in EDGES].index(cfg["edge"]))
        f.addRow("Anclar a:", self.edge)

        self.hide = QCheckBox("Ocultar del escritorio los archivos que estén en esta caja")
        self.hide.setChecked(cfg["hide_originals"])
        f.addRow(self.hide)
        self.auto = QCheckBox("Contraer automáticamente (se abre al pasar el cursor)")
        self.auto.setChecked(cfg["auto_collapse"])
        f.addRow(self.auto)
        self.locked = QCheckBox("Bloquear posición y tamaño")
        self.locked.setChecked(cfg["locked"])
        f.addRow(self.locked)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

        self._paint(self.bg_btn, "color")
        self._paint(self.fg_btn, "text_color")

    def _paint(self, btn, key):
        col = QColor(self.colors[key])
        txt = "#000000" if col.lightness() > 128 else "#FFFFFF"
        btn.setText(col.name().upper())
        btn.setStyleSheet(f"background:{col.name()}; color:{txt}; padding:4px;")

    def _pick(self, key, btn):
        col = QColorDialog.getColor(QColor(self.colors[key]), self, "Elegir color")
        if col.isValid():
            self.colors[key] = col.name()
            self._paint(btn, key)

    def values(self):
        return {
            "title": self.title.text().strip() or "Caja",
            "color": self.colors["color"],
            "text_color": self.colors["text_color"],
            "opacity": self.opacity.value(),
            "icon_size": self.icon_size.value(),
            "radius": self.radius.value(),
            "edge": self.edge.currentData(),
            "hide_originals": self.hide.isChecked(),
            "locked": self.locked.isChecked(),
            "auto_collapse": self.auto.isChecked(),
        }


# --------------------------------------------------------------------------------------
# Controlador: cajas + ícono de bandeja
# --------------------------------------------------------------------------------------
def make_tray_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#3B82F6"))
    p.drawRoundedRect(4, 4, 56, 22, 6, 6)
    p.setBrush(QColor("#93C5FD"))
    p.drawRoundedRect(4, 32, 26, 28, 6, 6)
    p.drawRoundedRect(34, 32, 26, 28, 6, 6)
    p.end()
    return QIcon(pm)


class Controller:
    def __init__(self, app: QApplication):
        self.app = app
        self.store = Store()
        self.settings = self.store.data["settings"]
        self.icon_provider = QFileIconProvider()
        self._icon_cache = {}
        self._warned_hidden_visible = False
        self.boxes: list[BoxWindow] = []
        self.reconfiguring = False
        self.layout_key = screens_key()

        self._save_timer = QTimer()
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self.store.save)

        self._setup_autostart()
        self._build_tray()
        for cfg in self.store.data["boxes"]:
            self._spawn(cfg)
        # al arrancar, asegura que lo que está en cajas con "ocultar" esté oculto
        failed = []
        for b in self.boxes:
            if b.cfg["hide_originals"]:
                failed += b.apply_hidden_state(True, refresh=False)
        if any(b.cfg["hide_originals"] for b in self.boxes):
            refresh_desktop()
            self.report_hide_problems(failed)
        self.request_save()
        if not self.boxes:
            self.new_box(title="Mi primera caja")
            self.tray.showMessage(APP_NAME, "Arrastrá archivos del escritorio a la caja. "
                                  "Clic derecho en el título para personalizarla.",
                                  QSystemTrayIcon.MessageIcon.Information, 6000)
        if not self.settings.get("visible", True):
            self.set_visible(False)

        # Cambios de pantalla (conectar/desconectar monitor, cambiar escala o resolución):
        # Windows manda muchos eventos seguidos y mueve las ventanas por su cuenta, así que
        # esperamos a que se calme y recién ahí reacomodamos todo.
        self._screen_timer = QTimer()
        self._screen_timer.setSingleShot(True)
        self._screen_timer.setInterval(1500)
        self._screen_timer.timeout.connect(self._apply_screen_config)
        for scr in QGuiApplication.screens():
            self._watch_screen(scr)
        app.screenAdded.connect(lambda s: (self._watch_screen(s), self._screens_changing()))
        app.screenRemoved.connect(lambda _s: self._screens_changing())
        app.primaryScreenChanged.connect(lambda _s: self._screens_changing())
        app.aboutToQuit.connect(self.store.save)

        # al arrancar: si la última vez había otras pantallas, adaptar
        last = self.settings.get("last_layout_key")
        if last and last != self.layout_key:
            self.layout_key = last
            self._apply_screen_config()
        else:
            for b in self.boxes:
                b.remember_layout()
            self.settings["last_layout_key"] = self.layout_key

        # actualizar el ícono de la papelera cuando pasa de vacía a llena (y al revés)
        self._bin_full = recycle_bin_has_items()
        self._bin_timer = QTimer()
        self._bin_timer.setInterval(3000)
        self._bin_timer.timeout.connect(self._check_recycle_bin)
        self._bin_timer.start()

    # ---- cajas ----
    def _spawn(self, cfg):
        box = BoxWindow(self, cfg)
        self.boxes.append(box)
        box.show()
        QTimer.singleShot(0, lambda b=box: pin_window_to_desktop(b, self.settings["pin_to_desktop"]))
        return box

    def new_box(self, title=None):
        cfg = dict(DEFAULT_BOX)
        cfg["items"] = []
        cfg["id"] = uuid.uuid4().hex
        cfg["title"] = title or f"Caja {len(self.boxes) + 1}"
        s = QGuiApplication.primaryScreen().availableGeometry()
        offset = 30 * (len(self.boxes) % 6)
        cfg["x"] = s.center().x() - cfg["w"] // 2 + offset
        cfg["y"] = s.center().y() - cfg["h"] // 2 + offset
        self.store.data["boxes"].append(cfg)
        box = self._spawn(cfg)
        if not self.settings.get("visible", True):
            self.set_visible(True)
        box.store_geometry()
        return box

    def remove_box(self, box: BoxWindow):
        self.boxes.remove(box)
        self.store.data["boxes"].remove(box.cfg)
        box.close()
        box.deleteLater()
        self.request_save()

    def hidden_elsewhere(self, path, exclude):
        return any(b is not exclude and b.cfg["hide_originals"] and b._index_of(path) >= 0
                   for b in self.boxes)

    def request_save(self):
        self._save_timer.start()

    def icon_for(self, path: str, size: int) -> QIcon:
        key = (os.path.normcase(path), size)
        if norm(path) == RECYCLE_BIN:            # cambia entre llena y vacía
            key += (recycle_bin_has_items(),)
        icon = self._icon_cache.get(key)
        if icon is None:
            icon = None
            if item_exists(path):
                try:
                    icon = shell_icon(path, size)
                except Exception:
                    icon = None
            if icon is None:
                icon = self.icon_provider.icon(QFileInfo(path)) if not is_virtual(path) \
                    else self.icon_provider.icon(QFileIconProvider.IconType.Trashcan)
            self._icon_cache[key] = icon
        return icon

    def report_hide_problems(self, failed):
        ignored = self.settings.setdefault("public_ignored", [])
        failed = [p for p in failed if not any(same_path(p, q) for q in ignored)]
        public_desk = os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop")
        public = [p for p in failed if same_path(os.path.dirname(p), public_desk)]
        other = [p for p in failed if p not in public]
        if public:
            QTimer.singleShot(300, lambda: self._offer_move_public(public))
        # Accesos directos creados por un instalador (como administrador): tu usuario no puede
        # cambiarles atributos, pero sí borrarlos y crearlos de nuevo en su propio escritorio.
        other = [p for p in other if not self._recreate_and_hide(p)]
        if other:
            QTimer.singleShot(300, lambda: self._offer_elevated_hide(other))
            other = []
        if other:
            names = ", ".join(f"«{display_name(p)}»" for p in other[:3])
            self.tray.showMessage(APP_NAME, f"No pude ocultar {names} del escritorio (Windows no lo permitió).",
                                  QSystemTrayIcon.MessageIcon.Warning, 8000)
        if not failed and explorer_shows_hidden() and not self._warned_hidden_visible:
            self._warned_hidden_visible = True
            self.tray.showMessage(
                APP_NAME,
                "Tenés activado «Mostrar elementos ocultos» en el Explorador, por eso los "
                "archivos guardados en cajas se siguen viendo (semitransparentes) en el escritorio. "
                "Desactivalo en Explorador → Ver → Mostrar → Elementos ocultos.",
                QSystemTrayIcon.MessageIcon.Information, 10000)

    def _setup_autostart(self):
        """Inicio con Windows activado por defecto (la primera vez). Si el usuario lo
        desactiva desde la bandeja, se respeta. Si está activado, se actualiza la ruta
        guardada por si el archivo se movió de carpeta."""
        if not IS_WIN:
            return
        try:
            if not self.settings.get("autostart_initialized"):
                set_autostart(True)
                self.settings["autostart_initialized"] = True
                self.request_save()
            elif autostart_enabled():
                set_autostart(True)
        except OSError:
            pass

    @staticmethod
    def _recreate_and_hide(path) -> bool:
        """Reemplaza el archivo por una copia idéntica (que pasa a ser tuya) y la oculta."""
        if os.path.splitext(path)[1].lower() not in (".lnk", ".url") or not os.path.isfile(path):
            return False
        folder = os.path.dirname(path)
        tmp = os.path.join(folder, f"~cajas_{uuid.uuid4().hex[:8]}{os.path.splitext(path)[1]}")
        try:
            shutil.copy2(path, tmp)
            set_hidden(tmp, True)
        except OSError:
            return False
        try:
            os.remove(path)
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
            return False
        try:
            os.replace(tmp, path)
        except OSError:
            try:
                shutil.copy2(tmp, path)
                os.remove(tmp)
            except OSError:
                return False
        ok = set_hidden(path, True)
        refresh_desktop()
        return ok

    def _offer_elevated_hide(self, paths):
        names = "\n".join(f"   • {display_name(p)}" for p in paths)
        r = QMessageBox.question(
            None, APP_NAME,
            f"Windows no me deja ocultar estos elementos del escritorio:\n\n{names}\n\n"
            "¿Los oculto con permiso de administrador? Windows te va a pedir confirmación.")
        if r != QMessageBox.StandardButton.Yes:
            self.settings.setdefault("public_ignored", []).extend(paths)
            self.request_save()
            return
        cmd = "/c " + " & ".join(f'attrib +h "{p}"' for p in paths)
        if IS_WIN:
            _sh32.ShellExecuteW(None, "runas", "cmd.exe", cmd, None, 0)
            QTimer.singleShot(1500, refresh_desktop)

    def _offer_move_public(self, paths):
        """Pasa accesos directos del escritorio público al escritorio del usuario, para poder ocultarlos."""
        names = "\n".join(f"   • {display_name(p)}" for p in paths)
        r = QMessageBox.question(
            None, APP_NAME,
            "Estos accesos directos están en el escritorio público de Windows (compartido por "
            f"todos los usuarios de la PC), así que no los puedo ocultar:\n\n{names}\n\n"
            "¿Los paso a tu escritorio? Windows te va a pedir permiso de administrador "
            "una sola vez para quitarlos del escritorio público.\n\n"
            "Si elegís «No», quedan en la caja pero también se siguen viendo en el escritorio.")
        if r != QMessageBox.StandardButton.Yes:
            self.settings["public_ignored"].extend(paths)
            self.request_save()
            return
        user_desk = desktop_dirs()[0]
        copies = []
        for src in paths:
            base, ext = os.path.splitext(os.path.basename(src))
            dst = os.path.join(user_desk, base + ext)
            n = 2
            while os.path.exists(dst):
                dst = os.path.join(user_desk, f"{base} ({n}){ext}")
                n += 1
            try:
                shutil.copy2(src, dst)
                copies.append((src, dst))
            except OSError:
                pass
        if not copies:
            QMessageBox.warning(None, APP_NAME, "No pude copiar los accesos directos a tu escritorio.")
            return
        # borrar los originales del escritorio público (necesita administrador: aparece el aviso de Windows)
        cmd = "/c " + " & ".join(f'del /f /q "{src}"' for src, _ in copies)
        r = _sh32.ShellExecuteW(None, "runas", "cmd.exe", cmd, None, 0) if IS_WIN else None
        if r is None or r <= 32:
            for _, dst in copies:          # el usuario canceló: deshacer las copias
                try:
                    os.remove(dst)
                except OSError:
                    pass
            QMessageBox.information(None, APP_NAME, "No se hizo ningún cambio (se canceló el permiso).")
            return
        for src, dst in copies:
            for b in self.boxes:
                i = b._index_of(src)
                if i >= 0:
                    b.cfg["items"][i] = dst
                    if b.cfg["hide_originals"]:
                        set_hidden(dst, True)
                    b.rebuild_items()
        refresh_desktop()
        QTimer.singleShot(1500, refresh_desktop)   # el borrado elevado termina un instante después
        self.request_save()

    def _check_recycle_bin(self):
        full = recycle_bin_has_items()
        if full != self._bin_full:
            self._bin_full = full
            for b in self.boxes:
                if b._index_of(RECYCLE_BIN) >= 0:
                    b.rebuild_items()

    def empty_recycle_bin(self):
        if IS_WIN:
            ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0)   # Windows pide confirmación
        QTimer.singleShot(500, self._check_recycle_bin)

    def _watch_screen(self, scr):
        scr.geometryChanged.connect(self._screens_changing)
        scr.availableGeometryChanged.connect(self._screens_changing)
        scr.logicalDotsPerInchChanged.connect(self._screens_changing)

    def _screens_changing(self, *_):
        self.reconfiguring = True
        self._screen_timer.start()          # se reinicia con cada evento nuevo

    def _apply_screen_config(self):
        self.reconfiguring = True
        new_key = screens_key()
        old_key = self.layout_key
        self.layout_key = new_key
        for b in self.boxes:
            b.finish_animation()
            b.restore_layout(new_key, old_key)
        self._resolve_overlaps()
        for b in self.boxes:
            b.apply_layout()
            b.apply_geometry_from_cfg()
            b.update()
        self.reconfiguring = False
        for b in self.boxes:
            b.store_geometry()
        self.settings["last_layout_key"] = new_key
        self.request_save()

    def _resolve_overlaps(self, gap=8):
        """Separa cajas ancladas al mismo borde de la misma pantalla que quedaron encimadas."""
        groups = {}
        for b in self.boxes:
            c = b.cfg
            if c["edge"] == "none":
                continue
            r = QRect(c["x"], c["y"], c["w"], c["h"])
            scr = b.current_screen(r)
            groups.setdefault((scr.name(), c["edge"]), []).append((b, scr.availableGeometry()))
        for (_, edge), items in groups.items():
            horizontal = edge in ("top", "bottom")
            pos, size = ("x", "w") if horizontal else ("y", "h")
            items.sort(key=lambda t: t[0].cfg[pos])
            end = None
            for b, a in items:
                c = b.cfg
                if end is not None and c[pos] < end + gap:
                    c[pos] = end + gap
                limit = (a.x() + a.width()) if horizontal else (a.y() + a.height())
                if c[pos] + c[size] > limit:
                    c[pos] = max(a.x() if horizontal else a.y(), limit - c[size])
                end = c[pos] + c[size]

    def _reglue_all(self, *_):
        for b in self.boxes:
            b.glue()

    # ---- bandeja ----
    def _build_tray(self):
        self.tray = QSystemTrayIcon(make_tray_icon())
        self.tray.setToolTip(APP_NAME)
        m = QMenu()
        m.addAction("Nueva caja", self.new_box)
        self.act_visible = QAction("Mostrar cajas", m, checkable=True)
        self.act_visible.setChecked(self.settings.get("visible", True))
        self.act_visible.triggered.connect(self.set_visible)
        m.addAction(self.act_visible)
        m.addSeparator()
        act_pin = QAction("Fijar cajas al escritorio (visibles con Win+D)", m, checkable=True)
        act_pin.setChecked(self.settings["pin_to_desktop"])
        act_pin.triggered.connect(self.set_pin)
        m.addAction(act_pin)
        if IS_WIN:
            act_auto = QAction("Iniciar con Windows", m, checkable=True)
            act_auto.setChecked(autostart_enabled())
            act_auto.triggered.connect(self._set_autostart)
            m.addAction(act_auto)
        m.addAction("Volver a mostrar los archivos ocultados", self.unhide_all)
        m.addAction("Abrir carpeta de configuración",
                    lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(CONFIG_DIR))))
        m.addSeparator()
        m.addAction("Salir", self.app.quit)
        self._tray_menu = m
        self.tray.setContextMenu(m)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.set_visible(True)

    def set_visible(self, visible: bool):
        self.settings["visible"] = visible
        self.act_visible.setChecked(visible)
        for b in self.boxes:
            b.setVisible(visible)
            if visible:
                QTimer.singleShot(0, lambda bb=b: pin_window_to_desktop(bb, self.settings["pin_to_desktop"]))
        self.request_save()

    def set_pin(self, pin: bool):
        self.settings["pin_to_desktop"] = pin
        for b in self.boxes:
            pin_window_to_desktop(b, pin)
        self.request_save()

    def _set_autostart(self, enabled: bool):
        try:
            set_autostart(enabled)
        except OSError as e:
            QMessageBox.warning(None, APP_NAME, f"No se pudo cambiar el inicio automático:\n{e}")

    def unhide_all(self):
        for b in self.boxes:
            for p in b.cfg["items"]:
                if is_on_desktop(p):
                    set_hidden(p, False)
            b.cfg["hide_originals"] = False
        refresh_desktop()
        self.request_save()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    lock = QLockFile(str(CONFIG_DIR / "instancia.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, APP_NAME,
                                "La aplicación ya está abierta (buscá su ícono junto al reloj).")
        return 0
    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.warning(None, APP_NAME, "No se encontró la bandeja del sistema.")

    ctl = Controller(app)  # noqa: F841  (mantener referencia viva)
    code = app.exec()
    lock.unlock()
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        _fatal("La aplicación se cerró por un error:\n\n" + traceback.format_exc())
        sys.exit(1)
