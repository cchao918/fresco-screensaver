#!/usr/bin/python3
# 悬浮风锁屏密码输入（常驻进程版，由 fresco-screensaver.sh 守护进程拉起）：
#  - 启动后一直在后台待命，窗口预先在屏幕外渲染好透明首帧，收到 show 指令毫秒级移上屏
#  - 无卡片/文字黑底，输入框与提示字直接浮在屏保画面上（日期下方）
#  - 跟随鼠标：鼠标移到哪块屏幕，输入框就跟到哪块屏幕
#  - 回车提交；PAM 放后台线程；Esc/超时只是隐藏回待命状态，不退出进程（下次弹出零启动开销）
#  - 密码正确：写入 RC 文件 'ok' 并退出进程（守护进程解锁桌面后会重新拉起待命进程）
# 通信协议：
#  CMD 文件每行/内容： "<seq> show <timeout_sec>" 或 "<seq> hide"
#  RC 文件（原子写入）： "ok"（密码正确） 或 "cancel"（用户 Esc / 超时隐藏）
import sys, os, getpass, time, threading, ctypes
import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('Pango', '1.0')
gi.require_version('PangoCairo', '1.0')
gi.require_version('Gio', '2.0')
from gi.repository import Gtk, Gdk, Gio, GLib, Pango, PangoCairo
import cairo as pycairo

avatar = sys.argv[1] if len(sys.argv) > 1 else ""
timeout_sec = int(sys.argv[2]) if len(sys.argv) > 2 else 20
REQUIRE_PASSWORD = os.environ.get("FRESCO_REQUIRE_PASSWORD", "true") == "true"
cur_timeout = timeout_sec
lock_pw = os.environ.get("FRESCO_LOCK_PASSWORD", "")
CMD_FILE = os.environ.get("FRESCO_LOCK_CMD", "/tmp/fresco-screensaver-dlg.cmd")
RC_FILE = os.environ.get("FRESCO_LOCK_RC", "/tmp/fresco-screensaver-dlg.rc")
PID_FILE = os.environ.get("FRESCO_PID_FILE", "/tmp/fresco-video-screensaver.pids")
user = getpass.getuser()
RESULT = 0
last_input = time.time()
busy = False
cur_err = False
VISIBLE = False

# ---- libX11：根坐标、焦点、置顶、直接改 _NET_WM_BYPASS_COMPOSITOR（免 fork 外部命令） ----
_x11 = ctypes.cdll.LoadLibrary("libX11.so.6")
_x11.XOpenDisplay.restype = ctypes.c_void_p
_x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
_x11.XDefaultRootWindow.restype = ctypes.c_ulong
_x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
_x11.XQueryPointer.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                               ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                               ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                               ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                               ctypes.POINTER(ctypes.c_uint)]
_x11.XSetInputFocus.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
_x11.XGetInputFocus.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int)]
_x11.XRaiseWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
_x11.XMoveWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int]
_x11.XFlush.argtypes = [ctypes.c_void_p]
_x11.XGrabKeyboard.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
_x11.XGrabKeyboard.restype = ctypes.c_int
_x11.XUngrabKeyboard.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
_x11.XPending.argtypes = [ctypes.c_void_p]
_x11.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_x11.XLookupString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]
_x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
_x11.XInternAtom.restype = ctypes.c_ulong
_x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
_x11.XGetWindowProperty.argtypes = [
    ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long,
    ctypes.c_int, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
    ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_void_p)]
_x11.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
_x11.XFree.argtypes = [ctypes.c_void_p]
_x11.XSetErrorHandler.restype = ctypes.c_void_p
_x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
_xerr_cb = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(lambda _d, _e: 0)
_x11.XSetErrorHandler(_xerr_cb)
_xdpy = _x11.XOpenDisplay(os.environ.get("DISPLAY", ":0").encode())
_xroot = _x11.XDefaultRootWindow(_xdpy) if _xdpy else 0
_ATOM_BYPASS = _x11.XInternAtom(_xdpy, b"_NET_WM_BYPASS_COMPOSITOR", 0) if _xdpy else 0
_ATOM_CLIENT_LIST = _x11.XInternAtom(_xdpy, b"_NET_CLIENT_LIST", 0) if _xdpy else 0
_ATOM_CARDINAL = 6  # XA_CARDINAL
_ATOM_OPACITY = _x11.XInternAtom(_xdpy, b"_NET_WM_WINDOW_OPACITY", 0) if _xdpy else 0
_ATOM_WM_PID = _x11.XInternAtom(_xdpy, b"_NET_WM_PID", 0) if _xdpy else 0


def _get_prop_ulong(win, atom):
    """读取窗口 32 位整型属性值，没有则返回 None。"""
    if not _xdpy or not atom:
        return None
    actual_type = ctypes.c_ulong()
    actual_fmt = ctypes.c_int()
    nitems = ctypes.c_ulong()
    bytes_after = ctypes.c_ulong()
    prop = ctypes.c_void_p()
    rc = _x11.XGetWindowProperty(_xdpy, win, atom, 0, 1, 0, 0,
                                 ctypes.byref(actual_type), ctypes.byref(actual_fmt),
                                 ctypes.byref(nitems), ctypes.byref(bytes_after),
                                 ctypes.byref(prop))
    try:
        if rc == 0 and prop and nitems.value >= 1 and actual_fmt.value == 32:
            return ctypes.cast(prop, ctypes.POINTER(ctypes.c_ulong))[0]
        return None
    finally:
        if prop:
            _x11.XFree(prop)


def _client_windows():
    if not _xdpy:
        return []
    actual_type = ctypes.c_ulong()
    actual_fmt = ctypes.c_int()
    nitems = ctypes.c_ulong()
    bytes_after = ctypes.c_ulong()
    prop = ctypes.c_void_p()
    rc = _x11.XGetWindowProperty(_xdpy, _xroot, _ATOM_CLIENT_LIST, 0, 1024, 0, 0,
                                 ctypes.byref(actual_type), ctypes.byref(actual_fmt),
                                 ctypes.byref(nitems), ctypes.byref(bytes_after),
                                 ctypes.byref(prop))
    out = []
    try:
        if rc == 0 and prop and actual_fmt.value == 32:
            arr = ctypes.cast(prop, ctypes.POINTER(ctypes.c_ulong))
            out = [arr[i] for i in range(nitems.value)]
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


def saver_wins():
    # 只匹配本屏保守护进程拉起的 mpv 窗口（按 _NET_WM_PID 匹配），绝不碰其它窗口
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
    val_arr = (ctypes.c_ulong * 1)(val)
    _x11.XChangeProperty(_xdpy, w, _ATOM_BYPASS, _ATOM_CARDINAL, 32, 0,
                         ctypes.cast(val_arr, ctypes.c_void_p), 1)


def _set_win_op(w, val):
    v = max(0.0, min(1.0, float(val)))
    raw = int(v * 4294967295.0)
    arr = (ctypes.c_ulong * 1)(raw)
    _x11.XChangeProperty(_xdpy, w, _ATOM_OPACITY, _ATOM_CARDINAL, 32, 0,
                         ctypes.cast(arr, ctypes.c_void_p), 1)


def set_mpv_bypass(val):
    if not _xdpy:
        return
    for w in saver_wins():
        _set_bypass_one(w, val)
    _x11.XFlush(_xdpy)


def write_rc(text):
    try:
        tmp = f"{RC_FILE}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            f.write(text + "\n")
        os.replace(tmp, RC_FILE)
    except Exception as e:
        print("write_rc err:", e, flush=True)


def x_root_pointer():
    if not _xdpy:
        return None
    rr = ctypes.c_ulong(); cr = ctypes.c_ulong()
    rx = ctypes.c_int(); ry = ctypes.c_int()
    wx = ctypes.c_int(); wy = ctypes.c_int(); mask = ctypes.c_uint()
    _x11.XQueryPointer(_xdpy, _xroot, ctypes.byref(rr), ctypes.byref(cr),
                       ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(wx), ctypes.byref(wy), ctypes.byref(mask))
    return (rx.value, ry.value)


def x_focus_xid():
    if not _xdpy:
        return 0
    w = ctypes.c_ulong(); rev = ctypes.c_int()
    _x11.XGetInputFocus(_xdpy, ctypes.byref(w), ctypes.byref(rev))
    return w.value


def x_set_focus(xid):
    if _xdpy and xid:
        _x11.XSetInputFocus(_xdpy, xid, 2, 0)  # RevertToParent=2, CurrentTime=0
        _x11.XFlush(_xdpy)


def x_raise(xid):
    if _xdpy and xid:
        _x11.XRaiseWindow(_xdpy, xid)
        _x11.XFlush(_xdpy)


def x_move(xid, x, y):
    if _xdpy and xid:
        _x11.XMoveWindow(_xdpy, xid, int(x), int(y))
        _x11.XFlush(_xdpy)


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


class TextFloat(Gtk.DrawingArea):
    """只画文字字形的透明画布（不铺背景色块）"""

    def __init__(self, text, font_px, color, bold=False, outline=3, max_w=None):
        super().__init__()
        self.max_w = max_w
        self.text = text
        self.font_px = font_px
        self.color = color
        self.bold = bold
        self.outline = outline
        self.set_app_paintable(True)
        self.connect('draw', self._draw)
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

    def _draw(self, widget, cr):
        layout = self._layout(cr)
        ext = layout.get_pixel_extents()[1]
        ox = max(0.0, (widget.get_allocated_width() - ext.width) / 2.0 - ext.x)
        oy = max(0.0, (widget.get_allocated_height() - ext.height) / 2.0 - ext.y)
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
        return True


CSS = """
.window { background-color: transparent; }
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
    min-width: 440px;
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

win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
win.set_decorated(False)
win.set_keep_above(True)
win.set_can_focus(True)
win.set_skip_taskbar_hint(True)
win.set_skip_pager_hint(True)
win.set_app_paintable(True)

screen = Gdk.Screen.get_default()
display = Gdk.Display.get_default()
vis = screen.get_rgba_visual()
if vis:
    win.set_visual(vis)
win.get_style_context().add_class('window')

prov = Gtk.CssProvider()
prov.load_from_data(CSS.encode())
Gtk.StyleContext.add_provider_for_screen(screen, prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
holder.get_style_context().add_class('holder')
holder.set_halign(Gtk.Align.CENTER)
holder.set_valign(Gtk.Align.START)

entry = Gtk.Entry()
entry.set_visibility(False)
entry.set_alignment(0.5)
entry.set_can_focus(True)
entry.get_style_context().add_class('entry')
holder.pack_start(entry, False, False, 0)


def font_scales(m_idx):
    g = display.get_monitor(m_idx).get_geometry()
    size = max(160, min(240, int(min(g.width, g.height) * 0.17)))
    return max(22, int(size * 0.11)), max(16, int(size * 0.085))


def monitor_index():
    mons = [display.get_monitor(i) for i in range(display.get_n_monitors())]
    pos = x_root_pointer()
    if pos is not None:
        mon = display.get_monitor_at_point(pos[0], pos[1])
        if mon in mons:
            return mons.index(mon)
    return globals().get("cur_mon", 0)


def placement(m_idx):
    geo = display.get_monitor(m_idx).get_geometry()
    W, H = geo.width, geo.height
    size = max(160, min(240, int(min(W, H) * 0.17)))
    base_y = (H // 2 - int(size * 0.62)) + size // 2 + 14 + 20
    date_y = base_y + int(size * 0.72)
    date_bottom = date_y + int(size * 0.10) * 1.7
    top = min(int(date_bottom + size * 0.28), H - 250)
    return geo, W, max(20, top)


cur_mon = monitor_index()
geo, W, top_off = placement(cur_mon)
st_px, tip_px = font_scales(cur_mon)
ENTRY_W = 460
WIN_W = 600
entry.set_size_request(ENTRY_W, -1)
entry.set_hexpand(False)
DEFAULT_STATUS = '输入小秘密，按回车解锁 ~'
status = TextFloat(DEFAULT_STATUS, st_px, (1.0, 0.94, 0.97, 1.0), bold=True, outline=3.5, max_w=WIN_W - 40)
status.set_margin_top(18)
holder.pack_start(status, False, False, 0)

tip = TextFloat(f'按 Esc 或发呆 {cur_timeout} 秒，就悄悄溜回去啦 ~', tip_px,
                (1.0, 0.92, 0.95, 1.0), bold=False, outline=3, max_w=WIN_W - 40)
tip.set_margin_top(10)
holder.pack_start(tip, False, False, 0)

win.add(holder)


def touch(*a):
    global last_input
    last_input = time.time()


def set_status(text, error=False):
    global cur_err
    cur_err = error
    spx, _ = font_scales(cur_mon)
    status.set_content(text, (1.0, 0.56, 0.72, 1.0) if error else (1.0, 0.94, 0.97, 1.0),
                       bold=error, font_px=max(16, spx - 2) if error else spx)
    GLib.idle_add(relax_size)


def relax_size():
    # 窗口尺寸固定不变，只移动位置；只用 XMoveWindow，避免 GDK 队列再发异步移动/缩放请求
    try:
        if VISIBLE:
            g2, w2, top2 = placement(cur_mon)
            x, y = g2.x + (w2 - WIN_W) // 2, g2.y + top2
            x_move(win.get_window().get_xid(), x, y)
    except Exception:
        pass
    return False


def shake(step=0):
    if not VISIBLE:
        return False
    seq = [(14, 0), (0, 14), (10, 0), (0, 10), (5, 0), (0, 5), (0, 0)]
    if step >= len(seq):
        holder.set_margin_start(0)
        holder.set_margin_end(0)
        return False
    a, b = seq[step]
    holder.set_margin_start(a)
    holder.set_margin_end(b)
    GLib.timeout_add(45, shake, step + 1)
    return False


def _pump_offscreen():
    # 在屏幕外把待处理的重绘全部画完并同步到 X 服务器，让合成器先拿到最新纹理
    try:
        for _ in range(3):
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            win.get_window().process_updates(True)
            _x11.XFlush(_xdpy)
            time.sleep(0.003)
        _x11.XSync(_xdpy, 0)
    except Exception:
        pass


# ---- 淡入/淡出动画（通过 GTK set_opacity -> X11 _NET_WM_WINDOW_OPACITY，由合成器逐帧混合） ----
anim_state = {'gen': 0, 'mode': None, 'op': 1.0, 'start': 0.0, 'from': 1.0}
FADE_IN_SEC = 0.22
FADE_OUT_SEC = 0.19


def _set_op(val):
    anim_state['op'] = max(0.0, min(1.0, val))
    try:
        raw = int(anim_state['op'] * 4294967295.0)
        arr = (ctypes.c_ulong * 1)(raw)
        _x11.XChangeProperty(_xdpy, win.get_window().get_xid(), _ATOM_OPACITY, _ATOM_CARDINAL, 32, 0,
                             ctypes.cast(arr, ctypes.c_void_p), 1)
        _x11.XFlush(_xdpy)
    except Exception:
        pass


SWITCH_OUT_SEC = 0.15
UNLOCK_FADE_SEC = 0.62
SAVER_IN_SEC = 0.4
switch_target = None
UNLOCKING = False
saver_fade = {'gen': 0, 'mode': None, 'start': 0.0, 'wins': [], 'tries': 0}


def _ease_io(t):
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def _apply_monitor(m_idx):
    global cur_mon, geo, W, top_off, st_px, tip_px
    cur_mon = m_idx
    geo, W, top_off = placement(cur_mon)
    st_px, tip_px = font_scales(cur_mon)
    tip.set_content(f'按 Esc 或发呆 {cur_timeout} 秒，就悄悄溜回去啦 ~', font_px=tip_px)
    # 保留当前提示文字内容，只按新屏幕字号刷新
    status.set_content(status.text, font_px=max(16, st_px - (2 if cur_err else 0)))


def _switch_land():
    global switch_target
    m_now = monitor_index()
    _apply_monitor(m_now)
    switch_target = None
    g2, w2, top2 = placement(cur_mon)
    x = g2.x + (w2 - WIN_W) // 2
    y = g2.y + top2
    xid = win.get_window().get_xid()
    _set_op(0.0)
    x_move(xid, x, y)
    x_raise(xid)
    if not busy:
        x_set_focus(xid)
        entry.grab_focus()
    _start_fade('in', from_op=0.0)
    print(f'lock_dialog: 跨屏淡入到屏幕 {cur_mon} {time.time():.3f}', flush=True)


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
        elif mode == 'switch_out':
            _switch_land()
        else:
            anim_state['mode'] = None
        return False
    return True


def start_saver_fade_in():
    # 等双屏 mpv 窗口都出现后，一起把 _NET_WM_WINDOW_OPACITY 从 0 渐升到 1（整个画面淡入）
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
    # 只要窗口一出现立刻压成透明待命，绝不让任何一块屏先以不透明状态闪出来
    for w in wins:
        _set_bypass_one(w, 0)
        _set_win_op(w, 0.0)
    _x11.XFlush(_xdpy)
    # 等双屏窗口到齐再一起淡入（最多等约 2.4s）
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
    print(f'saver fade-in: 开始淡入 {len(wins)} 个屏幕画面 {time.time():.3f}', flush=True)
    GLib.timeout_add(16, _saver_fade_step, gen)
    return False


def _saver_fade_step(gen):
    if gen != saver_fade['gen'] or saver_fade['mode'] != 'in':
        return False
    t = min(1.0, (time.time() - saver_fade['start']) / SAVER_IN_SEC)
    e = 1.0 - (1.0 - t) * (1.0 - t)  # ease-out：一开始就有明显画面反馈，尾段柔和收敛
    for w in saver_fade['wins']:
        _set_win_op(w, e)
    _x11.XFlush(_xdpy)
    if t >= 1.0:
        saver_fade['mode'] = None
        print(f'saver fade-in: 完成 {time.time():.3f}', flush=True)
        return False
    return True


def start_unlock_fade():
    # 密码正确：密码框与双屏屏保画面一起渐隐露出桌面，结束后写 'ok' 并退出本进程
    global UNLOCKING, VISIBLE, busy
    UNLOCKING = True
    VISIBLE = False
    busy = True
    anim_state['gen'] += 1
    anim_state['mode'] = 'unlock_out'
    wins = saver_wins()
    for w in wins:
        _set_bypass_one(w, 0)
    _x11.XFlush(_xdpy)
    from_pw = anim_state['op']
    t_start = time.time()
    write_rc('unlocking')
    print(f'lock_dialog: 密码正确，整个画面渐隐开始 {time.time():.3f}', flush=True)

    def step():
        t = min(1.0, (time.time() - t_start) / UNLOCK_FADE_SEC)
        e = _ease_io(t)
        _set_op(from_pw * (1.0 - e))
        for w in wins:
            _set_win_op(w, 1.0 - e)
        _x11.XFlush(_xdpy)
        if t >= 1.0:
            try:
                x_move(win.get_window().get_xid(), -3000, -3000)
                x_set_focus(_xroot)
                _ungrab_kb()
            except Exception:
                pass
            write_rc('ok')
            Gtk.main_quit()
            return False
        return True

    GLib.timeout_add(16, step)
    return False


def _start_fade(mode, from_op=None):
    anim_state['gen'] += 1
    gen = anim_state['gen']
    anim_state['mode'] = mode
    anim_state['start'] = time.time()
    anim_state['from'] = anim_state['op'] if from_op is None else from_op
    GLib.timeout_add(13, _fade_step, gen, mode)


def _finish_hide_cleanup():
    try:
        xid = win.get_window().get_xid()
        x_move(xid, -3000, -3000)
        x_set_focus(_xroot)
        entry.set_text('')
        entry.set_sensitive(True)
        holder.set_margin_start(0)
        holder.set_margin_end(0)
        set_status(DEFAULT_STATUS, False)
        _pump_offscreen()
        x_move(xid, -3000, -3000)
        _set_op(1.0)  # 恢复待命透明度供下次淡入使用（此时窗口已在屏幕外）
        anim_state['mode'] = None
    except Exception:
        pass


def hide_dialog(notify=True):
    global VISIBLE, busy, switch_target
    if UNLOCKING or anim_state['mode'] == 'out' or not VISIBLE:
        return False
    VISIBLE = False
    switch_target = None
    busy = False
    try:
        x_raise(win.get_window().get_xid())
        entry.set_text('')
        set_status(DEFAULT_STATUS, False)
    except Exception:
        pass
    p = x_root_pointer()
    anim_state['fade_pos'] = p
    anim_state['fade_ts'] = time.time()
    # 先回报守护进程（立即释放重弹状态），同时窗口自身在原地平滑淡出后再移出屏幕
    if notify:
        write_rc('cancel')
    _start_fade('out')
    print(f'lock_dialog: 开始淡出隐藏 {time.time():.3f}', flush=True)
    return False


def show_dialog(tsec):
    global VISIBLE, busy, cur_timeout, cur_mon, geo, W, top_off, st_px, tip_px, last_input
    if UNLOCKING:
        return False
    # 如果正在淡出途中：不挪走窗口、不清空正在输入的内容，从当前透明度平滑反向淡入
    if anim_state['mode'] == 'out' and x_root_on_screen():
        last_input = time.time()
        VISIBLE = True
        busy = False
        try:
            xid = win.get_window().get_xid()
            x_raise(xid)
            x_set_focus(xid)
            entry.grab_focus()
        except Exception:
            pass
        _start_fade('in')
        write_rc('shown')
        print(f'lock_dialog: 淡出被打断，反向淡入 {time.time():.3f}', flush=True)
        return False

    if VISIBLE and anim_state['mode'] == 'in':
        # 已在淡入中，忽略重复 show 指令
        return False

    cur_timeout = max(5, int(tsec)) if tsec else timeout_sec
    last_input = time.time()
    busy = False
    xid = win.get_window().get_xid()
    # 窗口此时在屏幕外；先在屏幕外把文字、尺寸、透明背景全部刷新并画完
    x_move(xid, -3000, -3000)
    _set_op(0.0)  # 起始完全透明，绝不闪黑底
    entry.set_sensitive(True)
    entry.set_text('')
    holder.set_margin_start(0)
    holder.set_margin_end(0)
    cur_mon = monitor_index()
    geo, W, top_off = placement(cur_mon)
    st_px, tip_px = font_scales(cur_mon)
    status.set_content(DEFAULT_STATUS, (1.0, 0.94, 0.97, 1.0), bold=True, font_px=st_px)
    tip.set_content(f'按 Esc 或发呆 {cur_timeout} 秒，就悄悄溜回去啦 ~', font_px=tip_px)
    set_mpv_bypass(0)
    _pump_offscreen()
    x = geo.x + (W - WIN_W) // 2
    y = geo.y + top_off
    x_move(xid, x, y)
    x_raise(xid)
    x_set_focus(xid)
    entry.grab_focus()
    VISIBLE = True
    _start_fade('in', from_op=0.0)
    write_rc('shown')
    print(f'lock_dialog: 淡入显示在屏幕 {cur_mon} {time.time():.3f}', flush=True)
    return False


def x_root_on_screen():
    try:
        # 用窗口当前坐标判断是否在屏幕外待命
        from ctypes import byref, c_int, c_ulong
        rx = c_ulong(); wx = c_int(); wy = c_int()
        x11_x = _x11.XTranslateCoordinates
        x11_x.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
                          ctypes.c_int, ctypes.c_int, ctypes.POINTER(c_int), ctypes.POINTER(c_int), ctypes.POINTER(c_ulong)]
        xx = c_int(); yy = c_int()
        x11_x(_xdpy, win.get_window().get_xid(), _xroot, 0, 0, byref(xx), byref(yy), byref(rx))
        return xx.value > -1000
    except Exception:
        return False


def on_result(ok):
    global busy
    if UNLOCKING:
        return False
    if not VISIBLE:
        busy = False
        try:
            entry.set_sensitive(True)
        except Exception:
            pass
        return False
    if ok:
        print(f'lock_dialog: {time.time():.3f} 密码验证通过', flush=True)
        return start_unlock_fade()
    busy = False
    print(f'lock_dialog: {time.time():.3f} 密码验证失败', flush=True)
    entry.set_text('')
    set_status('唔…密码好像不对呢 (｡•́︿•̀｡) 再试一次吧', True)
    touch()
    entry.grab_focus()
    shake()
    return False


def check(*a):
    global busy
    touch()
    if UNLOCKING or busy or not VISIBLE:
        return
    pw = entry.get_text()
    if not pw:
        set_status('先输入小秘密呀 ~', True)
        shake()
        entry.grab_focus()
        return
    busy = True
    print(f'lock_dialog: {time.time():.3f} 开始验证', flush=True)
    set_status('正在验证…')
    entry.set_sensitive(False)

    def worker():
        ok = False
        try:
            ok = bool(verify(pw))
        except Exception:
            ok = False

        def done():
            entry.set_sensitive(True)
            return on_result(ok)
        GLib.idle_add(done)

    threading.Thread(target=worker, daemon=True).start()


def on_key(w, e):
    if UNLOCKING:
        return True
    touch()
    kv = e.keyval
    if not VISIBLE and anim_state['mode'] != 'out' and kb_lock['held']:
        # 键盘独占下，屏保画面时按任意键立即弹出密码框（吞掉本次唤醒键，避免回车误提交空密码）
        show_dialog(cur_timeout)
        return True
    if anim_state['mode'] == 'out':
        if kv == Gdk.KEY_Escape:
            return True
        # 淡出过程中敲非 Esc 键：立即反向淡入，并让这个字符正常输入进密码框
        show_dialog(cur_timeout)
        return False
    if kv == Gdk.KEY_Escape:
        print('lock_dialog: Esc 取消', flush=True)
        hide_dialog(notify=True)
        return True
    if kv in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter):
        check()
        return True
    return False


def on_click(w, e):
    touch()
    entry.grab_focus()
    return False


entry.connect('activate', check)
win.connect('key-press-event', on_key)
win.connect('button-press-event', on_click)

# ---- 启动时在屏幕外完成预渲染并保持 map（之后每次弹出只是移动坐标，无 map 黑帧/零启动延迟） ----
win.realize()
try:
    win.get_window().set_override_redirect(True)
except Exception as e:
    print('override err', e, flush=True)
try:
    win.get_window().set_background_rgba(Gdk.RGBA(0, 0, 0, 0))
except Exception:
    pass

_init_h = holder.get_preferred_height()[1] + 6
WIN_H = _init_h
win.set_size_request(WIN_W, WIN_H)
win.resize(WIN_W, WIN_H)
win.move(-3000, -3000)
win.show_all()
win.move(-3000, -3000)
_xid = win.get_window().get_xid()
x_move(_xid, -3000, -3000)
try:
    for _ in range(12):
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.006)
    win.get_window().process_updates(True)
except Exception:
    pass
x_move(_xid, -3000, -3000)
print('DLG_READY xid=%s' % _xid, flush=True)


def move_to_cur_monitor():
    g2, w2, top2 = placement(cur_mon)
    x = g2.x + (w2 - WIN_W) // 2
    y = g2.y + top2
    xid = win.get_window().get_xid()
    x_move(xid, x, y)
    x_raise(xid)
    x_set_focus(xid)
    entry.grab_focus()


def follow_mouse():
    global switch_target, last_input
    if UNLOCKING or not VISIBLE:
        return True
    m = monitor_index()
    mode = anim_state['mode']
    if mode == 'switch_out':
        if m == cur_mon:
            # 鼠标又退回原屏：取消跨屏淡出，在原屏柔和淡回来
            switch_target = None
            _start_fade('in')
            last_input = time.time()
        else:
            switch_target = m
        return True
    if m != cur_mon and mode not in ('out', 'unlock_out'):
        # 鼠标换到另一块屏：原屏先淡出，再在新屏淡入
        switch_target = m
        _start_fade('switch_out')
        last_input = time.time()
        print(f'lock_dialog: 开始跨屏切换 {cur_mon} -> {m} {time.time():.3f}', flush=True)
    return True


GLib.timeout_add(80, follow_mouse)


def anim_watch():
    # 淡出途中若鼠标明显挪动（>=35px），立刻打断淡出、从当前透明度反向淡入
    if anim_state['mode'] == 'out':
        if time.time() - anim_state.get('fade_ts', 0) > 0.06:
            p = x_root_pointer()
            p0 = anim_state.get('fade_pos')
            if p and p0 and _saver_alive() and ((p[0] - p0[0]) ** 2 + (p[1] - p0[1]) ** 2) ** 0.5 >= 35:
                show_dialog(cur_timeout)
    return True


GLib.timeout_add(25, anim_watch)
last_raise = [0.0]


def keep_focus():
    if not VISIBLE and anim_state['mode'] != 'out':
        return True
    try:
        xid = win.get_window().get_xid()
        if not busy:
            if x_focus_xid() != xid:
                x_set_focus(xid)
            if not entry.has_focus():
                entry.grab_focus()
        now = time.time()
        if now - last_raise[0] >= 0.25:
            last_raise[0] = now
            x_raise(xid)
    except Exception:
        pass
    return True


GLib.timeout_add(120, keep_focus)


def tick():
    if VISIBLE and time.time() - last_input >= cur_timeout:
        hide_dialog(notify=True)
    return True


GLib.timeout_add(250, tick)


# ---- 屏保运行期间独占键盘，阻止 Alt+Tab / Super / Super+D / Alt+F2 / Alt+F4 等全局快捷键 ----
# 核心 XGrabKeyboard 负责屏蔽 KWin/Deepin 全局快捷键（XI2 抓挡不住）；
# 由于 GTK3 键盘走 XI2 收不到 Core 抓事件，抓来的按键由我们在主线程直接 XNextEvent + XLookupString 读取并更新 Entry（同 i3lock/slock 原理）。
kb_lock = {'held': False, 'last_assert': 0.0, 'cap_ts': 0.0}
_dbus = None
_CAPTURE_LEASE_MS = 600000  # 10 分钟兜底租约；正常解锁主动 EndCapture，异常退出由 D-Bus 断连自动释放
_XKEY_BUF = (ctypes.c_long * 24)()  # 192 bytes >= sizeof(XEvent) on LP64


class _XKeyEvent(ctypes.Structure):
    _fields_ = [('type', ctypes.c_int), ('serial', ctypes.c_ulong), ('send_event', ctypes.c_int),
                ('display', ctypes.c_void_p), ('window', ctypes.c_ulong), ('root', ctypes.c_ulong),
                ('subwindow', ctypes.c_ulong), ('time', ctypes.c_ulong), ('x', ctypes.c_int), ('y', ctypes.c_int),
                ('x_root', ctypes.c_int), ('y_root', ctypes.c_int), ('state', ctypes.c_uint),
                ('keycode', ctypes.c_uint), ('same_screen', ctypes.c_int)]


def _append_entry(text):
    try:
        if busy:
            return
        cur = entry.get_text()
        entry.set_text(cur + text)
        entry.set_position(len(entry.get_text()))
    except Exception:
        pass


def _handle_grab_keycode(ev_ptr):
    chbuf = ctypes.create_string_buffer(32)
    ks = ctypes.c_ulong(0)
    n = _x11.XLookupString(ev_ptr, chbuf, 32, ctypes.byref(ks), None)
    sym = ks.value
    if not VISIBLE:
        # 屏保画面（或淡出途中）：非 Esc 按键直接弹出密码框；吞掉本次唤醒键，避免字符混入或回车空提交
        if sym == 0xff1b:  # Escape
            if anim_state['mode'] == 'out':
                return
            hide_dialog(notify=True)
            return
        show_dialog(cur_timeout)
        return
    touch()
    if UNLOCKING:
        return
    if sym == 0xff1b:  # Escape
        print('lock_dialog: Esc 取消(独占通道)', flush=True)
        hide_dialog(notify=True)
        return
    if sym in (0xff0d, 0xff8d, 0xff99):  # Return / KP_Enter / ISO_Enter
        check()
        return
    if sym == 0xff08:  # BackSpace
        try:
            if not busy:
                t = entry.get_text()[:-1]
                entry.set_text(t)
                entry.set_position(len(t))
        except Exception:
            pass
        return
    if n > 0 and sym < 0xff00:
        txt = chbuf.raw[:n].decode('utf-8', errors='ignore')
        txt = ''.join(c for c in txt if 32 <= ord(c) < 127)
        if txt:
            _append_entry(txt)


def pump_kb_events():
    if not _xdpy:
        return True
    try:
        cnt = 0
        while cnt < 80 and _x11.XPending(_xdpy) > 0:
            _x11.XNextEvent(_xdpy, _XKEY_BUF)
            ev = _XKeyEvent.from_buffer(_XKEY_BUF)
            cnt += 1
            if ev.type == 2 and kb_lock['held']:  # KeyPress
                _handle_grab_keycode(ctypes.cast(_XKEY_BUF, ctypes.c_void_p))
    except Exception as e:
        print(f'pump_kb err: {e}', flush=True)
    return True


GLib.timeout_add(12, pump_kb_events)


def _saver_alive():
    # 只认 PID_FILE 中仍真实存活的 mpv 进程，避免异常残留导致键盘一直被锁
    for p in _saver_pids():
        if os.path.isdir(f'/proc/{p}'):
            return True
    return False


def _set_shortcut_capture(on):
    # Deepin 全局快捷键守护进程（service-manager: dde）的按键捕获模式：
    # 开启时 Deepin 自身的 Alt+F2 / Super+E / Ctrl+Alt+T 等快捷键只被捕获、不执行。
    # 一次开启长租约(10分钟)，不在中途重开避免空窗泄露快捷键；正常解锁/停止主动 EndCapture，kill -9 靠 D-Bus 断连自动释放。
    global _dbus
    if _dbus is None:
        try:
            _dbus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except Exception:
            return
    try:
        if on:
            if kb_lock.get('cap_on'):
                return
            r = _dbus.call_sync('org.deepin.dde.Keybinding1', '/org/deepin/dde/Keybinding1',
                                'org.deepin.dde.Keybinding1', 'BeginCapture',
                                GLib.Variant('(u)', (_CAPTURE_LEASE_MS,)), None, 0, 1000, None)
            kb_lock['cap_on'] = bool(r and r.unpack()[0])
        else:
            kb_lock['cap_on'] = False
            _dbus.call_sync('org.deepin.dde.Keybinding1', '/org/deepin/dde/Keybinding1',
                            'org.deepin.dde.Keybinding1', 'EndCapture', None, None, 0, 1000, None)
    except Exception as e:
        print(f'shortcut capture err: {e}', flush=True)


def _ungrab_kb():
    if kb_lock['held'] and _xdpy:
        try:
            _x11.XUngrabKeyboard(_xdpy, 0)
            _x11.XSync(_xdpy, 0)
        except Exception:
            pass
    if kb_lock['held'] or kb_lock.get('cap_on'):
        _set_shortcut_capture(False)
    kb_lock['held'] = False


# ---- 光标显示控制：屏保播放且无密码框时隐藏；密码框出现或回桌面时恢复 ----
# 用 XDefineCursor 设全透明光标 / XUndefineCursor 恢复默认光标，属绝对状态，可任意重复调用，
# 进程异常退出后外部也能一键恢复（不依赖 XFixesHideCursor 的客户端计数器，后者在 KWin 下也无效）。
_xfixes = ctypes.cdll.LoadLibrary("libXfixes.so.3")


class _XFixesCursorImage(ctypes.Structure):
    _fields_ = [('x', ctypes.c_short), ('y', ctypes.c_short), ('w', ctypes.c_ushort), ('h', ctypes.c_ushort),
                ('xh', ctypes.c_short), ('yh', ctypes.c_short), ('s', ctypes.c_ulong),
                ('p', ctypes.POINTER(ctypes.c_ulong)), ('a', ctypes.c_ulong), ('n', ctypes.c_char_p)]


class _XColor(ctypes.Structure):
    _fields_ = [('pixel', ctypes.c_ulong), ('red', ctypes.c_ushort), ('green', ctypes.c_ushort),
                ('blue', ctypes.c_ushort), ('flags', ctypes.c_char), ('pad', ctypes.c_char)]


_xfixes.XFixesGetCursorImage.restype = ctypes.POINTER(_XFixesCursorImage)
_xfixes.XFixesGetCursorImage.argtypes = [ctypes.c_void_p]
_x11.XFree.argtypes = [ctypes.c_void_p]
_x11.XCreatePixmap.restype = ctypes.c_ulong
_x11.XCreatePixmap.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
_x11.XCreateGC.restype = ctypes.c_void_p
_x11.XCreateGC.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
_x11.XFillRectangle.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
_x11.XFreeGC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_x11.XCreatePixmapCursor.restype = ctypes.c_ulong
_x11.XCreatePixmapCursor.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
                                    ctypes.POINTER(_XColor), ctypes.POINTER(_XColor), ctypes.c_uint, ctypes.c_uint]
_x11.XDefineCursor.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
_x11.XUndefineCursor.argtypes = [ctypes.c_void_p, ctypes.c_ulong]


def _make_inv_cursor():
    pm = _x11.XCreatePixmap(_xdpy, _xroot, 1, 1, 1)
    gc = _x11.XCreateGC(_xdpy, pm, 0, None)
    _x11.XFillRectangle(_xdpy, pm, gc, 0, 0, 1, 1)
    c1 = _XColor(); c2 = _XColor()
    cur = _x11.XCreatePixmapCursor(_xdpy, pm, pm, ctypes.byref(c1), ctypes.byref(c2), 0, 0)
    _x11.XFreeGC(_xdpy, gc)
    _x11.XFreePixmap.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    _x11.XFreePixmap(_xdpy, pm)
    return cur


_INV_CURSOR = _make_inv_cursor() if _xdpy and _xroot else 0


def _load_theme_arrow_cursor():
    # 主题箭头光标（left_ptr）：避免密码框非输入条区域回落成 X11 默认的 16x16 黑色 X 光标看不清
    try:
        c = Gdk.Cursor.new_from_name(Gdk.Display.get_default(), 'left_ptr')
        if c is not None:
            return c
    except Exception as e:
        print(f'theme cursor err: {e}', flush=True)
    return None


_THEME_ARROW = _load_theme_arrow_cursor()
_x11.XCreateFontCursor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
_x11.XCreateFontCursor.restype = ctypes.c_ulong
_FONT_ARROW = _x11.XCreateFontCursor(_xdpy, 68) if _xdpy else 0  # 68 = XC_left_ptr，兜底用
cur_vis = {'hidden': False, 'last_apply': 0.0}


def _apply_cursor(hide):
    if not _xdpy or not _INV_CURSOR:
        return
    targets = [_xroot] + saver_wins()
    dlg_xid = 0
    try:
        dlg_xid = win.get_window().get_xid() if win.get_window() else 0
    except Exception:
        pass
    if hide:
        # 密码框窗口也一并设为透明光标（覆盖淡出尾声指针仍悬停于框上的瞬间）
        if dlg_xid:
            targets.append(dlg_xid)
        for w in set(targets):
            _x11.XDefineCursor(_xdpy, w, _INV_CURSOR)
    else:
        # 恢复 root 与 mpv 光标；密码框显式设成主题箭头（GTK 在输入条上仍会用 I 型文本光标）
        for w in set(targets):
            _x11.XUndefineCursor(_xdpy, w)
        if dlg_xid:
            if _THEME_ARROW is not None and win.get_window() is not None:
                try:
                    win.get_window().set_cursor(_THEME_ARROW)
                except Exception:
                    pass
            else:
                _x11.XDefineCursor(_xdpy, dlg_xid, _FONT_ARROW)
    _x11.XFlush(_xdpy)


def update_cursor_visibility():
    try:
        # 屏保进程存活、非解锁淡出中、密码框不可见且不在淡出动画里 -> 隐藏光标；其余场景显示
        want_hide = bool(_saver_alive() and not UNLOCKING and not VISIBLE and anim_state['mode'] != 'out')
        now = time.time()
        if want_hide != cur_vis['hidden'] or (want_hide and now - cur_vis['last_apply'] >= 0.3):
            # 0.3s 幂等重设一次，防止 mpv/KWin 在鼠标微动时把光标改回默认
            _apply_cursor(want_hide)
            if want_hide != cur_vis['hidden']:
                print(f"lock_dialog: 鼠标光标已{'隐藏' if want_hide else '恢复显示'} {now:.3f}", flush=True)
            cur_vis['hidden'] = want_hide
            cur_vis['last_apply'] = now
    except Exception as e:
        print(f'cursor err: {e}', flush=True)


def _restore_cursor_exit():
    try:
        cur_vis['hidden'] = False
        _apply_cursor(False)
        _x11.XSync(_xdpy, 0)
    except Exception:
        pass


import signal as _signal, atexit as _atexit
_atexit.register(_restore_cursor_exit)
for _sig in (_signal.SIGTERM, _signal.SIGINT, _signal.SIGHUP):
    try:
        _signal.signal(_sig, lambda s, f: (_restore_cursor_exit(), os._exit(0)))
    except Exception:
        pass


def ensure_kb_lock():
    update_cursor_visibility()
    want = REQUIRE_PASSWORD and _saver_alive()
    try:
        now = time.time()
        if want:
            xid = win.get_window().get_xid()
            if not kb_lock['held'] or now - kb_lock['last_assert'] >= 1.5:
                st = _x11.XGrabKeyboard(_xdpy, xid, 0, 1, 1, 0)  # owner_events=False, GrabModeAsync(1)x2, CurrentTime(0)
                kb_lock['last_assert'] = now
                if st != 0 and now - kb_lock.get('last_fail_log', 0) >= 2.0:
                    kb_lock['last_fail_log'] = now
                    print(f'lock_dialog: XGrabKeyboard 失败 st={st}', flush=True)
                if st == 0 and not kb_lock['held']:
                    _x11.XSync(_xdpy, 0)
                    kb_lock['held'] = True
                    # 清空刚抓键盘前可能已在队列里的杂事件，防误判
                    while _x11.XPending(_xdpy) > 0:
                        _x11.XNextEvent(_xdpy, _XKEY_BUF)
                    _set_shortcut_capture(True)
                    kb_lock['cap_ts'] = now
                    print(f'lock_dialog: 键盘独占已开启（屏蔽系统快捷键） {time.time():.3f}', flush=True)
            elif kb_lock['held'] and not kb_lock.get('cap_on'):
                # 若之前因总线抖动未开启捕获，补开一次
                _set_shortcut_capture(True)
        elif kb_lock['held']:
            _ungrab_kb()
            print(f'lock_dialog: 键盘独占已释放 {time.time():.3f}', flush=True)
    except Exception as e:
        print(f'kb lock err: {e}', flush=True)
    return True


GLib.timeout_add(100, ensure_kb_lock)


def keep_mpv_composited():
    # 屏保播放期间始终让屏保 mpv 不绕过合成器，保证画面渐隐/密码框透明随时可用
    if _saver_pids():
        set_mpv_bypass(0)
    return True


GLib.timeout_add(500, keep_mpv_composited)

# ---- 轮询守护进程下发的 show/hide 指令（30ms 一次，极轻量） ----
cmd_state = {'seq': None}


def _read_cmd():
    try:
        with open(CMD_FILE, "r") as f:
            return f.read().strip().split()
    except Exception:
        return []


# 启动时对齐已有指令序号，绝不重放旧的 show 指令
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


GLib.timeout_add(30, poll_cmd)
Gtk.main()
sys.exit(0)
