#!/usr/bin/python3
# Fresco 屏保密码框（Wayland 原生层壳版，供 Treeland / Deepin 27 使用）
#  - 层壳 OVERLAY 全屏透明窗口：始终盖在 X11 mpv 屏保之上，输入框绝不藏在视频后面
#  - 通过 zwp_keyboard_shortcuts_inhibit_manager_v1 抑制合成器全局快捷键（Super/Alt+Tab 等）
#  - 屏保播放期间保持全屏透明叠加层独占键盘/鼠标，按任意键/点击立刻弹出密码框
#  - 保留与旧版 lock_dialog.py 完全一致的 CMD/RC 文件协议
import os, sys, time, threading, ctypes, collections

# libgtk4-layer-shell 必须在 libwayland 之前加载，否则层壳初始化失败
if os.environ.get("FRESCO_WL_PRELOADED") != "1" and "WAYLAND_DISPLAY" in os.environ:
    os.environ["FRESCO_WL_PRELOADED"] = "1"
    os.environ["LD_PRELOAD"] = "/usr/lib/x86_64-linux-gnu/libgtk4-layer-shell.so.0"
    os.environ.setdefault("GDK_BACKEND", "wayland")
    os.execv(sys.executable, [sys.executable] + sys.argv)

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Gtk4LayerShell', '1.0')
gi.require_version('Pango', '1.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Gtk, Gdk, GLib, Pango, PangoCairo, Gio, Gtk4LayerShell as LS
import cairo as pycairo

avatar = sys.argv[1] if len(sys.argv) > 1 else ""
timeout_sec = int(sys.argv[2]) if len(sys.argv) > 2 else 20
REQUIRE_PASSWORD = os.environ.get("FRESCO_REQUIRE_PASSWORD", "true") == "true"
cur_timeout = timeout_sec
lock_pw = os.environ.get("FRESCO_LOCK_PASSWORD", "")
CMD_FILE = os.environ.get("FRESCO_LOCK_CMD", "/tmp/fresco-screensaver-dlg.cmd")
RC_FILE = os.environ.get("FRESCO_LOCK_RC", "/tmp/fresco-screensaver-dlg.rc")
PID_FILE = os.environ.get("FRESCO_PID_FILE", "/tmp/fresco-video-screensaver.pids")
ACT_FILE = os.environ.get("FRESCO_ACT_FILE", "/tmp/fresco-screensaver.activity")
MOVEPX_FILE = os.environ.get("FRESCO_MOVEPX_FILE", "/tmp/fresco-screensaver.movepx")
import getpass
user = getpass.getuser()
RESULT = 0
last_input = time.time()
busy = False
cur_err = False
VISIBLE = False
UNLOCKING = False
cur_mon = 0
switch_target = None
win = None
inhibitor = None
win_mon = None
last_bump_file = 0.0

# ---- libX11：查询全局光标位置、给 X11 mpv 窗口做透明度淡入淡出 ----
_x11 = ctypes.cdll.LoadLibrary("libX11.so.6")
_x11.XOpenDisplay.restype = ctypes.c_void_p
_x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
_x11.XDefaultRootWindow.restype = ctypes.c_ulong
_x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
_x11.XDefaultScreen.restype = ctypes.c_int
_x11.XDefaultScreen.argtypes = [ctypes.c_void_p]
_x11.XDisplayWidth.restype = ctypes.c_int
_x11.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
_x11.XDisplayHeight.restype = ctypes.c_int
_x11.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
_x11.XQueryPointer.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                               ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                               ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                               ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                               ctypes.POINTER(ctypes.c_uint)]
_x11.XInternAtom.restype = ctypes.c_ulong
_x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
_x11.XGetWindowProperty.argtypes = [
    ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long,
    ctypes.c_int, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
    ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_void_p)]
_x11.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
_x11.XFree.argtypes = [ctypes.c_void_p]
_x11.XFlush.argtypes = [ctypes.c_void_p]
_x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
_x11.XSetErrorHandler.restype = ctypes.c_void_p
_x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
_xerr_cb = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(lambda _d, _e: 0)
_x11.XSetErrorHandler(_xerr_cb)
_xdpy = _x11.XOpenDisplay(os.environ.get("DISPLAY", ":0").encode())
_xroot = _x11.XDefaultRootWindow(_xdpy) if _xdpy else 0
_xscreen = _x11.XDefaultScreen(_xdpy) if _xdpy else 0
_x11_w = _x11.XDisplayWidth(_xdpy, _xscreen) if _xdpy else 0
_x11_h = _x11.XDisplayHeight(_xdpy, _xscreen) if _xdpy else 0
_ATOM_BYPASS = _x11.XInternAtom(_xdpy, b"_NET_WM_BYPASS_COMPOSITOR", 0) if _xdpy else 0
_ATOM_CLIENT_LIST = _x11.XInternAtom(_xdpy, b"_NET_CLIENT_LIST", 0) if _xdpy else 0
_ATOM_CARDINAL = 6
_ATOM_OPACITY = _x11.XInternAtom(_xdpy, b"_NET_WM_WINDOW_OPACITY", 0) if _xdpy else 0
_ATOM_WM_PID = _x11.XInternAtom(_xdpy, b"_NET_WM_PID", 0) if _xdpy else 0

def _get_prop_ulong(w, atom):
    if not _xdpy or not atom:
        return None
    at = ctypes.c_ulong(); af = ctypes.c_int(); n = ctypes.c_ulong(); ba = ctypes.c_ulong(); prop = ctypes.c_void_p()
    rc = _x11.XGetWindowProperty(_xdpy, w, atom, 0, 1, 0, 0, ctypes.byref(at), ctypes.byref(af),
                                 ctypes.byref(n), ctypes.byref(ba), ctypes.byref(prop))
    try:
        if rc == 0 and prop and n.value >= 1 and af.value == 32:
            return ctypes.cast(prop, ctypes.POINTER(ctypes.c_ulong))[0]
        return None
    finally:
        if prop:
            _x11.XFree(prop)

def _client_windows():
    if not _xdpy:
        return []
    at = ctypes.c_ulong(); af = ctypes.c_int(); n = ctypes.c_ulong(); ba = ctypes.c_ulong(); prop = ctypes.c_void_p()
    rc = _x11.XGetWindowProperty(_xdpy, _xroot, _ATOM_CLIENT_LIST, 0, 1024, 0, 0, ctypes.byref(at),
                                 ctypes.byref(af), ctypes.byref(n), ctypes.byref(ba), ctypes.byref(prop))
    out = []
    try:
        if rc == 0 and prop and af.value == 32:
            arr = ctypes.cast(prop, ctypes.POINTER(ctypes.c_ulong))
            out = [arr[i] for i in range(n.value)]
    finally:
        if prop:
            _x11.XFree(prop)
    return out

def _saver_pids():
    out = set()
    try:
        for tok in open(PID_FILE).read().split():
            if tok.isdigit():
                out.add(int(tok))
    except Exception:
        pass
    return out

def _saver_alive():
    for p in _saver_pids():
        if os.path.isdir(f'/proc/{p}'):
            return True
    return False

def saver_wins():
    pids = _saver_pids()
    if not pids or not _xdpy:
        return []
    out = []
    for w in _client_windows():
        wp = _get_prop_ulong(w, _ATOM_WM_PID)
        if wp is not None and int(wp) in pids:
            out.append(w)
    return out

def _set_bypass_one(w, val):
    if not _xdpy:
        return
    arr = (ctypes.c_ulong * 1)(val)
    _x11.XChangeProperty(_xdpy, w, _ATOM_BYPASS, _ATOM_CARDINAL, 32, 0, ctypes.cast(arr, ctypes.c_void_p), 1)

def set_mpv_bypass(val):
    if not _xdpy:
        return
    for w in saver_wins():
        _set_bypass_one(w, val)
    _x11.XFlush(_xdpy)

def _set_win_op(w, val):
    if not _xdpy:
        return
    v = max(0.0, min(1.0, float(val)))
    arr = (ctypes.c_ulong * 1)(int(v * 4294967295.0))
    _x11.XChangeProperty(_xdpy, w, _ATOM_OPACITY, _ATOM_CARDINAL, 32, 0, ctypes.cast(arr, ctypes.c_void_p), 1)

def write_rc(text):
    try:
        with open(RC_FILE + '.tmp', 'w') as f:
            f.write(text)
        os.replace(RC_FILE + '.tmp', RC_FILE)
    except Exception:
        pass

def verify(password):
    if lock_pw:
        return password == lock_pw
    try:
        import PAM
        holder = [password]
        def conv(auth, query_list, userData):
            out = []
            for q, t in query_list:
                if t in (PAM.PAM_PROMPT_ECHO_OFF, PAM.PAM_PROMPT_ECHO_ON):
                    out.append((holder[0], 0))
                else:
                    out.append(('', 0))
            return out
        svc = 'fresco-screensaver' if os.path.isfile('/etc/pam.d/fresco-screensaver') else 'other'
        a = PAM.pam()
        a.start(svc)
        a.set_item(PAM.PAM_USER, user)
        a.set_item(PAM.PAM_CONV, conv)
        a.authenticate()
        if svc != 'fresco-screensaver':
            a.acct_mgmt()
        return True
    except Exception:
        return False

# ---- Wayland 快捷键抑制（zwp_keyboard_shortcuts_inhibit_manager_v1） ----
class _WlInterface(ctypes.Structure):
    pass
_WlInterface._fields_ = [("name", ctypes.c_char_p), ("version", ctypes.c_int), ("method_count", ctypes.c_int),
                         ("methods", ctypes.c_void_p), ("event_count", ctypes.c_int), ("events", ctypes.c_void_p)]
class _WlMessage(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("signature", ctypes.c_char_p), ("types", ctypes.c_void_p)]

_libwl = ctypes.CDLL("libwayland-client.so.0")
_libwl.wl_proxy_marshal_flags.restype = ctypes.c_void_p
_libwl.wl_proxy_add_listener.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
_libwl.wl_display_flush.argtypes = [ctypes.c_void_p]
_libwl.wl_display_flush.restype = ctypes.c_int
_libwl.wl_proxy_destroy.argtypes = [ctypes.c_void_p]
_libgtk = ctypes.CDLL("libgtk-4.so.1")
_libgtk.gdk_wayland_display_get_wl_display.restype = ctypes.c_void_p
_libgtk.gdk_wayland_display_get_wl_display.argtypes = [ctypes.c_void_p]
_libgtk.gdk_wayland_surface_get_wl_surface.restype = ctypes.c_void_p
_libgtk.gdk_wayland_surface_get_wl_surface.argtypes = [ctypes.c_void_p]
_libgtk.gdk_wayland_seat_get_wl_seat.restype = ctypes.c_void_p
_libgtk.gdk_wayland_seat_get_wl_seat.argtypes = [ctypes.c_void_p]
_pyapi = ctypes.pythonapi
_pyapi.PyCapsule_GetPointer.restype = ctypes.c_void_p
_pyapi.PyCapsule_GetPointer.argtypes = [ctypes.py_object, ctypes.c_char_p]
def _gptr(obj):
    return _pyapi.PyCapsule_GetPointer(obj.__gpointer__, None)

_EMPTY_TYPES = (ctypes.c_void_p * 1)(None)
_INHIB_EVENTS = (_WlMessage * 2)(
    _WlMessage(b"active", b"", ctypes.cast(ctypes.byref(_EMPTY_TYPES), ctypes.c_void_p)),
    _WlMessage(b"inactive", b"", ctypes.cast(ctypes.byref(_EMPTY_TYPES), ctypes.c_void_p)),
)
_INHIB_METHODS = (_WlMessage * 1)(_WlMessage(b"destroy", b"", ctypes.cast(ctypes.byref(_EMPTY_TYPES), ctypes.c_void_p)))
_INHIB_IFACE = _WlInterface(b"zwp_keyboard_shortcuts_inhibitor_v1", 1, 1,
    ctypes.cast(ctypes.byref(_INHIB_METHODS), ctypes.c_void_p), 2, ctypes.cast(ctypes.byref(_INHIB_EVENTS), ctypes.c_void_p))
_MGR_TYPES = (ctypes.c_void_p * 3)(
    ctypes.addressof(_INHIB_IFACE),
    ctypes.addressof(ctypes.c_byte.in_dll(_libwl, "wl_surface_interface")),
    ctypes.addressof(ctypes.c_byte.in_dll(_libwl, "wl_seat_interface")))
_MGR_METHODS = (_WlMessage * 2)(
    _WlMessage(b"destroy", b"", ctypes.cast(ctypes.byref(_EMPTY_TYPES), ctypes.c_void_p)),
    _WlMessage(b"inhibit", b"noo", ctypes.cast(ctypes.byref(_MGR_TYPES), ctypes.c_void_p)),
)
_MGR_IFACE = _WlInterface(b"zwp_keyboard_shortcuts_inhibit_manager_v1", 1, 2,
    ctypes.cast(ctypes.byref(_MGR_METHODS), ctypes.c_void_p), 0, None)

_ACTIVE_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
_INACTIVE_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
@_ACTIVE_CB
def _on_inhib_active(data, proxy):
    print('wl_dialog: 快捷键抑制已生效(active)', flush=True)
@_INACTIVE_CB
def _on_inhib_inactive(data, proxy):
    print('wl_dialog: 快捷键抑制已解除(inactive)', flush=True)
class _InhibListener(ctypes.Structure):
    _fields_ = [("active", _ACTIVE_CB), ("inactive", _INACTIVE_CB)]
_inhib_listener = _InhibListener(_on_inhib_active, _on_inhib_inactive)
_REG_GLOBAL = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32)
_REG_REMOVE = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32)
class _RegListener(ctypes.Structure):
    _fields_ = [("global_", _REG_GLOBAL), ("global_remove", _REG_REMOVE)]
_wl_state = {"reg": None, "mgr_global": None, "mgr": None, "wl_display": None, "wl_seat": None, "globals": [], "listener_ref": None}
@_REG_GLOBAL
def _on_reg_global(data, reg, name, iface, ver):
    _wl_state["globals"].append((name, iface.decode(errors='ignore'), ver))
    if iface == b"zwp_keyboard_shortcuts_inhibit_manager_v1":
        if _wl_state["mgr"] is None:
            m = _libwl.wl_proxy_marshal_flags(ctypes.c_void_p(reg), 0, ctypes.byref(_MGR_IFACE), 1, 0,
                                              name, b"zwp_keyboard_shortcuts_inhibit_manager_v1", 1, None)
            _wl_state["mgr"] = m
            print('wl_dialog: 已绑定快捷键抑制管理器', hex(m or 0), flush=True)
        # 全局出现时如正需要，由 ensure_inhibitor 重试绑定当前窗口
        GLib.idle_add(_try_bind_inhibitor)
@_REG_REMOVE
def _on_reg_remove(data, reg, name):
    pass
_reg_listener = _RegListener(_on_reg_global, _on_reg_remove)
_wl_keep = []

def _init_wayland_registry():
    if _wl_state["reg"] is not None:
        return
    disp = Gdk.Display.get_default()
    if disp is None:
        return
    wl_disp = _libgtk.gdk_wayland_display_get_wl_display(_gptr(disp))
    if not wl_disp:
        return
    _wl_state["wl_display"] = wl_disp
    seat = disp.get_default_seat()
    if seat is not None:
        _wl_state["wl_seat"] = _libgtk.gdk_wayland_seat_get_wl_seat(_gptr(seat))
    reg_iface = ctypes.c_byte.in_dll(_libwl, "wl_registry_interface")
    reg = _libwl.wl_proxy_marshal_flags(ctypes.c_void_p(wl_disp), 1, ctypes.byref(reg_iface), 1, 0, None)
    if not reg:
        return
    _libwl.wl_proxy_add_listener(ctypes.c_void_p(reg), ctypes.byref(_reg_listener), None)
    _libwl.wl_display_flush(ctypes.c_void_p(wl_disp))
    _wl_state["reg"] = reg
    _wl_state["listener_ref"] = _reg_listener

def destroy_inhibitor():
    global inhibitor
    if inhibitor:
        try:
            _libwl.wl_proxy_marshal_flags(ctypes.c_void_p(inhibitor), 0, None, 1, 1)
        except Exception:
            pass
        try:
            _libwl.wl_display_flush(ctypes.c_void_p(_wl_state["wl_display"]))
        except Exception:
            pass
        inhibitor = None

def _try_bind_inhibitor():
    global inhibitor
    if not win or _wl_state.get("mgr") is None or inhibitor:
        return False
    surf = win.get_surface()
    if surf is None or not _wl_state.get("wl_seat"):
        return False
    wl_surf = _libgtk.gdk_wayland_surface_get_wl_surface(_gptr(surf))
    if not wl_surf:
        return False
    inh = _libwl.wl_proxy_marshal_flags(ctypes.c_void_p(_wl_state["mgr"]), 1, ctypes.byref(_INHIB_IFACE), 1, 0,
                                        None, ctypes.c_void_p(wl_surf), ctypes.c_void_p(_wl_state["wl_seat"]))
    if not inh:
        return False
    _libwl.wl_proxy_add_listener(ctypes.c_void_p(inh), ctypes.byref(_inhib_listener), None)
    _libwl.wl_display_flush(ctypes.c_void_p(_wl_state["wl_display"]))
    inhibitor = inh
    _wl_keep.extend([inh])
    print('wl_dialog: 已为当前层壳窗口创建快捷键抑制器', flush=True)
    return False

# ---- 显示器与全局鼠标位置（GTK Wayland 逻辑坐标） ----
display = Gdk.Display.get_default()
_monitors = []
_logical_bounds = (0, 0, 0, 0)

def refresh_monitors():
    global _monitors, _logical_bounds
    mons = display.get_monitors()
    out = []
    for i in range(mons.get_n_items()):
        m = mons.get_item(i)
        g = m.get_geometry()
        out.append((m, g.x, g.y, g.width, g.height))
    _monitors = out
    if out:
        x0 = min(m[1] for m in out); y0 = min(m[2] for m in out)
        x1 = max(m[1] + m[3] for m in out); y1 = max(m[2] + m[4] for m in out)
        _logical_bounds = (x0, y0, x1 - x0, y1 - y0)

def mon_count():
    return len(_monitors)

def mon_geometry(idx):
    idx = max(0, min(idx, len(_monitors) - 1))
    return _monitors[idx][1:]

def x_root_pointer():
    if not _xdpy:
        return None
    rr = ctypes.c_ulong(); cr = ctypes.c_ulong()
    rx = ctypes.c_int(); ry = ctypes.c_int(); wx = ctypes.c_int(); wy = ctypes.c_int(); m = ctypes.c_uint()
    try:
        _x11.XQueryPointer(_xdpy, _xroot, ctypes.byref(rr), ctypes.byref(cr),
                           ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(wx), ctypes.byref(wy), ctypes.byref(m))
        return (rx.value, ry.value)
    except Exception:
        return None

def pointer_logical():
    p = x_root_pointer()
    if p is None or not _x11_w or not _x11_h or not _logical_bounds[2]:
        return None
    x0, y0, lw, lh = _logical_bounds
    return (x0 + p[0] * lw / _x11_w, y0 + p[1] * lh / _x11_h)

def monitor_at_point(px, py):
    for i, (m, x, y, w, h) in enumerate(_monitors):
        if x <= px < x + w and y <= py < y + h:
            return i
    if _monitors:
        # 落在缝隙/边界时选最近中心
        best = min(range(len(_monitors)), key=lambda i: abs(px - (_monitors[i][1] + _monitors[i][3] / 2)) + abs(py - (_monitors[i][2] + _monitors[i][4] / 2)))
        return best
    return 0

def monitor_index():
    p = pointer_logical()
    if p is not None and _monitors:
        return monitor_at_point(p[0], p[1])
    return cur_mon if _monitors else 0

def font_scales(m_idx):
    _, _, W, H = mon_geometry(m_idx)
    size = max(160, min(240, int(min(W, H) * 0.17)))
    return max(22, int(size * 0.11)), max(16, int(size * 0.085))

def placement(m_idx):
    _, _, W, H = mon_geometry(m_idx)
    size = max(160, min(240, int(min(W, H) * 0.17)))
    base_y = (H // 2 - int(size * 0.62)) + size // 2 + 14 + 20
    date_y = base_y + int(size * 0.72)
    date_bottom = date_y + int(size * 0.10) * 1.7
    top = min(int(date_bottom + size * 0.28), H - 250)
    return W, H, max(20, top)

# ---- 文字描边浮层控件（GTK4 DrawingArea + PangoCairo） ----
class TextFloat(Gtk.DrawingArea):
    def __init__(self, text, font_px, color, bold=False, outline=3, max_w=None):
        super().__init__()
        self.max_w = max_w
        self.text = text
        self.font_px = font_px
        self.color = color
        self.bold = bold
        self.outline = outline
        self.set_draw_func(self._draw)
        self.update_size()

    def _layout(self, cr):
        layout = PangoCairo.create_layout(cr)
        fd = Pango.FontDescription()
        fd.set_family('Noto Sans CJK SC')
        fd.set_weight(Pango.Weight.BOLD if self.bold else Pango.Weight.NORMAL)
        fd.set_absolute_size(self.font_px * Pango.SCALE)
        layout.set_font_description(fd)
        layout.set_text(self.text, -1)
        return layout

    def update_size(self):
        try:
            surface = pycairo.ImageSurface(pycairo.FORMAT_ARGB32, 8, 8)
            cr = pycairo.Context(surface)
            layout = self._layout(cr)
            ext = layout.get_pixel_extents()[1]
            while self.max_w and ext.width + self.outline * 2 + 12 > self.max_w and self.font_px > 12:
                self.font_px -= 1
                layout = self._layout(cr)
                ext = layout.get_pixel_extents()[1]
            self.set_size_request(max(1, ext.width + self.outline * 2 + 6),
                                  max(1, ext.height + self.outline + 6))
        except Exception:
            pass
        self.queue_draw()

    def set_content(self, text, color=None, bold=None, font_px=None):
        self.text = text
        if color is not None:
            self.color = color
        if bold is not None:
            self.bold = bold
        if font_px is not None:
            self.font_px = font_px
        self.update_size()

    def _draw(self, widget, cr, width, height):
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        layout = self._layout(cr)
        ext = layout.get_pixel_extents()[1]
        ox = max(0.0, (width - ext.width) / 2.0 - ext.x)
        oy = max(0.0, (height - ext.height) / 2.0 - ext.y)
        cr.save()
        cr.translate(ox, oy)
        PangoCairo.layout_path(cr, layout)
        cr.set_source_rgba(0, 0, 0, 0.85)
        cr.set_line_width(self.outline)
        cr.set_line_join(pycairo.LINE_JOIN_ROUND)
        cr.stroke_preserve()
        cr.set_source_rgba(*self.color)
        cr.fill()
        cr.restore()

CSS = """
window.overlay { background-color: transparent; }
.holder { background-color: transparent; }
.entry {
    background-image: none;
    background-color: rgba(38, 26, 50, 0.80);
    color: #ffffff;
    caret-color: #ffd6e7;
    border: 2px solid #ffc2da;
    border-radius: 24px;
    padding: 10px 24px;
    font-size: 25px;
    min-height: 34px;
    box-shadow: none;
    text-shadow: none;
}
.entry:focus {
    background-image: none;
    background-color: rgba(38, 26, 50, 0.88);
    border-color: #ff8fb8;
    box-shadow: none;
}
.entry:disabled {
    background-image: none;
    background-color: rgba(38, 26, 50, 0.6);
}
"""
_styles_loaded = False
def load_css():
    global _styles_loaded
    if _styles_loaded:
        return
    prov = Gtk.CssProvider()
    prov.load_from_data(CSS.encode())
    Gtk.StyleContext.add_provider_for_display(display, prov, 800)
    _styles_loaded = True

DEFAULT_STATUS = '输入小秘密，按回车解锁 ~'
ENTRY_W = 460
WIN_W = 600
cur_timeout = max(5, int(timeout_sec or 20))
status = None
tip = None
entry = None
holder = None
st_px = 22
tip_px = 16

def build_ui():
    global entry, status, tip, holder
    holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    holder.add_css_class('holder')
    holder.set_halign(Gtk.Align.CENTER)
    holder.set_valign(Gtk.Align.START)
    entry = Gtk.Entry()
    entry.set_visibility(False)
    entry.set_alignment(0.5)
    entry.set_can_focus(True)
    entry.set_size_request(ENTRY_W, -1)
    entry.add_css_class('entry')
    entry.connect('activate', check)
    holder.append(entry)
    status = TextFloat(DEFAULT_STATUS, st_px, (1.0, 0.94, 0.97, 1.0), bold=True, outline=3.5, max_w=WIN_W - 40)
    status.set_margin_top(18)
    holder.append(status)
    tip = TextFloat(f'按 Esc 或发呆 {cur_timeout} 秒，就悄悄溜回去啦 ~', tip_px,
                    (1.0, 0.92, 0.95, 1.0), bold=False, outline=3, max_w=WIN_W - 40)
    tip.set_margin_top(10)
    holder.append(tip)

def touch(*a):
    global last_input
    last_input = time.time()

def set_status(text, error=False):
    global cur_err
    cur_err = error
    spx, _ = font_scales(cur_mon)
    status.set_content(text, (1.0, 0.56, 0.72, 1.0) if error else (1.0, 0.94, 0.97, 1.0),
                       bold=error, font_px=max(16, spx - 2) if error else spx)

def apply_geometry(m_idx):
    global cur_mon, st_px, tip_px
    cur_mon = m_idx
    W, H, top_off = placement(m_idx)
    st_px, tip_px = font_scales(m_idx)
    holder.set_margin_top(top_off)
    tip.set_content(f'按 Esc 或发呆 {cur_timeout} 秒，就悄悄溜回去啦 ~', font_px=tip_px)
    status.set_content(status.text, font_px=max(16, st_px - (2 if cur_err else 0)))

# ---- 键盘/鼠标事件（层壳窗口全屏接收） ----
_motion_pts = collections.deque()

def bump_activity():
    global last_bump_file
    now = time.time()
    if now - last_bump_file < 0.05:
        return
    last_bump_file = now
    try:
        with open(ACT_FILE, 'w') as f:
            f.write(str(int(now * 1000)))
    except Exception:
        pass

def get_move_px():
    try:
        return float(open(MOVEPX_FILE).read().strip())
    except Exception:
        return 60.0

def record_motion(lx, ly):
    now = time.time()
    _motion_pts.append((now, lx, ly))
    while _motion_pts and now - _motion_pts[0][0] > 0.3:
        _motion_pts.popleft()
    path = 0.0
    for i in range(1, len(_motion_pts)):
        path += ((_motion_pts[i][1] - _motion_pts[i - 1][1]) ** 2 +
                 (_motion_pts[i][2] - _motion_pts[i - 1][2]) ** 2) ** 0.5
    if path >= get_move_px():
        _motion_pts.clear()
        _motion_pts.append((now, lx, ly))
        on_activity('move')

def on_activity(kind):
    bump_activity()
    if UNLOCKING or not _saver_alive():
        return
    if not VISIBLE:
        if REQUIRE_PASSWORD:
            if kind == 'motion' and anim_state['mode'] == 'out':
                return
            show_dialog(cur_timeout)
    else:
        touch()

def on_win_key(ctl, keyval, keycode, state):
    if UNLOCKING:
        return True
    touch()
    if not VISIBLE and anim_state['mode'] != 'out':
        if keyval == Gdk.KEY_Escape:
            return True
        print(f'wl_dialog: 键唤醒 keyval={keyval}', flush=True)
        on_activity('key')
        return True
    if anim_state['mode'] == 'out':
        if keyval == Gdk.KEY_Escape:
            return True
        show_dialog(cur_timeout)
        return False
    if keyval == Gdk.KEY_Escape:
        print('wl_dialog: Esc 取消', flush=True)
        hide_dialog(notify=True)
        return True
    if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter):
        check()
        return True
    return False

def on_win_motion(ctl, x, y):
    if win is None or win_mon is None:
        return
    _, gx, gy, gw, gh = _monitors[win_mon] if win_mon < len(_monitors) else (None, 0, 0, 1, 1)
    lx, ly = gx + x, gy + y
    if not VISIBLE:
        record_motion(lx, ly)
    else:
        touch()
        # 鼠标在当前屏内移动，确保跟随目标就是本屏
        global switch_target
        if switch_target is not None and switch_target != win_mon:
            switch_target = win_mon

def on_win_click(gesture, n_press, x, y):
    touch()
    if UNLOCKING:
        return True
    if not VISIBLE:
        on_activity('click')
        return True
    if entry is not None:
        entry.grab_focus()
    return False

def setup_window_controllers(w):
    kc = Gtk.EventControllerKey()
    kc.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    kc.connect('key-pressed', on_win_key)
    w.add_controller(kc)
    mc = Gtk.EventControllerMotion()
    mc.connect('motion', on_win_motion)
    w.add_controller(mc)
    gc = Gtk.GestureClick()
    gc.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    gc.connect('pressed', on_win_click)
    w.add_controller(gc)

def _set_wl_cursor(show):
    if win is None:
        return
    try:
        c = Gdk.Cursor.new_from_name('default' if show else 'none', None)
        if c is not None:
            win.set_cursor(c)
    except Exception:
        pass

def create_overlay_window(m_idx):
    global win, win_mon, holder
    load_css()
    if holder is None:
        build_ui()
    win_mon = m_idx
    w = Gtk.ApplicationWindow(application=app)
    w.add_css_class('overlay')
    w.set_decorated(False)
    w.set_child(holder)
    LS.init_for_window(w)
    LS.set_layer(w, LS.Layer.OVERLAY)
    for e in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
        LS.set_anchor(w, e, True)
    LS.set_exclusive_zone(w, -1)
    LS.set_keyboard_mode(w, LS.KeyboardMode.EXCLUSIVE)
    LS.set_namespace(w, 'fresco-screensaver')
    if _monitors:
        LS.set_monitor(w, _monitors[m_idx][0])
    setup_window_controllers(w)
    w.set_opacity(1.0)
    w.present()
    win = w
    apply_geometry(m_idx)
    holder.set_visible(VISIBLE)
    _set_wl_cursor(VISIBLE)
    w.connect('map', _on_window_map)
    w.connect('unmap', _on_window_unmap)
    print(f'wl_dialog: 创建层壳叠加窗口 screen={m_idx}', flush=True)
    return w

def _on_window_map(w):
    _init_wayland_registry()
    GLib.timeout_add(60, _try_bind_inhibitor)

def _on_window_unmap(w):
    destroy_inhibitor()

def destroy_overlay_window():
    global win, win_mon
    destroy_inhibitor()
    if win is not None:
        try:
            win.set_child(None)
            win.destroy()
        except Exception:
            pass
    win = None
    win_mon = None

def switch_to_monitor(m_idx):
    global switch_target, cur_mon, win, win_mon
    if not _saver_alive() or not REQUIRE_PASSWORD:
        return
    if win is None:
        create_overlay_window(m_idx)
        return
    if win_mon == m_idx:
        return
    # 保持 holder（连同输入内容和焦点）迁移到新显示器的新层壳窗口
    old = win
    was_focus = entry is not None and entry.has_focus()
    destroy_inhibitor()
    try:
        old.set_child(None)
    except Exception:
        pass
    win = None
    create_overlay_window(m_idx)
    if VISIBLE and entry is not None:
        entry.grab_focus()
        _set_wl_cursor(True)
    try:
        old.destroy()
    except Exception:
        pass
    print(f'wl_dialog: 切换层壳窗口到屏幕 {m_idx}', flush=True)

def ensure_overlay():
    alive = _saver_alive()
    if alive and REQUIRE_PASSWORD:
        if win is None:
            cur_mon = monitor_index()
            create_overlay_window(cur_mon)
        elif inhibitor is None:
            _init_wayland_registry()
            _try_bind_inhibitor()
    else:
        if win is not None:
            destroy_overlay_window()
    return True

# ---- 淡入/淡出动画 ----
anim_state = {'gen': 0, 'mode': None, 'op': 1.0, 'start': 0.0, 'from': 1.0, 'fade_pos': None, 'fade_ts': 0.0}
FADE_IN_SEC = 0.22
FADE_OUT_SEC = 0.19
SWITCH_OUT_SEC = 0.15
UNLOCK_FADE_SEC = 0.62
SAVER_IN_SEC = 0.4

def _ease_io(t):
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2

def _set_op(val):
    anim_state['op'] = max(0.0, min(1.0, val))
    try:
        if win is not None:
            win.set_opacity(anim_state['op'])
    except Exception:
        pass

def _finish_hide_cleanup():
    try:
        if holder is not None:
            holder.set_visible(False)
        if entry is not None:
            entry.set_text('')
            entry.set_sensitive(True)
        set_status(DEFAULT_STATUS, False)
        _set_op(1.0)
        _set_wl_cursor(False)
        anim_state['mode'] = None
    except Exception:
        pass

def _fade_step(gen, mode):
    if gen != anim_state['gen'] or anim_state['mode'] != mode:
        return False
    dur = FADE_IN_SEC if mode == 'in' else (SWITCH_OUT_SEC if mode == 'switch_out' else FADE_OUT_SEC)
    t = min(1.0, (time.time() - anim_state['start']) / dur)
    f0 = anim_state['from']
    if mode == 'in':
        e = 1.0 - (1.0 - t) ** 3
        _set_op(f0 + (1.0 - f0) * e)
    elif mode == 'switch_out':
        _set_op(f0 * (1.0 - _ease_io(t)))
    else:
        e = _ease_io(t)
        _set_op(f0 * (1.0 - e))
    if t >= 1.0:
        if mode == 'out':
            _finish_hide_cleanup()
        else:
            anim_state['mode'] = None
        return False
    return True

def _start_fade(mode, from_op=None):
    anim_state['gen'] += 1
    gen = anim_state['gen']
    anim_state['mode'] = mode
    anim_state['start'] = time.time()
    anim_state['from'] = anim_state['op'] if from_op is None else from_op
    GLib.timeout_add(13, _fade_step, gen, mode)

def show_dialog(tsec):
    global VISIBLE, busy, cur_timeout, cur_mon, last_input, switch_target
    if UNLOCKING or not _saver_alive() or not REQUIRE_PASSWORD:
        return False
    if anim_state['mode'] == 'out' and win is not None:
        last_input = time.time()
        VISIBLE = True
        busy = False
        holder.set_visible(True)
        if entry is not None:
            entry.grab_focus()
        _start_fade('in')
        write_rc('shown')
        print(f'wl_dialog: 淡出被打断，反向淡入 {time.time():.3f}', flush=True)
        return False
    if VISIBLE and anim_state['mode'] == 'in':
        return False
    cur_timeout = max(5, int(tsec)) if tsec else max(5, int(timeout_sec or 20))
    last_input = time.time()
    busy = False
    target = monitor_index()
    if win is None or win_mon != target:
        switch_to_monitor(target)
    if win is None:
        return False
    cur_mon = target
    apply_geometry(cur_mon)
    if entry is not None:
        entry.set_sensitive(True)
        entry.set_text('')
    set_status(DEFAULT_STATUS, False)
    holder.set_visible(True)
    _set_op(0.0)
    if entry is not None:
        entry.grab_focus()
    VISIBLE = True
    _start_fade('in', from_op=0.0)
    write_rc('shown')
    print(f'wl_dialog: 淡入显示在屏幕 {cur_mon} {time.time():.3f}', flush=True)
    _set_wl_cursor(True)
    return False

def hide_dialog(notify=True):
    global VISIBLE, busy, switch_target
    if UNLOCKING or anim_state['mode'] == 'out' or not VISIBLE:
        return False
    VISIBLE = False
    switch_target = None
    busy = False
    try:
        if entry is not None:
            entry.set_text('')
        set_status(DEFAULT_STATUS, False)
    except Exception:
        pass
    p = pointer_logical()
    anim_state['fade_pos'] = p
    anim_state['fade_ts'] = time.time()
    if notify:
        write_rc('cancel')
    _start_fade('out')
    print(f'wl_dialog: 开始淡出隐藏 {time.time():.3f}', flush=True)
    return False

def on_result(ok):
    global busy
    if UNLOCKING:
        return False
    if not VISIBLE:
        busy = False
        try:
            if entry is not None:
                entry.set_sensitive(True)
        except Exception:
            pass
        return False
    if ok:
        print(f'wl_dialog: {time.time():.3f} 密码验证通过', flush=True)
        return start_unlock_fade()
    busy = False
    print(f'wl_dialog: {time.time():.3f} 密码验证失败', flush=True)
    if entry is not None:
        entry.set_text('')
    set_status('唔…密码好像不对呢 (｡•́︿•̀｡) 再试一次吧', True)
    touch()
    if entry is not None:
        entry.grab_focus()
    return False

def check(*a):
    global busy
    touch()
    if UNLOCKING or busy or not VISIBLE or entry is None:
        return
    pw = entry.get_text()
    if not pw:
        set_status('先输入小秘密呀 ~', True)
        if entry is not None:
            entry.grab_focus()
        return
    busy = True
    print(f'wl_dialog: {time.time():.3f} 开始验证', flush=True)
    set_status('正在验证…')
    entry.set_sensitive(False)

    def worker():
        ok = False
        try:
            ok = bool(verify(pw))
        except Exception:
            ok = False

        def done():
            if entry is not None:
                entry.set_sensitive(True)
            return on_result(ok)
        GLib.idle_add(done)
    threading.Thread(target=worker, daemon=True).start()

def start_unlock_fade():
    global UNLOCKING, VISIBLE, busy
    UNLOCKING = True
    VISIBLE = False
    busy = True
    anim_state['gen'] += 1
    anim_state['mode'] = 'unlock_out'
    wins = saver_wins()
    for w in wins:
        _set_bypass_one(w, 0)
    if _xdpy:
        _x11.XFlush(_xdpy)
    from_op = anim_state['op']
    t_start = time.time()
    write_rc('unlocking')
    print(f'wl_dialog: 密码正确，整个画面渐隐开始 {time.time():.3f}', flush=True)

    def step():
        t = min(1.0, (time.time() - t_start) / UNLOCK_FADE_SEC)
        e = _ease_io(t)
        _set_op(from_op * (1.0 - e))
        for w in wins:
            _set_win_op(w, 1.0 - e)
        if _xdpy:
            _x11.XFlush(_xdpy)
        if t >= 1.0:
            write_rc('ok')
            destroy_inhibitor()
            app.quit()
            return False
        return True
    GLib.timeout_add(16, step)
    return False

saver_fade = {'gen': 0, 'mode': None, 'start': 0.0, 'wins': [], 'tries': 0}
def start_saver_fade_in():
    saver_fade['gen'] += 1
    gen = saver_fade['gen']
    saver_fade['tries'] = 0
    saver_fade['mode'] = 'wait'
    GLib.timeout_add(30, _saver_in_poll, gen)
    return False

def _saver_in_poll(gen):
    if gen != saver_fade['gen']:
        return False
    wins = saver_wins()
    n_expect = max(1, len(_saver_pids()))
    saver_fade['tries'] += 1
    for w in wins:
        _set_bypass_one(w, 0)
        _set_win_op(w, 0.0)
    if _xdpy:
        _x11.XFlush(_xdpy)
    if len(wins) < n_expect and saver_fade['tries'] < 80:
        return True
    if not wins:
        if saver_fade['tries'] < 80:
            return True
        saver_fade['mode'] = None
        return False
    saver_fade['wins'] = wins
    saver_fade['start'] = time.time()
    saver_fade['mode'] = 'in'
    print(f'wl_dialog: saver fade-in 开始 {len(wins)} 屏 {time.time():.3f}', flush=True)
    GLib.timeout_add(16, _saver_fade_step, gen)
    return False

def _saver_fade_step(gen):
    if gen != saver_fade['gen'] or saver_fade['mode'] != 'in':
        return False
    t = min(1.0, (time.time() - saver_fade['start']) / SAVER_IN_SEC)
    e = 1.0 - (1.0 - t) * (1.0 - t)
    for w in saver_fade['wins']:
        _set_win_op(w, e)
    if _xdpy:
        _x11.XFlush(_xdpy)
    if t >= 1.0:
        saver_fade['mode'] = None
        return False
    return True

# ---- 鼠标跟踪 / 唤醒动画打断 / 定时器 ----
def follow_pointer():
    global switch_target
    if not _saver_alive():
        _motion_pts.clear()
        return True
    p = pointer_logical()
    if p is None:
        return True
    if VISIBLE:
        m = monitor_at_point(p[0], p[1])
        mode = anim_state['mode']
        if m != cur_mon and mode not in ('out', 'unlock_out', 'switch_out'):
            switch_target = m
            touch()
            switch_to_monitor(m)
        elif m == cur_mon:
            switch_target = None
    else:
        record_motion(p[0], p[1])
    return True

def anim_watch():
    if anim_state['mode'] == 'out' and time.time() - anim_state.get('fade_ts', 0) > 0.06:
        p = pointer_logical()
        p0 = anim_state.get('fade_pos')
        if p and p0 and _saver_alive() and ((p[0] - p0[0]) ** 2 + (p[1] - p0[1]) ** 2) ** 0.5 >= 35:
            show_dialog(cur_timeout)
    return True

def tick():
    if VISIBLE and time.time() - last_input >= cur_timeout:
        hide_dialog(notify=True)
    return True

def keep_mpv_composited():
    if _saver_pids():
        set_mpv_bypass(0)
    return True

def refresh_monitors_periodic():
    refresh_monitors()
    return True

# ---- 与守护进程的 CMD/RC 协议 ----
cmd_state = {'seq': None}
def _read_cmd():
    try:
        with open(CMD_FILE, "r") as f:
            return f.read().strip().split()
    except Exception:
        return []

_init_parts = _read_cmd()
if _init_parts:
    try:
        cmd_state['seq'] = int(_init_parts[0])
    except Exception:
        pass

def poll_cmd():
    parts = _read_cmd()
    if len(parts) < 2:
        return True
    try:
        seq = int(parts[0])
    except Exception:
        return True
    if cmd_state['seq'] is None:
        cmd_state['seq'] = seq
        return True
    if seq == cmd_state['seq']:
        return True
    cmd_state['seq'] = seq
    action = parts[1]
    if action == 'show':
        tsec = timeout_sec
        if len(parts) >= 3:
            try:
                tsec = int(parts[2])
            except Exception:
                pass
        if not VISIBLE and not UNLOCKING:
            show_dialog(tsec)
    elif action == 'hide':
        hide_dialog(notify=False)
    elif action == 'saver_in':
        start_saver_fade_in()
    return True

class LockApp(Gtk.Application):
    def do_activate(self):
        global cur_mon, st_px, tip_px, win
        self.hold()
        refresh_monitors()
        cur_mon = monitor_index()
        st_px, tip_px = font_scales(cur_mon)
        load_css()
        ensure_overlay()
        GLib.timeout_add(30, poll_cmd)
        GLib.timeout_add(80, follow_pointer)
        GLib.timeout_add(25, anim_watch)
        GLib.timeout_add(250, tick)
        GLib.timeout_add(100, ensure_overlay)
        GLib.timeout_add(500, keep_mpv_composited)
        GLib.timeout_add(1000, refresh_monitors_periodic)
        print('wl_dialog: 启动完成', flush=True)

import signal as _signal, atexit as _atexit
def _cleanup_exit():
    try:
        destroy_inhibitor()
    except Exception:
        pass
_atexit.register(_cleanup_exit)
for _sig in (_signal.SIGTERM, _signal.SIGINT, _signal.SIGHUP):
    try:
        _signal.signal(_sig, lambda s, f: (_cleanup_exit(), os._exit(0)))
    except Exception:
        pass

app = LockApp(application_id='org.fresco.LockDialogWayland', flags=Gio.ApplicationFlags.NON_UNIQUE)
app.run(None)
sys.exit(0)
