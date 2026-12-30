#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fresco 动态屏保 / 锁屏参数设置工具（GTK3 图形界面）
直接读写 ~/fresco-screensaver.sh 顶部「配置区」，复用脚本自带的 set / on / off / test 命令，
保存后由守护进程自动热重载，无需手动重启服务。
"""
import os
import re
import shutil
import subprocess
import sys
import threading

# 不指定后端：清掉外部继承的 GDK_BACKEND，让 GTK 按当前会话默认选择 Wayland/X11
os.environ.pop("GDK_BACKEND", None)

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk, Gdk, GLib, Pango

SCRIPT = os.path.expanduser("~/fresco-screensaver.sh")
SERVICE = "fresco-video-screensaver.service"
BACKUP_DIR = os.path.expanduser("~/backups")
ICON_NAME = "fresco-screensaver-settings"

CONFIG_KEYS = [
    "ENABLE", "IDLE_MINUTES", "FIT_MODE", "MUTE", "SKIP_FULLSCREEN",
    "APPLY_POWER_POLICY", "POLL_SEC", "MOVE_PX", "GRACE_SEC", "BLUR",
    "DIM", "SHOW_AVATAR", "AVATAR_PATH", "REQUIRE_PASSWORD",
    "PROMPT_TIMEOUT", "LOCK_PASSWORD", "VIDEO_RES", "VIDEO_FPS",
    "SYNC_SYSTEM_WALLPAPER",
]

# 脚本 load_config 用 eval "$k=$v" 解析且按 # 截断注释，值里不能带空格/#/引号
SAFE_TOKEN_RE = re.compile(r"^[^\s#'\"\\$`;|&<>()*?!]*$")

CSS = b"""
window.fresco-settings {
    background-color: #f3f5f9;
}
.titlebar-row {
    background-color: #ffffff;
    border-bottom: 1px solid #e4e7ec;
}
.win-ctl {
    min-width: 28px;
    min-height: 24px;
    padding: 0 4px;
    border: 1px solid transparent;
    border-radius: 6px;
    background-image: none;
    background-color: transparent;
    box-shadow: none;
    font-size: 15px;
    color: #4b5563;
}
.win-ctl:hover {
    background-color: #edf0f5;
}
.win-close:hover {
    background-color: #e81123;
    color: #ffffff;
}
.header-title {
    font-size: 17px;
    font-weight: bold;
    color: #1c2333;
}
.header-sub {
    font-size: 12px;
    color: #667085;
}
.status-pill {
    background-color: #ffffff;
    border: 1px solid #e4e7ec;
    border-radius: 8px;
    padding: 3px 10px;
}
.card {
    background-color: #ffffff;
    border: 1px solid #e4e7ec;
    border-radius: 9px;
}
.card-title {
    font-size: 13px;
    font-weight: bold;
    color: #1d2939;
}
.card-desc {
    font-size: 12px;
    color: #7a8699;
}
.row-label {
    font-size: 13px;
    color: #2c3444;
}
.row-hint {
    font-size: 11px;
    color: #8a94a6;
}
.dirty-badge {
    color: #d97706;
    font-weight: bold;
    font-size: 12px;
}
.ok-text {
    color: #15803d;
    font-weight: bold;
}
.err-text {
    color: #dc2626;
    font-weight: bold;
}
button.primary-apply {
    background-image: none;
    background-color: #2f6fed;
    color: #ffffff;
    border-radius: 8px;
    border: none;
    padding: 5px 18px;
    font-weight: bold;
}
button.primary-apply:hover {
    background-color: #2561db;
}
button.test-btn {
    background-image: none;
    background-color: #eef4ff;
    color: #2f6fed;
    border-radius: 8px;
    border: 1px solid #bfd4ff;
    padding: 5px 14px;
    font-weight: bold;
}
button.test-btn:hover {
    background-color: #dfeaff;
}
button.cancel-btn {
    background-image: none;
    background-color: #ffffff;
    color: #475467;
    border-radius: 8px;
    border: 1px solid #d0d5dd;
    padding: 5px 14px;
}
.bottom-bar {
    background-color: #ffffff;
    border-top: 1px solid #e4e7ec;
}
"""


def run_cmd(args, timeout=20):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def read_script_config():
    cfg = {}
    in_block = False
    with open(SCRIPT, "r", encoding="utf-8") as f:
        for line in f:
            if "配置区开始" in line:
                in_block = True
                continue
            if "配置区结束" in line:
                break
            if in_block:
                m = re.match(r"^([A-Z_]+)=(.*)$", line.rstrip("\n"))
                if m:
                    cfg[m.group(1)] = m.group(2).split("#", 1)[0].strip()
    for k in CONFIG_KEYS:
        cfg.setdefault(k, "")
    return cfg


def service_state():
    _, active, _ = run_cmd(["systemctl", "--user", "is-active", SERVICE], timeout=5)
    _, enabled, _ = run_cmd(["systemctl", "--user", "is-enabled", SERVICE], timeout=5)
    rc, mpv_out, _ = run_cmd(["pgrep", "-fc", "title=Fresco 动态屏保"], timeout=5)
    mpv_count = 0
    if rc == 0 and mpv_out.isdigit():
        mpv_count = int(mpv_out)
    return active == "active", enabled == "enabled", mpv_count


class Card(Gtk.Box):
    def __init__(self, title, desc=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.get_style_context().add_class("card")
        self.set_margin_bottom(8)

        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        head.set_margin_top(9)
        head.set_margin_start(12)
        head.set_margin_end(12)
        head.set_margin_bottom(4)
        t = Gtk.Label(label=title, xalign=0)
        t.get_style_context().add_class("card-title")
        head.pack_start(t, False, False, 0)
        if desc:
            d = Gtk.Label(label=desc, xalign=0, wrap=True)
            d.get_style_context().add_class("card-desc")
            head.pack_start(d, False, False, 0)
        self.pack_start(head, False, False, 0)

        self.grid = Gtk.Grid(column_spacing=10, row_spacing=7)
        self.grid.set_margin_start(12)
        self.grid.set_margin_end(12)
        self.grid.set_margin_bottom(10)
        self.grid.set_margin_top(2)
        self.pack_start(self.grid, False, False, 0)
        self._row = 0

    def add_row(self, label, widget, hint=None, label_widget_extra=None):
        # 主界面只显示纯中文名；英文变量名与说明放到鼠标悬停提示里
        m = re.search(r"\s*\(([A-Z][A-Z0-9_]+)\)\s*$", label)
        if m:
            key = m.group(1)
            clean_label = label[: m.start()].strip()
        else:
            key = ""
            clean_label = label
        tip_lines = []
        if key:
            tip_lines.append(f"配置变量：{key}")
        if hint:
            tip_lines.append(hint)
        tip = "\n".join(tip_lines) if tip_lines else clean_label

        lbl = Gtk.Label(label=clean_label, xalign=0)
        lbl.get_style_context().add_class("row-label")
        lbl.set_size_request(108, -1)
        lbl.set_valign(Gtk.Align.CENTER)
        lbl.set_has_tooltip(True)
        lbl.set_tooltip_text(tip)
        # 鼠标悬停在标签上时切换成小问号光标，提示可看说明
        try:
            display = Gdk.Display.get_default()
            help_cur = Gdk.Cursor.new_from_name(display, "help") or Gdk.Cursor.new_from_name(display, "pointer")
            lbl.connect("enter-notify-event", lambda w, e: (w.get_window() and w.get_window().set_cursor(help_cur), False)[1])
            lbl.connect("leave-notify-event", lambda w, e: (w.get_window() and w.get_window().set_cursor(None), False)[1])
            lbl.set_events(lbl.get_events() | Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        except Exception:
            pass
        self.grid.attach(lbl, 0, self._row, 1, 1)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        is_compact = isinstance(widget, (Gtk.Switch, Gtk.SpinButton))
        if not is_compact:
            widget.set_hexpand(True)
        box.pack_start(widget, not is_compact, not is_compact, 0)
        if label_widget_extra:
            box.pack_start(label_widget_extra, False, False, 0)
        box.set_has_tooltip(True)
        box.set_tooltip_text(tip)
        self.grid.attach(box, 1, self._row, 1, 1)
        self._row += 1


def make_switch(active):
    s = Gtk.Switch(active=bool(active))
    s.set_valign(Gtk.Align.CENTER)
    s.set_halign(Gtk.Align.START)
    s.set_hexpand(False)
    return s


def make_spin(value, lower, upper, step, digits=0):
    adj = Gtk.Adjustment(value=float(value or 0), lower=lower, upper=upper,
                         step_increment=step, page_increment=step * 5)
    sp = Gtk.SpinButton(adjustment=adj, climb_rate=1, digits=digits)
    sp.set_size_request(106, -1)
    sp.set_hexpand(False)
    return sp


def make_combo(options, active_id):
    c = Gtk.ComboBoxText()
    c.set_hexpand(False)
    c.set_size_request(200, -1)
    for oid, text in options:
        c.append(oid, text)
    c.set_active_id(str(active_id))
    if c.get_active_id() is None and options:
        c.set_active(0)
    return c


class SettingsWindow(Gtk.Window):
    def __init__(self):
        super().__init__(title="Fresco 屏保与锁屏设置")
        self.get_style_context().add_class("fresco-settings")
        self.FIXED_W = 1100
        self.set_default_size(self.FIXED_W, 620)
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_position(Gtk.WindowPosition.CENTER)
        self._cards = []
        self._two_col = None
        self.set_icon_name(ICON_NAME)

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        self.connect("delete-event", self.on_cancel)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)

        # 顶部标题栏
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        top.set_margin_top(9)
        top.set_margin_start(12)
        top.set_margin_end(12)
        top.set_margin_bottom(6)

        icon = Gtk.Image.new_from_icon_name(ICON_NAME, Gtk.IconSize.DIALOG)
        icon.set_pixel_size(32)
        top.pack_start(icon, False, False, 0)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        t = Gtk.Label(label="Fresco 动态屏保设置", xalign=0)
        t.get_style_context().add_class("header-title")
        st = Gtk.Label(label="鼠标悬停在参数名称上可查看英文变量名与详细说明；保存后立即热生效", xalign=0)
        st.get_style_context().add_class("header-sub")
        title_box.pack_start(t, False, False, 0)
        title_box.pack_start(st, False, False, 0)
        top.pack_start(title_box, True, True, 0)

        self.refresh_btn = Gtk.Button(label="刷新状态")
        self.refresh_btn.connect("clicked", lambda *_: self.update_status_pills())
        self.btn_min = Gtk.Button(label="−")
        self.btn_min.set_tooltip_text("最小化")
        self.btn_min.get_style_context().add_class("win-ctl")
        self.btn_min.connect("clicked", lambda *_: self.iconify())
        self.btn_close = Gtk.Button(label="×")
        self.btn_close.set_tooltip_text("关闭")
        self.btn_close.get_style_context().add_class("win-ctl")
        self.btn_close.get_style_context().add_class("win-close")
        self.btn_close.connect("clicked", lambda *_: self.close())
        top_end = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        top_end.pack_start(self.refresh_btn, False, False, 0)
        top_end.pack_start(self.btn_min, False, False, 0)
        top_end.pack_start(self.btn_close, False, False, 0)
        top.pack_end(top_end, False, False, 0)
        self._top_box = top
        titlebar = Gtk.EventBox()
        titlebar.get_style_context().add_class("titlebar-row")
        titlebar.connect("button-press-event", self._on_titlebar_press)
        titlebar.add(top)
        root.pack_start(titlebar, False, False, 0)

        # 运行状态条
        pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        pill.get_style_context().add_class("status-pill")
        pill.set_margin_start(10)
        pill.set_margin_end(10)
        pill.set_margin_bottom(4)
        self.lbl_svc = Gtk.Label(xalign=0)
        self.lbl_auto = Gtk.Label(xalign=0)
        self.lbl_mpv = Gtk.Label(xalign=0)
        for w in (self.lbl_svc, self.lbl_auto, self.lbl_mpv):
            pill.pack_start(w, False, False, 0)
        self._pill_box = pill
        root.pack_start(pill, False, False, 0)

        # 中间参数区（内部用左右两列容器，按显示器宽度自动切单栏/双栏）
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_margin_start(10)
        scroll.set_margin_end(10)
        scroll.set_margin_top(2)
        scroll.set_margin_bottom(4)
        self._scroll = scroll

        cols = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        cols.set_margin_top(2)
        self._col_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._col_right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        for col in (self._col_left, self._col_right):
            col.set_hexpand(True)
            col.set_halign(Gtk.Align.FILL)
            col.set_valign(Gtk.Align.START)
        cols.pack_start(self._col_left, True, True, 0)
        cols.pack_start(self._col_right, True, True, 0)
        self._cols_box = cols
        scroll.add(cols)
        root.pack_start(scroll, True, True, 0)
        # 兼容旧引用
        body = self._col_left

        # ---- 卡片 1：开关与触发 ----
        c1 = Card("基本与触发", "控制什么时候进入屏保，以及全屏游戏/视频时不打扰。")
        self.w_enable = make_switch(True)
        c1.add_row("启用动态屏保 (ENABLE)", self.w_enable, "关闭后停止守护服务并禁用开机自启；开启后立即启动服务。")

        self.w_idle = make_spin(1, 1, 240, 1, 0)
        self.w_idle.set_width_chars(6)
        self.lbl_idle_unit = Gtk.Label(label="分钟")
        c1.add_row("空闲触发时间 (IDLE_MINUTES)", self.w_idle,
                   "无键盘/鼠标活动多久后进入屏保（整数分钟，1~240）。", self.lbl_idle_unit)

        self.w_skip_fs = make_switch(True)
        c1.add_row("全屏程序时不触发 (SKIP_FULLSCREEN)", self.w_skip_fs,
                   "游戏、全屏视频等处于全屏状态时保持不锁屏，推荐开启。")

        self.w_move_px = make_spin(60, 0, 1000, 5, 0)
        self.lbl_px_unit = Gtk.Label(label="像素 / 0.4秒")
        c1.add_row("鼠标唤醒位移阈值 (MOVE_PX)", self.w_move_px,
                   "防止无线鼠标原地抖动误唤醒密码框；默认 60。", self.lbl_px_unit)

        self.w_grace = make_spin(1, 0, 60, 1, 0)
        self.lbl_grace_unit = Gtk.Label(label="秒")
        c1.add_row("启动宽限时间 (GRACE_SEC)", self.w_grace,
                   "屏保刚启动的宽限期内，残留按键不会立刻弹出密码框。", self.lbl_grace_unit)

        self.w_poll = make_spin(0.5, 0.1, 10.0, 0.1, 1)
        self.lbl_poll_unit = Gtk.Label(label="秒")
        c1.add_row("空闲检测间隔 (POLL_SEC)", self.w_poll, "建议保持默认 0.5 秒。", self.lbl_poll_unit)

        self.w_power = make_switch(True)
        c1.add_row("电源策略接管 (APPLY_POWER_POLICY)", self.w_power,
                   "开启后关闭系统自带屏保、自动锁屏、空闲/合盖自动睡眠，避免与动态屏保冲突。")
        body.pack_start(c1, False, False, 0)

        # ---- 卡片 2：画面效果 ----
        c2 = Card("画面与声音", "视频解码已使用 GPU 零拷贝（vaapi + OpenGL），模糊与浮层在显卡端合成。")
        self.w_fit = make_combo([
            ("cover", "铺满裁切 cover"),
            ("tile", "同画面平铺 tile"),
        ], "cover")
        c2.add_row("画面模式 (FIT_MODE)", self.w_fit, "cover 自动按屏幕比例裁切铺满（推荐，无黑边不变形）；tile 为兼容平铺模式。")

        self.w_video_res = make_combo([
            ("720", "720P（默认·最省显卡）"),
            ("1080", "1080P（全高清·均衡）"),
            ("2k", "2K（2560×1440·最清晰）"),
        ], "720")
        self.w_video_res.set_size_request(230, -1)
        c2.add_row("画面清晰度 (VIDEO_RES)", self.w_video_res,
                   "空闲时提前转码缓存到对应清晰度，播放仍走显卡硬解；720P 最省，2K 最清晰。切换后新缓存约十几秒自动生成。")

        self.w_video_fps = make_combo([
            ("30", "30 帧（默认·省电）"),
            ("60", "60 帧（更流畅）"),
        ], "30")
        self.w_video_fps.set_size_request(230, -1)
        c2.add_row("播放帧率 (VIDEO_FPS)", self.w_video_fps,
                   "30 帧动态壁纸观感流畅且显卡占用低；60 帧更丝滑但 GPU 占用约翻倍。")

        self.w_sync_sw = make_switch(True)
        c2.add_row("同步系统壁纸 (SYNC_SYSTEM_WALLPAPER)", self.w_sync_sw,
                   "做缓存时同步替换当前桌面各工作区与锁屏壁纸（Wayland/Treeland 直接写入，旧 DDE 走兼容接口）：视频取第一帧，裁切模式与屏保一致。")

        self.w_blur = make_combo([
            ("0", "0 - 关闭模糊"),
            ("1", "1 - 轻微虚化"),
            ("2", "2 - 稍强虚化"),
        ], "1")
        c2.add_row("背景虚化强度 (BLUR)", self.w_blur, "推荐 1 轻微虚化；纯 GPU 着色器模糊，几乎不增加 CPU 占用。")

        self.w_dim = make_spin(0.3, 0.0, 1.0, 0.05, 2)
        self.lbl_dim_unit = Gtk.Label(label="（0~1）")
        c2.add_row("画面变暗强度 (DIM)", self.w_dim, "取值 0~1，0=不变暗、1=最暗，建议 0.1~0.3。", self.lbl_dim_unit)

        self.w_mute = make_switch(True)
        c2.add_row("静音播放 (MUTE)", self.w_mute, "开启=静音（yes），关闭=播放视频原声（no）。")
        body.pack_start(c2, False, False, 0)

        # ---- 卡片 3：浮层 ----
        c3 = Card("登录页浮层", "控制头像、用户名、时间与日期浮层是否叠加。")
        self.w_avatar_on = make_switch(True)
        self.w_avatar_on.connect("notify::active", lambda *_: self.sync_sensitivity())
        c3.add_row("显示头像与时间 (SHOW_AVATAR)", self.w_avatar_on, "显示头像/用户名/时间/日期；关闭后画面仍按上面的参数模糊/变暗，但不叠加文字。")

        av_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.w_avatar_path = Gtk.Entry()
        self.w_avatar_path.set_placeholder_text("留空自动使用系统用户头像")
        av_box.pack_start(self.w_avatar_path, True, True, 0)
        btn_browse = Gtk.Button(label="浏览…")
        btn_browse.connect("clicked", self.on_browse_avatar)
        btn_clear = Gtk.Button(label="清空")
        btn_clear.connect("clicked", lambda *_: self.w_avatar_path.set_text(""))
        av_box.pack_start(btn_browse, False, False, 0)
        av_box.pack_start(btn_clear, False, False, 0)
        self.btn_browse = btn_browse
        self.btn_clear_av = btn_clear
        c3.add_row("自定义头像 (AVATAR_PATH)", av_box, "支持 png/jpg 图片路径；路径中不能包含空格或 #。")
        body.pack_start(c3, False, False, 0)

        # ---- 卡片 4：解锁与密码 ----
        c4 = Card("解锁与密码", "默认使用系统登录密码（PAM 验证），不保存明文密码。")
        self.w_req_pw = make_switch(True)
        self.w_req_pw.connect("notify::active", lambda *_: self.sync_sensitivity())
        c4.add_row("解锁需要输入密码 (REQUIRE_PASSWORD)", self.w_req_pw,
                   "开启：动鼠标/按键后弹出密码框；关闭：动鼠标/按键直接退出屏保回桌面。")

        self.w_timeout = make_spin(20, 3, 600, 5, 0)
        self.lbl_timeout_unit = Gtk.Label(label="秒")
        c4.add_row("密码框自动隐藏 (PROMPT_TIMEOUT)", self.w_timeout,
                   "密码框无输入多少秒后退回屏保画面（期间可再按键唤醒）。", self.lbl_timeout_unit)

        self.w_lock_pw = Gtk.Entry()
        self.w_lock_pw.set_visibility(False)
        self.w_lock_pw.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        self.w_lock_pw.set_placeholder_text("留空 = 使用系统登录密码（推荐）")
        self.w_lock_pw.connect("icon-press", self.on_toggle_pw_vis)
        self.w_lock_pw.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY, "view-reveal-symbolic")
        self.w_lock_pw.set_icon_tooltip_text(Gtk.EntryIconPosition.SECONDARY, "显示 / 隐藏密码")
        c4.add_row("后备明文密码 (LOCK_PASSWORD)", self.w_lock_pw,
                   "一般留空即可。若填写自定义密码，密码中不能包含空格、# 或引号（脚本加载方式限制）。")
        body.pack_start(c4, False, False, 0)

        self._cards = [c1, c2, c3, c4]
        self._col_right.set_no_show_all(True)
        self._col_right.hide()
        self._apply_column_layout(one_time=True)

        # 底部固定操作栏：紧贴窗口最下沿
        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bottom.get_style_context().add_class("bottom-bar")
        bottom.set_margin_top(7)
        bottom.set_margin_bottom(8)
        bottom.set_margin_start(12)
        bottom.set_margin_end(12)
        self._bottom_box = bottom

        self.lbl_msg = Gtk.Label(label="", xalign=0, ellipsize=Pango.EllipsizeMode.END)
        bottom.pack_start(self.lbl_msg, True, True, 0)

        self.btn_apply = Gtk.Button(label="应用")
        self.btn_apply.get_style_context().add_class("primary-apply")
        self.btn_apply.connect("clicked", self.on_apply)
        bottom.pack_end(self.btn_apply, False, False, 0)

        self.btn_cancel = Gtk.Button(label="取消")
        self.btn_cancel.get_style_context().add_class("cancel-btn")
        self.btn_cancel.connect("clicked", self.on_cancel)
        bottom.pack_end(self.btn_cancel, False, False, 0)

        self.btn_test = Gtk.Button(label="测试运行")
        self.btn_test.get_style_context().add_class("test-btn")
        self.btn_test.connect("clicked", self.on_test)
        bottom.pack_end(self.btn_test, False, False, 0)

        self.btn_sync = Gtk.Button(label="同步壁纸")
        self.btn_sync.set_tooltip_text("读取 Fresco 当前各显示器壁纸（含视频与静态图片），按当前所选清晰度/帧率立即生成缓存并刷新播放清单。")
        self.btn_sync.connect("clicked", self.on_sync_wallpaper)
        bottom.pack_end(self.btn_sync, False, False, 0)
        root.pack_start(bottom, False, False, 0)

        # 快捷键 Ctrl+S 应用
        accel = Gtk.AccelGroup()
        accel.connect(Gdk.keyval_from_name("s"), Gdk.ModifierType.CONTROL_MASK, 0,
                      lambda *_: (self.on_apply(), True)[1])
        self.add_accel_group(accel)

        self.load_values()
        self.saved_snapshot = self.collect_values(raw=True)
        self.connect_widgets_dirty()
        self.sync_sensitivity()
        self.update_status_pills()
        self.set_dirty(False, "配置已加载（修改后点击「应用」生效）")
        GLib.timeout_add_seconds(2, self.auto_refresh_status)
        # 固定双栏布局：首次显示后排布卡片并收缩到内容自然高度、禁止缩放与最大化
        self.connect("realize", lambda *_: GLib.timeout_add(120, self._init_fixed_layout))
        self.connect("window-state-event", self._prevent_maximize)

    # ---------- 固定窗口布局 ----------
    def _on_titlebar_press(self, _widget, event):
        if event.type == Gdk.EventType.BUTTON_PRESS and event.button == 1:
            self.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
            return True
        return False

    def _prevent_maximize(self, _win, event):
        if event.changed_mask & Gdk.WindowState.MAXIMIZED:
            self.unmaximize()
        return False

    def _init_fixed_layout(self):
        col_w = (self.FIXED_W - 56) // 2
        self._apply_column_layout(force_two_col=True, one_time=True, col_width=col_w)
        self.unmaximize()
        self.resize(self.FIXED_W, 620)
        GLib.timeout_add(120, self._shrink_to_content)
        return False

    def _shrink_to_content(self):
        root_box = self.get_children()[0]
        chrome_h = self._scroll.get_margin_top() + self._scroll.get_margin_bottom()
        for ch in root_box.get_children():
            if ch is self._scroll or not ch.get_visible():
                continue
            chrome_h += ch.get_allocation().height + ch.get_margin_top() + ch.get_margin_bottom()

        def col_h(col):
            s = col.get_margin_top() + col.get_margin_bottom()
            for c in col.get_children():
                if c.get_visible():
                    s += c.get_allocation().height + c.get_margin_top() + c.get_margin_bottom()
            return s

        cols_parent = self._col_left.get_parent()
        cols_margin = cols_parent.get_margin_top() + cols_parent.get_margin_bottom()
        need_h = int(chrome_h + max(col_h(self._col_left), col_h(self._col_right)) + cols_margin + 4)

        self.set_size_request(self.FIXED_W, need_h)
        self.resize(self.FIXED_W, need_h)
        self.set_resizable(False)

        def center_on_primary():
            disp = Gdk.Display.get_default()
            mon = disp.get_primary_monitor() or disp.get_monitor(0)
            wa = mon.get_workarea()
            w, h = self.get_size()
            self.move(wa.x + max(0, (wa.width - w) // 2), wa.y + max(0, (wa.height - h) // 2))
            return False

        GLib.timeout_add(100, center_on_primary)
        return False

    def _col_heights(self, width=None):
        hs = []
        for c in self._cards:
            if width:
                _, nat = c.get_preferred_height_for_width(max(200, width))
            else:
                _, nat = c.get_preferred_height()
            hs.append(nat + c.get_margin_top() + c.get_margin_bottom())
        return hs

    def _partition_cards(self, hs):
        """把卡片按原顺序分成两列，用最长作业优先思路让左右总高度最接近。
        返回 (左列原索引列表, 右列原索引列表)。"""
        order = sorted(range(len(hs)), key=lambda i: -hs[i])
        left_idx, right_idx = [], []
        lh = rh = 0
        for i in order:
            if lh <= rh:
                left_idx.append(i)
                lh += hs[i]
            else:
                right_idx.append(i)
                rh += hs[i]
        left_idx.sort()
        right_idx.sort()
        return left_idx, right_idx

    def _apply_column_layout(self, force_two_col=None, one_time=False, col_width=None):
        """根据目标宽度决定单栏/双栏，并均衡左右卡片高度。"""
        if not self._cards:
            return
        two = True
        hs = self._col_heights(col_width) if two else self._col_heights()
        left_idx, right_idx = self._partition_cards(hs) if two else (list(range(len(self._cards))), [])
        signature = (two, tuple(left_idx), tuple(right_idx))
        if signature == getattr(self, "_layout_sig", None) and not one_time:
            return
        self._layout_sig = signature
        self._two_col = two
        for c in self._cards:
            parent = c.get_parent()
            if parent is not None:
                parent.remove(c)
        if two:
            self._col_right.set_no_show_all(False)
            self._col_right.show()
        else:
            self._col_right.set_no_show_all(True)
            self._col_right.hide()
        for i in left_idx:
            self._col_left.pack_start(self._cards[i], False, False, 0)
        for i in right_idx:
            self._col_right.pack_start(self._cards[i], False, False, 0)
        if self.get_visible():
            self._col_left.show_all()
            if right_idx:
                self._col_right.show_all()

    # ---------- 值读写 ----------
    def load_values(self):
        c = read_script_config()
        svc_active, svc_enabled, _ = service_state()
        # ENABLE 同时受脚本变量与 systemd 服务状态影响，界面开关以「服务已启用且在运行」为准，避免假开启
        en = (c.get("ENABLE") == "true") and svc_enabled
        self.w_enable.set_active(en)
        self.w_idle.set_value(int(float(c.get("IDLE_MINUTES") or 1)))
        self.w_skip_fs.set_active(c.get("SKIP_FULLSCREEN") == "true")
        self.w_move_px.set_value(int(float(c.get("MOVE_PX") or 60)))
        self.w_grace.set_value(int(float(c.get("GRACE_SEC") or 1)))
        self.w_poll.set_value(float(c.get("POLL_SEC") or 0.5))
        self.w_power.set_active(c.get("APPLY_POWER_POLICY") == "true")
        self.w_fit.set_active_id(c.get("FIT_MODE") or "cover")
        vr = (c.get("VIDEO_RES") or "720").lower()
        self.w_video_res.set_active_id({"720": "720", "1080": "1080", "2k": "2k", "1440": "2k"}.get(vr, "720"))
        self.w_video_fps.set_active_id("60" if str(c.get("VIDEO_FPS")) == "60" else "30")
        self.w_sync_sw.set_active(c.get("SYNC_SYSTEM_WALLPAPER", "true") != "false")
        self.w_blur.set_active_id(str(int(float(c.get("BLUR") or 0))))
        self.w_dim.set_value(float(c.get("DIM") or 0.0))
        self.w_mute.set_active(c.get("MUTE") == "yes")
        self.w_avatar_on.set_active(c.get("SHOW_AVATAR") == "true")
        self.w_avatar_path.set_text(c.get("AVATAR_PATH", ""))
        self.w_req_pw.set_active(c.get("REQUIRE_PASSWORD") == "true")
        self.w_timeout.set_value(int(float(c.get("PROMPT_TIMEOUT") or 20)))
        self.w_lock_pw.set_text(c.get("LOCK_PASSWORD", ""))

    def collect_values(self, raw=False):
        g = lambda b: "true" if b.get_active() else "false"
        return {
            "ENABLE": g(self.w_enable),
            "IDLE_MINUTES": str(int(self.w_idle.get_value())),
            "FIT_MODE": self.w_fit.get_active_id() or "cover",
            "VIDEO_RES": self.w_video_res.get_active_id() or "720",
            "VIDEO_FPS": self.w_video_fps.get_active_id() or "30",
            "SYNC_SYSTEM_WALLPAPER": "true" if self.w_sync_sw.get_active() else "false",
            "MUTE": "yes" if self.w_mute.get_active() else "no",
            "SKIP_FULLSCREEN": g(self.w_skip_fs),
            "APPLY_POWER_POLICY": g(self.w_power),
            "POLL_SEC": f"{self.w_poll.get_value():.1f}",
            "MOVE_PX": str(int(self.w_move_px.get_value())),
            "GRACE_SEC": str(int(self.w_grace.get_value())),
            "BLUR": self.w_blur.get_active_id() or "0",
            "DIM": f"{self.w_dim.get_value():.2f}".rstrip("0").rstrip(".") or "0",
            "SHOW_AVATAR": g(self.w_avatar_on),
            "AVATAR_PATH": self.w_avatar_path.get_text().strip(),
            "REQUIRE_PASSWORD": g(self.w_req_pw),
            "PROMPT_TIMEOUT": str(int(self.w_timeout.get_value())),
            "LOCK_PASSWORD": self.w_lock_pw.get_text(),
        }

    def validate_values(self, vals):
        if vals["ENABLE"] == "true":
            pass
        for k in ("POLL_SEC", "DIM"):
            try:
                float(vals[k])
            except ValueError:
                return f"{k} 不是有效数字"
        for k in ("IDLE_MINUTES", "PROMPT_TIMEOUT"):
            if int(vals[k]) < 1:
                return f"{k} 必须大于 0"
        for k, v in vals.items():
            if not SAFE_TOKEN_RE.match(v):
                return (f"配置项 {k} 的值含有脚本不支持的字符：\n「{v}」\n"
                        "脚本通过 shell eval 加载配置，值中不能包含空格、#、引号、$、` 等字符。")
        av = vals["AVATAR_PATH"]
        if vals["SHOW_AVATAR"] == "true" and av and not os.path.isfile(os.path.expanduser(av)):
            return f"自定义头像文件不存在：{av}\n（如想用默认头像请清空该路径）"
        return None

    # ---------- 状态与脏标记 ----------
    def connect_widgets_dirty(self):
        for w in (self.w_enable, self.w_skip_fs, self.w_power, self.w_mute,
                  self.w_avatar_on, self.w_req_pw, self.w_sync_sw):
            w.connect("notify::active", self.on_any_change)
        for sp in (self.w_idle, self.w_move_px, self.w_grace, self.w_poll,
                   self.w_dim, self.w_timeout):
            sp.connect("value-changed", self.on_any_change)
        for c in (self.w_fit, self.w_blur, self.w_video_res, self.w_video_fps):
            c.connect("changed", self.on_any_change)
        for e in (self.w_avatar_path, self.w_lock_pw):
            e.connect("changed", self.on_any_change)

    def on_any_change(self, *_):
        dirty = (self.collect_values(raw=True) != self.saved_snapshot)
        self.set_dirty(dirty)

    def set_dirty(self, dirty, text=None):
        self.dirty = dirty
        if text:
            self.lbl_msg.set_text(text)
            self.lbl_msg.get_style_context().remove_class("dirty-badge")
        elif dirty:
            self.lbl_msg.get_style_context().remove_class("ok-text")
            self.lbl_msg.set_text("● 有未保存的修改")
            self.lbl_msg.get_style_context().add_class("dirty-badge")
        else:
            self.lbl_msg.set_text("已保存并生效")
            self.lbl_msg.get_style_context().remove_class("dirty-badge")

    def sync_sensitivity(self):
        av_on = self.w_avatar_on.get_active()
        self.w_avatar_path.set_sensitive(av_on)
        self.btn_browse.set_sensitive(av_on)
        self.btn_clear_av.set_sensitive(av_on)
        pw_on = self.w_req_pw.get_active()
        self.w_timeout.set_sensitive(pw_on)
        self.w_lock_pw.set_sensitive(pw_on)

    def update_status_pills(self):
        active, enabled, mpv_n = service_state()
        self.lbl_svc.set_markup(
            f"服务：<span foreground='{'#16a34a' if active else '#dc2626'}' weight='bold'>"
            f"{'● 运行中' if active else '○ 未运行'}</span>"
        )
        self.lbl_auto.set_markup(f"开机自启：<b>{'已开启' if enabled else '已关闭'}</b>")
        self.lbl_mpv.set_markup(
            f"屏保画面：<b>{'正在播放（%d 个 mpv）' % mpv_n if mpv_n else '未播放（待命）'}</b>"
        )

    def auto_refresh_status(self):
        self.update_status_pills()
        return True

    # ---------- 交互事件 ----------
    def on_browse_avatar(self, *_):
        dialog = Gtk.FileChooserNative.new(
            "选择头像图片", self, Gtk.FileChooserAction.OPEN, "选择", "取消"
        )
        flt = Gtk.FileFilter()
        flt.set_name("图片文件")
        flt.add_mime_type("image/png")
        flt.add_mime_type("image/jpeg")
        flt.add_pattern("*.png")
        flt.add_pattern("*.jpg")
        flt.add_pattern("*.jpeg")
        dialog.add_filter(flt)
        resp = dialog.run()
        if resp == Gtk.ResponseType.ACCEPT:
            path = dialog.get_filename() or ""
            self.w_avatar_path.set_text(path)
        dialog.destroy()

    def on_toggle_pw_vis(self, *_):
        cur = self.w_lock_pw.get_visibility()
        self.w_lock_pw.set_visibility(not cur)
        icon = "view-conceal-symbolic" if not cur else "view-reveal-symbolic"
        self.w_lock_pw.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY, icon)

    def on_cancel(self, *_):
        # 丢弃未保存修改并关闭窗口（脚本配置区从未被未应用修改污染，无需回滚磁盘）
        self.destroy()
        return True

    def apply_to_disk(self, vals, force_enable=False):
        """把 vals 写入脚本并同步 systemd 服务状态。返回 (ok, message)。"""
        cur = read_script_config()
        try:
            os.makedirs(BACKUP_DIR, exist_ok=True)
            shutil.copy2(SCRIPT, os.path.join(BACKUP_DIR, "fresco-screensaver.sh.pre-gui"))
        except Exception:
            pass

        # 先写非 ENABLE 键（仅写发生变化的，减少不必要的热重载）
        pairs = []
        for k in CONFIG_KEYS:
            if k == "ENABLE":
                continue
            if vals[k] != cur.get(k, ""):
                pairs.extend([k, vals[k]])
        if pairs:
            rc, out, err = run_cmd([SCRIPT, "set"] + pairs, timeout=25)
            if rc != 0:
                return False, f"保存失败：{err or out}"

        target_enable = True if force_enable else (vals["ENABLE"] == "true")
        script_en = read_script_config().get("ENABLE") == "true"
        svc_active, _, _ = service_state()

        if target_enable and (not script_en or not svc_active):
            rc, out, err = run_cmd([SCRIPT, "on"], timeout=20)
            if rc != 0:
                return False, f"启动服务失败：{err or out}"
            # ENABLE 从 false 改 true 时上面 set 已经写过或 on 已写 true
        elif not target_enable and (script_en or svc_active):
            rc, out, err = run_cmd([SCRIPT, "off"], timeout=20)
            if rc != 0:
                return False, f"关闭服务失败：{err or out}"

        self.saved_snapshot = self.collect_values(raw=True)
        if force_enable:
            # force_enable 只把 ENABLE=true 写入了磁盘，同步界面开关与实际一致
            self.w_enable.set_active(True)
            self.saved_snapshot["ENABLE"] = "true"
        return True, "已保存，守护进程已自动热重载"

    def on_apply(self, *_):
        vals = self.collect_values()
        err = self.validate_values(vals)
        if err:
            self.show_message("参数有误", err, Gtk.MessageType.ERROR)
            return
        ok, msg = self.apply_to_disk(vals)
        if not ok:
            self.show_message("应用失败", msg, Gtk.MessageType.ERROR)
            return
        import time as _time
        self.set_dirty(False, f"✔ 已应用并热生效（{_time.strftime('%H:%M:%S')}）· {msg}")
        self.lbl_msg.get_style_context().add_class("ok-text")
        self.lbl_msg.set_tooltip_text("参数已写入脚本配置区，守护服务已自动热重载，无需重启。")
        self.update_status_pills()

    def on_sync_wallpaper(self, *_):
        vals = self.collect_values()
        err = self.validate_values(vals)
        if err:
            self.show_message("参数有误，无法同步", err, Gtk.MessageType.ERROR)
            return
        # 先把界面当前选择的清晰度/帧率写入配置，确保同步缓存用的就是界面上选的档位
        ok, msg = self.apply_to_disk(vals)
        if not ok:
            self.show_message("保存当前设置失败，未同步", msg, Gtk.MessageType.ERROR)
            return
        self.btn_sync.set_sensitive(False)
        self.btn_sync.set_label("同步中…")
        self.set_dirty(False, f"⏳ 正在按 Fresco 最新壁纸生成 {vals['VIDEO_RES'].upper()} / {vals['VIDEO_FPS']}帧 缓存，请稍候…")
        t = threading.Thread(target=self._sync_worker, daemon=True)
        t.start()

    def _sync_worker(self):
        rc, out, err = run_cmd([SCRIPT, "sync-wallpaper"], timeout=150)
        GLib.idle_add(self._on_sync_done, rc, out, err)

    def _on_sync_done(self, rc, out, err):
        self.btn_sync.set_sensitive(True)
        self.btn_sync.set_label("同步壁纸")
        import time as _time
        if rc == 0:
            body = out.strip()
            self.set_dirty(False, f"✔ 壁纸已同步（{_time.strftime('%H:%M:%S')}）· 缓存已生成，下次触发即为最新壁纸")
            self.lbl_msg.get_style_context().add_class("ok-text")
            self.show_message("同步壁纸成功", body or "已按 Fresco 当前壁纸生成缓存。", Gtk.MessageType.INFO)
        else:
            self.set_dirty(False, f"✘ 壁纸同步失败：{(err or out).strip()[:80]}")
            self.show_message("同步壁纸失败", (err or out or "未知错误").strip(), Gtk.MessageType.ERROR)
        self.update_status_pills()
        return False

    def on_test(self, *_):
        vals = self.collect_values()
        err = self.validate_values(vals)
        if err:
            self.show_message("参数有误，无法测试", err, Gtk.MessageType.ERROR)
            return
        # 测试运行必须先让屏保处于启用状态且守护服务在跑
        ok, msg = self.apply_to_disk(vals, force_enable=True)
        if not ok:
            self.show_message("测试前保存失败", msg, Gtk.MessageType.ERROR)
            return
        rc, out, err = run_cmd([SCRIPT, "test"], timeout=10)
        if rc != 0:
            self.show_message("触发测试失败", err or out or msg, Gtk.MessageType.ERROR)
            return
        self.set_dirty(
            False,
            "▶ 已触发测试屏保！动鼠标/按键→输密码回车解锁（Esc 退回视频画面）",
        )
        self.lbl_msg.get_style_context().add_class("ok-text")
        self.lbl_msg.set_tooltip_text(
            "测试屏保正在启动。\n"
            "1. 动鼠标或按任意键弹出密码框（若关闭密码解锁则直接回桌面）\n"
            "2. 输入密码后按回车即可解锁退出\n"
            "3. 按 Esc 可隐藏密码框回到视频画面\n"
            "本设置窗口会保留在桌面上，解锁后可继续修改。"
        )
        self.update_status_pills()

    def show_message(self, title, text, mtype):
        md = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=mtype,
            buttons=Gtk.ButtonsType.OK, text=title,
        )
        md.format_secondary_text(text)
        md.run()
        md.destroy()


def self_test():
    """无交互自检：实例化窗口、校验读写一致性、截图窗口本身用于目视检查，不修改磁盘配置。"""
    win = SettingsWindow()
    win.show_all()

    def snap():
        # 先校验当前读出的值能通过校验
        vals = win.collect_values()
        err = win.validate_values(vals)
        print("SELFTEST values:", vals)
        print("SELFTEST validation:", err or "OK")
        if err:
            sys.exit(2)
        # 测试一下修改检测逻辑（改完立即改回）
        orig = win.w_dim.get_value()
        win.w_dim.set_value(round(orig + 0.05, 2))
        assert win.dirty is True, "dirty 检测失效"
        win.w_dim.set_value(orig)
        assert win.dirty is False, "恢复后 dirty 未消除"

        win_d = win.get_window()
        pb = Gdk.pixbuf_get_from_window(win_d, 0, 0, win_d.get_width(), win_d.get_height())
        out = "/tmp/fresco-settings-selftest.png"
        pb.savev(out, "png", [], [])
        print("SELFTEST screenshot saved:", out, pb.get_width(), pb.get_height())
        win.destroy()
        Gtk.main_quit()
        return False

    GLib.timeout_add(1500, snap)
    Gtk.main()


def shot_mode(path):
    """以固定窗口布局打开窗口并截图（截取窗口真实可见区域）。"""
    win = SettingsWindow()
    win.show_all()

    def do_snap():
        win_d = win.get_window()
        pb = Gdk.pixbuf_get_from_window(win_d, 0, 0, win_d.get_width(), win_d.get_height())
        pb.savev(path, "png", [], [])
        al = win.get_allocation()
        print(f"SHOT saved: {path} {pb.get_width()}x{pb.get_height()} pos=({al.x},{al.y}) two_col={win._two_col} max={win.is_maximized()}")
        win.destroy()
        Gtk.main_quit()
        return False

    GLib.timeout_add(1200, do_snap)
    Gtk.main()


if __name__ == "__main__":
    for a in sys.argv[1:]:
        if a.startswith("--shot="):
            shot_mode(a.split("=", 1)[1])
            sys.exit(0)
    if "--self-test" in sys.argv:
        self_test()
    else:
        w = SettingsWindow()
        w.connect("destroy", Gtk.main_quit)
        w.show_all()
        Gtk.main()
