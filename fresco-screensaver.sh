#!/usr/bin/env bash
# ==============================================================================
# Fresco 动态屏保（无密码、动鼠标回桌面）
#   空闲后全屏播放 Fresco 当前各显示器的视频壁纸，动一下鼠标/按键即退出回桌面，
#   不锁屏、不要密码。以后在 Fresco 里换壁纸，屏保会自动跟着换。
#
# 推荐用服务方式（已默认开启自启），命令立刻返回、不占终端：
#   ~/fresco-screensaver.sh lock     立即锁屏（播放 Fresco 动态屏保，输密码解锁）
#   ~/fresco-screensaver.sh stop     立刻结束正在播放的屏保
#   ~/fresco-screensaver.sh status   查看当前配置与运行状态
#   ~/fresco-screensaver.sh set BLUR 1 DIM 0.12   改参数并立即生效（无需重启服务）
#   也可直接编辑本脚本顶部「配置区」并保存，会自动生效
#   ~/fresco-screensaver.sh on       启用并启动开机自启服务
#   ~/fresco-screensaver.sh off      停止并关闭开机自启服务
#   ~/fresco-screensaver.sh install-power / restore-power
#                                    单独应用 / 恢复电源与锁屏策略
#   无参数 / help                   显示帮助手册
#   daemon                          前台运行守护进程（systemd 服务所调用）
#   注：横线可省略，test / --test / -t 均可；也可用 bash 或 sh 执行。
# ==============================================================================

# >>> 配置区开始（唯一配置来源；可直接编辑，或用 set 命令改，改完自动生效） >>>
ENABLE=true             # 总开关：true=启用空闲动态屏保，false=禁用
IDLE_MINUTES=10  # 等待时间（分钟）：空闲多久后进入动态屏保（不锁屏）






FIT_MODE=cover          # 画面模式：cover=高度自适应铺满裁切（无黑边不变形）| tile=同画面平铺
MUTE=yes                # 屏保视频是否静音：yes / no
SKIP_FULLSCREEN=true    # 已有全屏程序（游戏/全屏视频）时不触发：true / false
APPLY_POWER_POLICY=true # 启动时自动关闭系统锁屏/关屏/唤醒密码，避免打断屏保：true / false
POLL_SEC=0.5            # 空闲检测间隔（秒）
MOVE_PX=60              # 鼠标唤醒阈值：0.4 秒内实际位移超过该像素才算「动鼠标」（过滤无线鼠标原地抖动）
GRACE_SEC=1  # 屏保启动后的宽限（秒），避免刚触发时手还在键盘上导致误弹密码框


BLUR=1  # 轻微虚化：0=关闭，1=轻微(推荐)，2=稍强










DIM=0.3  # 变暗强度：0=不变暗，0.1~0.3 由轻到明显
SHOW_AVATAR=true       # 登录页式浮层（圆形头像+用户名+时间+日期）：true / false
AVATAR_PATH=           # 自定义头像路径；留空则自动用当前系统用户头像
REQUIRE_PASSWORD=true  # 动鼠标/按键后要输入密码才解锁：true / false（false=直接回桌面）
PROMPT_TIMEOUT=20      # 密码框无输入多少秒后退回屏保（秒）
LOCK_PASSWORD=  # 明文后备密码；留空则直接用系统用户密码（PAM 验证）


VIDEO_RES=720  # 画面清晰度（预转码缓存短边）：720(默认·最省显卡) / 1080 / 2k(2K 原生清晰度)
SYNC_SYSTEM_WALLPAPER=true  # 做缓存时同步替换该系统桌面的所有系统壁纸（视频取第一帧，模式与屏保一致）：true / false






VIDEO_FPS=30  # 视频帧率：30(默认·省电) / 60(更流畅·占用略高)







# <<< 配置区结束 >>>

LOG_FILE="/home/chenchao/WorkBuddy/2026-12-24-13-10-51/logs/fresco-screensaver.log"
PID_FILE="/tmp/fresco-video-screensaver.pids"
TRIGGER_FILE="/tmp/fresco-screensaver.trigger"
WP_SWITCH_FILE="/tmp/fresco-screensaver.wpswitch"
STOP_FILE="/tmp/fresco-screensaver.stop"
ACT_FILE="/tmp/fresco-screensaver.activity"
MOVEPX_FILE="/tmp/fresco-screensaver.movepx"
EXPECTED_FILE="/tmp/fresco-screensaver.expected"
RELOAD_FILE="/tmp/fresco-screensaver.reload"
CFG_FILE="$HOME/.config/fresco/config.toml"
SERVICE="fresco-video-screensaver.service"
SCRIPT_PATH="/home/chenchao/fresco-screensaver.sh"
CONFIG_KEYS="ENABLE IDLE_MINUTES FIT_MODE MUTE SKIP_FULLSCREEN APPLY_POWER_POLICY POLL_SEC MOVE_PX GRACE_SEC BLUR DIM SHOW_AVATAR AVATAR_PATH REQUIRE_PASSWORD PROMPT_TIMEOUT LOCK_PASSWORD VIDEO_RES VIDEO_FPS SYNC_SYSTEM_WALLPAPER"
SCRIPT_MTIME_FILE="/tmp/fresco-screensaver.mtime"
DAEMON_PID_FILE="/tmp/fresco-screensaver.daemon.pid"
DLG_FILE="$HOME/.local/share/fresco-screensaver/lock_dialog.py"
DLG_WL_FILE="$HOME/.local/share/fresco-screensaver/lock_dialog_wayland.py"
DLG_CMD_FILE="/tmp/fresco-screensaver-dlg.cmd"
DLG_RC_FILE="/tmp/fresco-screensaver-dlg.rc"

# ---------- X11 环境兜底：兼容 X11(:0) 与 Treeland Wayland 会话(:1 + treeland-xauthority) ----------
resolve_x_display() {
    local d xa
    for d in "${DISPLAY:-}" :1 :0; do
        for xa in "${XAUTHORITY:-}" "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/treeland-xauthority" "$HOME/.Xauthority"; do
            [ -n "$d" ] || continue
            if DISPLAY="$d" XAUTHORITY="$xa" xrandr --listmonitors >/dev/null 2>&1; then
                export DISPLAY="$d" XAUTHORITY="$xa"
                return 0
            fi
        done
    done
    return 1
}
if ! resolve_x_display; then
    export DISPLAY="${DISPLAY:-:0}"
    export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
    # 守护进程开机自启时 XWayland 可能还没起来，等它就绪
    if [ "${1:-}" = "daemon" ]; then
        for _ in $(seq 1 240); do
            sleep 0.5
            resolve_x_display && break
        done
    fi
fi

# 当前是否是 Treeland Wayland 会话：
# X11 会话里 treeland-sd.socket/treeland-xwayland 可能残留或被误激活，绝不能只看 treeland.socket；
# 以 Treeland 合成器进程为准（X11 下为假），XWayland 用 treeland-xauthority 作为兜底。
is_treeland_session() {
    pgrep -x treeland >/dev/null 2>&1 && return 0
    if [ "${DISPLAY:-}" = ":1" ] && [ "${XAUTHORITY:-}" = "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/treeland-xauthority" ]; then
        return 0
    fi
    return 1
}
# X11 会话清掉可能残留的 WAYLAND_DISPLAY，避免后续子进程误判为 Wayland
is_treeland_session || unset WAYLAND_DISPLAY

mkdir -p "$(dirname "$LOG_FILE")"
log() { local _ts; printf -v _ts '%(%F %T)T' -1; printf '%s %s\n' "$_ts" "$*" >> "$LOG_FILE"; }

# 加载生效配置：唯一来源是脚本顶部「配置区」，解析 键=值（兼容 sh）
load_config() {
    # 纯 bash 解析配置区（原 python 解析每次调用多耗 ~40ms）
    local in_block=0 line k v
    while IFS= read -r line; do
        case "$line" in
            *配置区开始*) in_block=1; continue ;;
            *配置区结束*) break ;;
        esac
        [ "$in_block" = "1" ] || continue
        case "$line" in
            [A-Z_]*=*) ;;
            *) continue ;;
        esac
        k="${line%%=*}"
        case "$k" in *[!A-Z_]*|"") continue ;; esac
        case " $CONFIG_KEYS " in *" $k "*) ;; *) continue ;; esac
        v="${line#*=}"
        v="${v%%#*}"
        v="${v#"${v%%[![:space:]]*}"}"
        v="${v%"${v##*[![:space:]]}"}"
        [ -n "$v" ] && eval "$k=\$v" 2>/dev/null
    done < "$SCRIPT_PATH"
    case "${VIDEO_RES,,}" in
        1080) VIDEO_RES=1080 ;;
        2k|1440) VIDEO_RES=2k ;;
        *) VIDEO_RES=720 ;;
    esac
    case "${VIDEO_FPS:-30}" in
        60) VIDEO_FPS=60 ;;
        *) VIDEO_FPS=30 ;;
    esac
    [ "${SYNC_SYSTEM_WALLPAPER:-true}" = "false" ] || SYNC_SYSTEM_WALLPAPER=true
    IDLE_MS=$(( IDLE_MINUTES * 60000 ))
}
load_config

# ---------- 电源/锁屏策略：关闭会打断屏保的系统行为 ----------
apply_power_policy() {
    qdbus com.deepin.ScreenSaver /com/deepin/ScreenSaver com.deepin.ScreenSaver.lockScreenAtAwake false 2>/dev/null
    qdbus com.deepin.ScreenSaver /com/deepin/ScreenSaver com.deepin.ScreenSaver.linePowerScreenSaverTimeout 0 2>/dev/null
    qdbus com.deepin.ScreenSaver /com/deepin/ScreenSaver com.deepin.ScreenSaver.batteryScreenSaverTimeout 0 2>/dev/null
    gsettings set com.deepin.dde.power line-power-lock-delay 0
    gsettings set com.deepin.dde.power battery-lock-delay 0
    gsettings set com.deepin.dde.power line-power-screen-black-delay 0
    gsettings set com.deepin.dde.power battery-screen-black-delay 0
    gsettings set com.deepin.dde.power line-power-sleep-delay 0
    gsettings set com.deepin.dde.power battery-sleep-delay 0
    gsettings set com.deepin.dde.power lid-closed-sleep false
    gsettings set com.deepin.dde.power screen-black-lock false
    gsettings set com.deepin.dde.power sleep-lock false
    log "已应用电源策略：关闭系统屏保/自动锁屏/唤醒密码/自动关屏/自动休眠（含合盖睡眠）"
}

restore_power_policy() {
    qdbus com.deepin.ScreenSaver /com/deepin/ScreenSaver com.deepin.ScreenSaver.lockScreenAtAwake true 2>/dev/null
    gsettings set com.deepin.dde.power screen-black-lock true
    gsettings set com.deepin.dde.power sleep-lock true
    log "已恢复部分电源策略（唤醒密码）；如需恢复原超时时间请到控制中心手动设置"
}

# ---------- 从 Fresco 配置 + xrandr 生成播放清单 ----------
# 每行字段：idx \t mode(gpu/cpu) \t crop_or_vf \t bright \t contrast \t shader_file(或none) \t path
# gpu 模式走 --gpu-api=opengl + --hwdec=vaapi 零拷贝 + GPU 着色器模糊/浮层 + GPU video-crop，不再逐帧 CPU 滤镜。
build_playlist() {
    /usr/bin/python3 - "$CFG_FILE" "$FIT_MODE" "$BLUR" "$DIM" "$SHOW_AVATAR" "$AVATAR_PATH" "$HOME/.local/share/fresco-screensaver/overlay.py" "${1:-}" "${2:-}" "$VIDEO_RES" "$VIDEO_FPS" <<'PY'
import concurrent.futures, hashlib, json, math, os, re, subprocess, sys, time, tomllib
cfg_file, fit_mode = sys.argv[1], sys.argv[2]
ts_arg = sys.argv[8] if len(sys.argv) > 8 else ""
blur = int(sys.argv[3]) if len(sys.argv) > 3 else 1
dim = float(sys.argv[4]) if len(sys.argv) > 4 else 0.0
show_avatar = (sys.argv[5] == "true") if len(sys.argv) > 5 else False
avatar_path = sys.argv[6] if len(sys.argv) > 6 else ""
overlay_py = sys.argv[7] if len(sys.argv) > 7 else ""
allow_tc = (sys.argv[9] == "1") if len(sys.argv) > 9 else False
res_arg = str(sys.argv[10]).lower() if len(sys.argv) > 10 else "720"
fps_arg = str(sys.argv[11]) if len(sys.argv) > 11 else "30"
short_side = 1440 if res_arg in ("2k", "1440") else (1080 if res_arg == "1080" else 720)
fps_val = 60 if fps_arg == "60" else 30
res_tag = "2k" if short_side == 1440 else str(short_side)
vlevel = "4.1" if (short_side <= 720 and fps_val == 30) else ("4.2" if short_side <= 1080 else "5.1")
try:
    cfg = tomllib.load(open(cfg_file, "rb"))
except Exception as e:
    print(f"# config error: {e}", file=sys.stderr)
    sys.exit(1)

# 视频宽高缓存（ffprobe 单次约 350ms，按文件大小+mtime 缓存后命中为 0ms）
size_cache_path = os.path.expanduser("~/.cache/fresco-screensaver/video-sizes.json")
try:
    size_cache = json.load(open(size_cache_path))
except Exception:
    size_cache = {}
size_cache_dirty = False

def file_sig(path):
    try:
        st = os.stat(path)
        return f"{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return ""

def probe_one(path):
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", path],
            text=True, timeout=5).strip()
        w, h = map(int, out.split("x"))
        return (w, h)
    except Exception:
        return (0, 0)

def cover_crop(vw, vh, w, h):
    # GPU --video-crop 矩形：源画面裁成与显示器完全相同的宽高比
    if not vw or not vh:
        return "none"
    if vw / vh > w / h:
        cw = vh * (w / h); ch = vh
    else:
        cw = vw; ch = vw * (h / w)
    cx = (vw - cw) / 2.0; cy = (vh - ch) / 2.0
    return f"{max(2, int(round(cw)))}x{max(2, int(round(ch)))}+{max(0, int(round(cx)))}+{max(0, int(round(cy)))}"

out = subprocess.check_output(["xrandr", "--listmonitors"], text=True)
mons = []
for line in out.splitlines()[1:]:
    parts = line.strip().split()
    if len(parts) < 4:
        continue
    idx = parts[0].rstrip(":")
    geom = re.sub(r"/\d+", "", parts[-2])
    size = geom.split("+")[0]
    mons.append((idx, size, parts[-1]))

bright = int(round(-dim * 100)) if dim > 0 else 0
contrast = int(round((0.96 - 1.0) * 100)) if dim > 0 else 0
fallback = cfg.get("wallpaper", {})
targets = []
for idx, size, name in mons:
    m = cfg.get("monitors", {}).get(name, {})
    kind, path = m.get("kind"), m.get("path")
    if kind in ("video", "image") and path and os.path.isfile(path):
        pass
    elif fallback.get("kind") in ("video", "image") and fallback.get("path") and os.path.isfile(fallback["path"]):
        kind, path = fallback["kind"], fallback["path"]
    else:
        continue
    targets.append((idx, size, kind, path))

# 整份播放清单缓存（由守护进程提前预生成当前/下一分钟，触发时直接输出）
try:
    base_ts = float(ts_arg) if ts_arg else time.time()
except ValueError:
    base_ts = time.time()
tm_base = time.localtime(base_ts)
stamp_min = time.strftime("%H:%M", tm_base)
stamp_day = time.strftime("%Y-%m-%d %w", tm_base)
pl_cache_dir = "/tmp/fresco-playlist-cache"
try:
    cfg_mtime = os.stat(cfg_file).st_mtime_ns
    ov_mtime = os.path.getmtime(overlay_py) if overlay_py else 0
except OSError:
    cfg_mtime, ov_mtime = 0, 0
wall_sig = hashlib.md5("|".join(f"{i}:{k}:{p}:{file_sig(p)}" for i, _, k, p in targets).encode()).hexdigest()[:12]
pl_key = hashlib.md5(f"pv3|{int(allow_tc)}|{wall_sig}|{short_side}|{fps_val}|{fit_mode}|{blur}|{dim}|{show_avatar}|{avatar_path}|{stamp_min}|{stamp_day}|{cfg_mtime}|{ov_mtime}|{out}".encode()).hexdigest()[:16]
pl_path = f"{pl_cache_dir}/pl-{pl_key}.txt"

def pl_cache_valid(txt):
    lines = [l for l in txt.splitlines() if l.strip()]
    if not lines:
        return False
    for l in lines:
        f = l.split("\t")
        if len(f) < 7:
            return False
        if f[5] != "none" and not (os.path.isfile(f[5]) and os.path.getsize(f[5]) > 0):
            return False
        if f[1] == "gpu" and not (os.path.isfile(f[6]) and os.path.getsize(f[6]) > 1024):
            return False
    return True

def write_current_ptr(content_txt):
    # 1) 只有属于当前真实分钟的清单才更新 current.txt（下一分钟预热绝不提前顶包）
    # 2) 构建期间若 Fresco 配置再次变化（旧任务晚完成），绝不把旧配置清单写回当前指针
    try:
        if int(base_ts) // 60 != int(time.time()) // 60:
            return
        if os.stat(cfg_file).st_mtime_ns != cfg_mtime:
            return
        body = content_txt if content_txt.endswith("\n") else content_txt + "\n"
        ptr = "/tmp/fresco-playlist-current.txt"
        tmp_p = f"{ptr}.tmp.{os.getpid()}"
        with open(tmp_p, "w") as f:
            f.write(f"#min={stamp_min}|{res_tag}|{fps_val}\n" + body)
        os.replace(tmp_p, ptr)
    except Exception:
        pass

if os.path.isfile(pl_path):
    try:
        txt = open(pl_path).read()
        if pl_cache_valid(txt):
            write_current_ptr(txt)
            sys.stdout.write(txt if txt.endswith("\n") else txt + "\n")
            sys.exit(0)
    except Exception:
        pass

# 所有 ffprobe 缓存查询与多块屏浮层/着色器生成并发执行（总耗时取最长单块而非串行累加）
out_lines = []
size_map = {}
ov_map = {}
with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
    fut_size = {}
    for idx, size, kind, path in targets:
        sig = file_sig(path)
        ent = size_cache.get(path)
        if isinstance(ent, list) and len(ent) == 3 and ent[0] == sig and ent[1] and ent[2]:
            size_map[path] = (ent[1], ent[2])
        elif path not in fut_size.values():
            fut = pool.submit(probe_one, path)
            fut_size[fut] = path
    fut_ov = {}
    cache_dir = "/tmp/fresco-shader-cache"
    # 着色器内容只取决于 屏幕尺寸/模糊档位/头像参数/目标分钟与日期
    try:
        os.makedirs(cache_dir, exist_ok=True)
        os.makedirs(pl_cache_dir, exist_ok=True)
        # 保留最近 16 个着色器缓存（覆盖当前/下一分钟多屏预生成）与 6 份播放清单缓存
        olds = sorted((os.path.getmtime(os.path.join(cache_dir, f)), os.path.join(cache_dir, f))
                      for f in os.listdir(cache_dir) if f.endswith(".glsl"))
        for _, fp in olds[:-16]:
            try:
                os.remove(fp)
            except OSError:
                pass
        polds = sorted((os.path.getmtime(os.path.join(pl_cache_dir, f)), os.path.join(pl_cache_dir, f))
                       for f in os.listdir(pl_cache_dir) if f.startswith("pl-") and f.endswith(".txt"))
        for _, fp in polds[:-12]:
            try:
                os.remove(fp)
            except OSError:
                pass
    except OSError:
        pass
    for idx, size, kind, path in targets:
        w, h = map(int, size.split("x"))
        if overlay_py and os.path.isfile(overlay_py) and (show_avatar or blur > 0):
            key = hashlib.md5(f"t8|{w}x{h}|{blur}|{show_avatar}|{avatar_path}|{stamp_min}|{stamp_day}".encode()).hexdigest()[:16]
            shader_path = f"{cache_dir}/ov-{key}-{idx}.glsl"
            if os.path.isfile(shader_path) and os.path.getsize(shader_path) > 0:
                ov_map[idx] = shader_path
                continue
            ov_png = f"/tmp/fresco-screensaver-overlay-{idx}.png"
            cmd = ["/usr/bin/python3", overlay_py, ov_png, str(w), str(h)]
            if avatar_path:
                cmd.append(avatar_path)
            cmd += ["--blur", str(blur), "--shader", shader_path, "--no-png", "1", "--ts", str(int(base_ts))]
            if not show_avatar:
                cmd += ["--no-overlay", "1"]
            fut_ov[idx] = (pool.submit(subprocess.run, cmd, timeout=20,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE), shader_path)
    for fut, path in fut_size.items():
        sz = fut.result()
        size_map[path] = sz
        size_cache[path] = [file_sig(path), sz[0], sz[1]]
        size_cache_dirty = True
    for idx, (fut, shader_path) in fut_ov.items():
        try:
            r = fut.result()
            if r.returncode == 0 and os.path.isfile(shader_path):
                ov_map[idx] = shader_path
        except Exception as e:
            print(f"# shader/overlay gen error on {idx}: {e}", file=sys.stderr)

if size_cache_dirty:
    try:
        os.makedirs(os.path.dirname(size_cache_path), exist_ok=True)
        tmp_c = f"{size_cache_path}.tmp.{os.getpid()}"
        json.dump(size_cache, open(tmp_c, "w"))
        os.replace(tmp_c, size_cache_path)
    except Exception:
        pass

tc_dir = os.path.expanduser("~/.cache/fresco-screensaver/prewarm-videos")

def tc_valid(p):
    try:
        return os.path.isfile(p) and os.path.getsize(p) > 4096
    except OSError:
        return False

def tc_path_for(idx, kind, path, crop_arg, tw, th):
    sig = file_sig(path)
    tkey = hashlib.md5(f"pv3|{kind}|{path}|{sig}|{crop_arg}|{tw}x{th}|fps{fps_val}".encode()).hexdigest()[:20]
    return os.path.join(tc_dir, f"tc-{tkey}.mp4")

def run_tc(idx, kind, path, crop_arg, tc_path, tw, th):
    # 单块屏预转码：视频裁切缩放转缓存；静态图片同样裁切缩放编码成 3 秒轻量静帧循环视频
    try:
        os.makedirs(tc_dir, exist_ok=True)
        cw, ch, cx, cy = re.split(r"[x+]", crop_arg)
        tmp_mp4 = f"{tc_path}.tmp.{os.getpid()}.{idx}.mp4"
        if os.path.exists(tmp_mp4):
            os.remove(tmp_mp4)
        if kind == "image":
            cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", str(fps_val), "-i", path, "-t", "3"]
        else:
            cmd = ["ffmpeg", "-y", "-v", "error", "-i", path]
        cmd += ["-vf", f"crop={cw}:{ch}:{cx}:{cy},scale={tw}:{th}:flags=lanczos,fps={fps_val},setsar=1",
                "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-threads", "2", "-pix_fmt", "yuv420p", "-profile:v", "main", "-level", vlevel,
                "-movflags", "+faststart", tmp_mp4]
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        if r.returncode == 0 and tc_valid(tmp_mp4):
            os.replace(tmp_mp4, tc_path)
            return True
        if os.path.exists(tmp_mp4):
            os.remove(tmp_mp4)
    except Exception as e:
        print(f"# {res_tag}@{fps_val} 预转码失败 idx={idx}: {e}", file=sys.stderr)
    return False

# allow_tc 时先按目标清单并行转码（最多同时 2 路 ffmpeg，每路限 2 线程，互不抢满 CPU），避免串行等待翻倍
pre_specs = {}
jobs = []
for idx, size, kind, path in targets:
    w, h = map(int, size.split("x"))
    vw, vh = size_map.get(path, (0, 0))
    crop_arg = cover_crop(vw, vh, w, h)
    tw, th = (short_side * 16 // 9, short_side) if w >= h else (short_side, short_side * 16 // 9)
    if kind in ("video", "image") and crop_arg != "none" and path:
        tcp = tc_path_for(idx, kind, path, crop_arg, tw, th)
        pre_specs[idx] = (tcp, crop_arg)
        if not tc_valid(tcp) and allow_tc:
            jobs.append((idx, kind, path, crop_arg, tcp, tw, th))
if jobs:
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as tpool:
        list(tpool.map(lambda a: run_tc(*a), jobs))
# 清理超出 24 份的旧缓存（保留足够档位切换，仅删最久未更新的）
try:
    all_tc = sorted((os.path.getmtime(os.path.join(tc_dir, f)), os.path.join(tc_dir, f))
                    for f in os.listdir(tc_dir) if f.startswith("tc-") and f.endswith(".mp4"))
    for _, old_p in all_tc[:-24]:
        try: os.remove(old_p)
        except OSError: pass
except OSError:
    pass

for idx, size, kind, path in targets:
    w, h = map(int, size.split("x"))
    shader_field = ov_map.get(idx, "none")
    if fit_mode == "tile" and kind == "video":
        vw, vh = size_map.get(path, (0, 0))
        if vw and vh:
            block_h = w * vh / vw
            n = max(1, math.ceil(h / block_h))
            if 1 < n <= 8:
                labels = "".join(f"[t{i}]" for i in range(n))
                vf = f"scale={w}:-2,split={n}{labels};{labels}vstack=inputs={n},crop={w}:{h}"
            else:
                vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
        else:
            vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
        out_lines.append(f"{idx}\tcpu\t{vf}\t{bright}\t{contrast}\t{shader_field}\t{path}")
    else:
        vw, vh = size_map.get(path, (0, 0))
        crop_arg = cover_crop(vw, vh, w, h)
        use_path, use_crop = path, crop_arg
        if idx in pre_specs:
            tcp, _ = pre_specs[idx]
            if tc_valid(tcp):
                use_path, use_crop = tcp, "none"
        out_lines.append(f"{idx}\tgpu\t{use_crop}\t{bright}\t{contrast}\t{shader_field}\t{use_path}")

out_txt = "\n".join(out_lines) + "\n"
try:
    os.makedirs(pl_cache_dir, exist_ok=True)
    tmp_pl = f"{pl_path}.tmp.{os.getpid()}"
    with open(tmp_pl, "w") as f:
        f.write(out_txt)
    os.replace(tmp_pl, pl_path)
except Exception:
    pass
write_current_ptr(out_txt)
sys.stdout.write(out_txt)
PY
}

# 后台预生成「当前分钟」和「下一分钟」的完整播放清单与着色器缓存
# 做缓存时顺带同步当前桌面的系统壁纸与锁屏壁纸：
# - Treeland Wayland：直接写用户 DConfig wallpaperConfig（按 EDID outputName 区分屏幕，读现有 numWorkspace 填满各工作区 + 锁屏，不增删、不切换工作区）；
# - 旧 DDE/X11：通过 org.deepin.dde.Appearance1 写各虚拟工作区。
# 生成的首帧 PNG 放在公共可读的 /var/cache/wallpapers/custom-wallpapers/<用户>/fresco-screensaver，
# 确保以 dde 用户运行的 Treeland 壁纸进程也能读取；视频取第一帧、图片直接裁切，裁切/缩放模式与屏保一致（cover_crop）。
# 输出到显示器原生分辨率，不加模糊/变暗。
sync_system_wallpapers() {
    local treeland_flag=0
    is_treeland_session && treeland_flag=1
    (
        flock -n 9 || exit 0
        FRESCO_TREELAND="$treeland_flag" SYNC_SW_FORCE="${1:-0}" /usr/bin/python3 - "$CFG_FILE" "$FIT_MODE" <<'PY'
import glob, hashlib, json, os, pwd, re, shutil, subprocess, sys, time, tomllib

cfg_file, fit_mode = sys.argv[1], sys.argv[2]
force = os.environ.get("SYNC_SW_FORCE", "0") == "1"
cfg = tomllib.load(open(cfg_file, "rb"))
fb = cfg.get("wallpaper", {})
uid = os.getuid()

out = subprocess.check_output(["xrandr", "--listmonitors"], text=True, timeout=5)
mons = []
for line in out.splitlines()[1:]:
    p = line.strip().split()
    if len(p) < 4:
        continue
    size = re.sub(r"/\d+", "", p[-2]).split("+")[0]
    try:
        w, h = map(int, size.split("x"))
    except ValueError:
        continue
    mons.append((p[-1], w, h))

# 读取虚拟桌面数量（X11 Deepin 27/KWin 在 [VirtualDesktops]，旧版 DDE 在 [Desktops]）
num_ws = 2
try:
    txt = open(os.path.expanduser("~/.config/kwinrc")).read()
    for sec in ("VirtualDesktops", "Desktops"):
        m = re.search(rf"\[{sec}\][^\[]*?Number=(\d+)", txt, re.S)
        if m:
            num_ws = max(1, min(20, int(m.group(1))))
            break
except OSError:
    pass

sw_dir = os.path.expanduser("~/.cache/fresco-screensaver/system-wallpapers")
try:
    uname = pwd.getpwuid(uid).pw_name
    pub_base = f"/var/cache/wallpapers/custom-wallpapers/{uname}"
    pub_dir = os.path.join(pub_base, "fresco-screensaver")
    if os.path.isdir(pub_base) and os.access(pub_base, os.W_OK):
        os.makedirs(pub_dir, exist_ok=True)
        os.chmod(pub_dir, 0o755)
        sw_dir = pub_dir
except Exception:
    pass
os.makedirs(sw_dir, exist_ok=True)
state_path = os.path.expanduser("~/.cache/fresco-screensaver/system-wallpapers.json")
try:
    state = json.load(open(state_path))
except Exception:
    state = {}

def qdbus(*args):
    try:
        r = subprocess.run(["qdbus", "org.deepin.dde.Appearance1",
                            "/org/deepin/dde/Appearance1"] + list(args),
                           capture_output=True, text=True, timeout=8)
        return r.returncode == 0, r.stdout.strip()
    except Exception:
        return False, ""

def file_sig(p):
    try:
        st = os.stat(p)
        return f"{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return ""

def cover_crop(vw, vh, w, h):
    if not vw or not vh:
        return None
    if fit_mode == "contain":
        # 完整显示（留黑边），与对应屏保适配模式保持一致
        return None
    if vw / vh > w / h:
        cw, ch = vh * (w / h), vh
    else:
        cw, ch = vw, vw * (h / w)
    cx, cy = max(0, round((vw - cw) / 2.0)), max(0, round((vh - ch) / 2.0))
    return (max(2, int(round(cw))), max(2, int(round(ch))), cx, cy)

# ---- Treeland Wayland 桌面壁纸（DConfig org.deepin.dde.treeland.user.wallpaperConfig）----
try:
    import gi
    gi.require_version("Gio", "2.0")
    gi.require_version("GLib", "2.0")
    from gi.repository import Gio, GLib
    GI_OK = True
except Exception:
    Gio = GLib = None
    GI_OK = False

DCFG_BUS = "org.desktopspec.ConfigManager"
DCFG_PATH = f"/org_deepin_dde_treeland/org_deepin_dde_treeland_user/{uid}"

def _treeland_running():
    try:
        for pid in os.listdir('/proc'):
            if pid.isdigit():
                try:
                    if open(f'/proc/{pid}/comm').read().strip() == 'treeland':
                        return True
                except OSError:
                    pass
    except OSError:
        pass
    return False

_tl_flag = os.environ.get("FRESCO_TREELAND")
if _tl_flag in ("0", "1"):
    session_is_treeland = (_tl_flag == "1")
else:
    session_is_treeland = os.environ.get("XDG_SESSION_TYPE", "") != "x11" and _treeland_running()
treeland_detected = (
    GI_OK
    and session_is_treeland
    and os.path.isfile("/usr/share/dsg/configs/org.deepin.dde.treeland/org.deepin.dde.treeland.user.json")
)

def td_bus():
    return Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

def td_get(key):
    if not GI_OK:
        return None
    try:
        res = td_bus().call_sync(
            DCFG_BUS, DCFG_PATH, "org.desktopspec.ConfigManager.Manager", "value",
            GLib.Variant("(s)", (key,)), GLib.VariantType.new("(v)"),
            Gio.DBusCallFlags.NONE, 8000, None)
        return res.unpack()[0]
    except Exception:
        return None

def td_set(key, val):
    if not GI_OK:
        return False, "PyGObject/Gio 不可用"
    try:
        td_bus().call_sync(
            DCFG_BUS, DCFG_PATH, "org.desktopspec.ConfigManager.Manager", "setValue",
            GLib.Variant("(sv)", (key, GLib.Variant("s", str(val)))),
            GLib.VariantType.new("()"), Gio.DBusCallFlags.NONE, 8000, None)
        return True, ""
    except Exception as e:
        return False, str(e)

# X11 下 dde-shell 桌面背景插件（BackgroundDDE）只监听 DConfig org.deepin.dde.appearance
# 的 Wallpaper_Uris 值变化；外观服务在多屏/失效输出映射下生成的 Wallpaper_Uris 只跟随最后
# 一块屏，主屏换壁纸时不会变化，导致桌面不重绘。这里保持内容不变、只切换尾部换行，
# 强制 DConfig 发出 valueChanged 让桌面刷新。
DCFG_APP_PATH = f"/org_deepin_dde_appearance/org_deepin_dde_appearance/{uid}"

def app_cfg_get(key):
    if not GI_OK:
        return None
    try:
        res = td_bus().call_sync(
            DCFG_BUS, DCFG_APP_PATH, "org.desktopspec.ConfigManager.Manager", "value",
            GLib.Variant("(s)", (key,)), GLib.VariantType.new("(v)"),
            Gio.DBusCallFlags.NONE, 8000, None)
        return res.unpack()[0]
    except Exception:
        return None

def app_cfg_set(key, val):
    if not GI_OK:
        return False
    try:
        td_bus().call_sync(
            DCFG_BUS, DCFG_APP_PATH, "org.desktopspec.ConfigManager.Manager", "setValue",
            GLib.Variant("(sv)", (key, GLib.Variant("s", str(val)))),
            GLib.VariantType.new("()"), Gio.DBusCallFlags.NONE, 8000, None)
        return True
    except Exception:
        return False

def x11_refresh_desktop_background():
    if not GI_OK:
        return False
    cur = app_cfg_get("Wallpaper_Uris")
    if cur is None:
        return False
    if not cur.strip():
        target = "{}"
    elif cur.endswith("\n"):
        target = cur[:-1]
    else:
        target = cur + "\n"
    return app_cfg_set("Wallpaper_Uris", target)

def edid_output_name(conn):
    for fp in glob.glob(f"/sys/class/drm/card*-{conn}/edid"):
        try:
            b = open(fp, "rb").read()
        except OSError:
            continue
        if len(b) < 128:
            continue
        name = serial = ""
        for i in range(4):
            d = b[54 + 18 * i:54 + 18 * (i + 1)]
            if len(d) < 18 or d[:2] != b"\0\0":
                continue
            if d[3] == 0xfc:
                name = d[5:18].decode("ascii", "ignore").strip()
            elif d[3] == 0xff:
                serial = d[5:18].decode("ascii", "ignore").strip()
        if name:
            return name + serial
    return ""

def tw_entry_needs_update(entry, png_path, ws_count):
    if not isinstance(entry, dict):
        return True
    if entry.get("lockScreenWallpaper") != png_path or entry.get("lockScreenWallpaperType") != 0:
        return True
    ws = entry.get("workspaces")
    if not isinstance(ws, list) or len(ws) != ws_count:
        return True
    seen = set()
    for item in ws:
        if not isinstance(item, dict):
            return True
        idx = item.get("workspaceIndex")
        if not isinstance(idx, int) or idx < 0 or idx >= ws_count or idx in seen:
            return True
        seen.add(idx)
        if item.get("desktopWallpaper") != png_path or item.get("desktopWallpaperType") != 0:
            return True
    return len(seen) != ws_count

def tw_update_entry(cfg_list, out_name, png_path, ws_count):
    entry = None
    for e in cfg_list:
        if isinstance(e, dict) and e.get("outputName") == out_name:
            entry = e
            break
    if entry is None:
        entry = {"outputName": out_name, "workspaces": []}
        cfg_list.append(entry)
    entry["lockScreenWallpaper"] = png_path
    entry["lockScreenWallpaperType"] = 0
    old_ws = {}
    for item in entry.get("workspaces", []) or []:
        if isinstance(item, dict) and isinstance(item.get("workspaceIndex"), int):
            old_ws[item["workspaceIndex"]] = item
    new_ws = []
    for i in range(ws_count):
        item = dict(old_ws.get(i, {}))
        item["desktopWallpaper"] = png_path
        item["desktopWallpaperType"] = 0
        item["workspaceIndex"] = i
        new_ws.append(item)
    entry["workspaces"] = new_ws

treeland_mode = False
tw_cfg = []
tw_num_ws = 2
if treeland_detected:
    raw = td_get("wallpaperConfig")
    if raw is not None:
        try:
            tw_cfg = json.loads(raw) if raw.strip() else []
            if not isinstance(tw_cfg, list):
                tw_cfg = []
            nw_raw = td_get("numWorkspace")
            try:
                tw_num_ws = max(1, min(20, int(str(nw_raw).strip().strip('"'))))
            except Exception:
                tw_num_ws = 2
            treeland_mode = True
        except Exception as e:
            print(f"Wayland 壁纸配置解析失败，跳过系统壁纸同步：{e}", file=sys.stderr)
            treeland_mode = False

def ensure_png(kind, src, w, h, png_path):
    if os.path.isfile(png_path) and os.path.getsize(png_path) > 4096:
        try:
            if os.stat(png_path).st_mode & 0o777 != 0o644:
                os.chmod(png_path, 0o644)
        except OSError:
            pass
        return True
    try:
        vw, vh = map(int, subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", src],
            text=True, timeout=10).strip().split("x"))
    except Exception:
        vw, vh = 0, 0
    tmp_png = f"{png_path}.tmp.{os.getpid()}.png"
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", src]
    if kind == "video":
        cmd += ["-frames:v", "1"]
    cr = cover_crop(vw, vh, w, h)
    vf = (f"crop={cr[0]}:{cr[1]}:{cr[2]}:{cr[3]}," if cr else "") + f"scale={w}:{h}:flags=lanczos,setsar=1"
    cmd += ["-vf", vf, "-update", "1", tmp_png]
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=30)
    except Exception as e:
        print(f"系统壁纸生成异常：{e}", file=sys.stderr)
        return False
    if r.returncode == 0 and os.path.isfile(tmp_png) and os.path.getsize(tmp_png) > 4096:
        os.replace(tmp_png, png_path)
        try:
            os.chmod(png_path, 0o644)
        except OSError:
            pass
        return True
    try:
        if os.path.exists(tmp_png):
            os.remove(tmp_png)
    except OSError:
        pass
    print(f"系统壁纸生成失败：{r.stderr.strip()[:160]}", file=sys.stderr)
    return False

def cleanup_old_png(safe, png_path):
    prefix = f"sw-{safe}-"
    now = time.time()
    try:
        for fn in os.listdir(sw_dir):
            if fn.startswith(prefix) and fn.endswith(".png") and os.path.join(sw_dir, fn) != png_path:
                fp = os.path.join(sw_dir, fn)
                if now - os.path.getmtime(fp) > 3600:
                    os.remove(fp)
    except OSError:
        pass

new_state = dict(state)
dirty_state = False
tw_updates = []
tw_all = []
tw_by_out = {}
x11_changed = False
if treeland_mode:
    for e in tw_cfg:
        if isinstance(e, dict) and isinstance(e.get("outputName"), str):
            tw_by_out.setdefault(e["outputName"], e)

for name, w, h in mons:
    m = cfg.get("monitors", {}).get(name, {})
    kind, src = m.get("kind"), m.get("path")
    if kind not in ("video", "image") or not (src and os.path.isfile(src)):
        kind, src = fb.get("kind"), fb.get("path")
        if kind not in ("video", "image") or not (src and os.path.isfile(src)):
            continue

    sig = f"{kind}|{src}|{file_sig(src)}|{fit_mode}|{w}x{h}"
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", name)
    tkey = hashlib.md5(f"sw1|{sig}".encode()).hexdigest()[:16]
    png_path = os.path.join(sw_dir, f"sw-{safe}-{tkey}.png")
    prev_sig = (state.get(name) or {}).get("sig")

    if treeland_mode:
        out_name = edid_output_name(name)
        if not out_name:
            print(f"Wayland 系统壁纸：无法识别屏幕 {name} 的 EDID 输出 ID，跳过", file=sys.stderr)
            continue
        need_update = tw_entry_needs_update(tw_by_out.get(out_name), png_path, tw_num_ws)
        png_ok = os.path.isfile(png_path) and os.path.getsize(png_path) > 4096
        if png_ok:
            tw_all.append((name, out_name, png_path))
        if not force and prev_sig == sig and not need_update and png_ok:
            continue
        if not ensure_png(kind, src, w, h, png_path):
            continue
        if not png_ok:
            tw_all.append((name, out_name, png_path))
        tw_updates.append((name, out_name, png_path, kind, src, w, h))
        new_state[name] = {"sig": sig, "uri": png_path}
        dirty_state = True
        mode_cn = "首帧" if kind == "video" else "静态图片"
        print(f"Wayland 系统壁纸：屏幕 {name}（{out_name}）← {os.path.basename(src)}（{mode_cn}，{w}×{h} {fit_mode}，{tw_num_ws} 个工作区 + 锁屏）")
        cleanup_old_png(safe, png_path)
        continue

    uri = "file://" + png_path
    # 先查各工作区现状：只有记录变化或存在不一致工作区时才需要动作
    cur = {}
    for ws in range(1, num_ws + 1):
        ok, val = qdbus("org.deepin.dde.Appearance1.GetWorkspaceBackgroundForMonitor", str(ws), name)
        if ok:
            cur[ws] = val
    mismatched = [ws for ws in range(1, num_ws + 1) if cur.get(ws, "") != uri]
    if not force and prev_sig == sig and not mismatched:
        continue
    if not ensure_png(kind, src, w, h, png_path):
        continue

    # 只写 D-Bus 当前值不同的工作区，避免无意义闪烁
    need_list = mismatched
    wrote = False
    for ws in need_list:
        ok2, _ = qdbus("org.deepin.dde.Appearance1.SetWorkspaceBackgroundForMonitor", str(ws), name, uri)
        if ok2:
            wrote = True
    if need_list and not wrote:
        print(f"系统壁纸写入失败：屏幕 {name}（{os.path.basename(src)}，{len(need_list)} 个工作区）", file=sys.stderr)
        continue
    if wrote:
        x11_changed = True
    new_state[name] = {"sig": sig, "uri": uri}
    dirty_state = True
    mode_cn = "首帧" if kind == "video" else "静态图片"
    print(f"系统壁纸同步：屏幕 {name} ← {os.path.basename(src)}（{mode_cn}，{w}×{h} {fit_mode} 裁切，{len(need_list) if need_list else 0} 处更新/共 {num_ws} 个工作区已就位）")
    cleanup_old_png(safe, png_path)

if not treeland_mode and x11_changed:
    if x11_refresh_desktop_background():
        print("已通知 X11 桌面背景刷新")
    else:
        print("X11 桌面背景刷新通知失败（DConfig Wallpaper_Uris 不可写）", file=sys.stderr)

if treeland_mode and tw_all:
    # 同步更新旧 Appearance1 的内存值与配置，避免控制中心打开时拿旧路径把 Wayland 配置改回去；
    # 只按 Treeland 当前工作区数量写 1..N（旧接口 1 起始），不触碰工作区数量与当前工作区。
    leg_changed = False
    for name, out_name, png_path in tw_all:
        uri = "file://" + png_path
        for ws in range(1, tw_num_ws + 1):
            ok, curval = qdbus("org.deepin.dde.Appearance1.GetWorkspaceBackgroundForMonitor", str(ws), name)
            if ok and curval == uri:
                continue
            ok2, _ = qdbus("org.deepin.dde.Appearance1.SetWorkspaceBackgroundForMonitor", str(ws), name, uri)
            if ok2:
                leg_changed = True
    if leg_changed:
        print("兼容外观服务壁纸已对齐（供控制中心读取，使用公共缓存路径）")

if treeland_mode and tw_updates:
    before_json = json.dumps(tw_cfg, ensure_ascii=False)
    for name, out_name, png_path, kind, src, w, h in tw_updates:
        tw_update_entry(tw_cfg, out_name, png_path, tw_num_ws)
    after_json = json.dumps(tw_cfg, ensure_ascii=False)
    if after_json != before_json:
        ok, msg = td_set("wallpaperConfig", after_json)
        if not ok:
            print(f"Wayland 系统壁纸写入失败：{msg}", file=sys.stderr)
            dirty_state = False
        else:
            print(f"Wayland 桌面与锁屏壁纸已同步（{len(tw_updates)} 块屏，{tw_num_ws} 个工作区，保持当前工作区不变）")

if dirty_state:
    tmp_state = f"{state_path}.tmp.{os.getpid()}"
    with open(tmp_state, "w") as f:
        json.dump(new_state, f, ensure_ascii=False, indent=2)
    os.replace(tmp_state, state_path)
PY
    ) 9>/tmp/fresco-syssw.lock
}

# 后台预生成缓存（flock 互斥防止每分钟/连续换壁纸时预热任务无限叠加抢 CPU）：
# 先生成当前分钟（含播放清单指针），系统壁纸同步已在守护监听里单独立即触发，这里只做兜底补充。
prewarm_playlist() {
    (
        flock -n 9 || exit 0
        local now_s next_s
        now_s="$(date +%s)"
        next_s=$(( (now_s / 60 + 1) * 60 + 2 ))
        build_playlist "$now_s" "1" >/dev/null 2>&1 || true
        # 当前分钟清单就绪后再补系统壁纸与下一分钟预生成，不拖慢首次可用时间
        if [ "$SYNC_SYSTEM_WALLPAPER" = "true" ]; then
            sync_system_wallpapers >/dev/null 2>&1 || true
        fi
        # 若因换壁纸触发且屏保正在播放，通知主循环热切换到新壁纸
        if [ "${1:-}" = "switch" ] && [ -s "$PID_FILE" ] && [ -s /tmp/fresco-playlist-current.txt ] && [ ! "$CFG_FILE" -nt /tmp/fresco-playlist-current.txt ]; then
            touch "$WP_SWITCH_FILE"
        fi
        build_playlist "$next_s" "1" >/dev/null 2>&1 || true
    ) 9>/tmp/fresco-prewarm.lock
}

# 立即同步 Fresco 当前壁纸：按当前清晰度/帧率生成缓存视频与播放清单，正在播放则立即切到新壁纸
sync_wallpaper() {
    rm -f /tmp/fresco-playlist-current.txt
    local now_s next_s pl_out
    now_s="$(date +%s)"
    next_s=$(( (now_s / 60 + 1) * 60 + 2 ))
    pl_out="$(build_playlist "$now_s" "1")" || { echo "同步失败：无法读取 Fresco 壁纸配置"; return 1; }
    # 若转码跨了分钟导致 current.txt 未自动更新，这里按当前最新分钟再生成一次确保指针就位
    build_playlist "$(date +%s)" "1" >/dev/null 2>&1 &
    local pl_pid=$!
    PL_OUT="$pl_out" /usr/bin/python3 - "$CFG_FILE" <<'PY'
import os, subprocess, sys, tomllib
cfg = tomllib.load(open(sys.argv[1], "rb"))
mons = cfg.get("monitors", {})
names = {}
try:
    out = subprocess.check_output(["xrandr", "--listmonitors"], text=True, timeout=5)
    for line in out.splitlines()[1:]:
        p = line.strip().split()
        if len(p) >= 4:
            names[p[0].rstrip(":")] = p[-1]
except Exception:
    pass
lines = [l.split("\t") for l in os.environ.get("PL_OUT", "").splitlines() if l.strip()]
for f in lines:
    if len(f) >= 7:
        idx, path = f[0], f[6]
        name = names.get(idx, idx)
        m = mons.get(name, {})
        src = m.get("path") or cfg.get("wallpaper", {}).get("path", "?")
        kind = m.get("kind") or cfg.get("wallpaper", {}).get("kind", "")
        tag = "静态图片→轻量循环缓存" if kind == "image" else ("视频→预转码缓存" if "/tc-" in path else "原视频直读")
        print(f"屏幕 {name} [{kind}]：{os.path.basename(src)}\n    → {tag}（{os.path.basename(path)}）")
PY
    if [ "$SYNC_SYSTEM_WALLPAPER" = "true" ]; then
        sync_system_wallpapers 1 || true
    else
        echo "「同步系统壁纸」开关已关闭，仅更新了屏保缓存。"
    fi
    # 若屏保正在播放则立即热切换到新同步的壁纸
    if [ -s "$PID_FILE" ] && pgrep -x mpv >/dev/null 2>&1; then
        start_saver && echo "屏保正在播放，已立即切换到最新壁纸。"
    else
        echo "壁纸缓存与播放清单已同步完成（下次触发屏保即生效）。"
    fi
    wait "$pl_pid" 2>/dev/null || true
    return 0
}

# ---------- 启动 / 停止屏保（仅由守护进程调用） ----------
restore_cursor_now() {
    # XUndefineCursor 为幂等绝对恢复，不会与 lock_dialog 冲突
    /usr/bin/python3 - <<'PY' 2>/dev/null || true
import ctypes
x = ctypes.cdll.LoadLibrary("libX11.so.6")
x.XOpenDisplay.restype = ctypes.c_void_p
x.XDefaultRootWindow.restype = ctypes.c_ulong
x.XUndefineCursor.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
x.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
d = x.XOpenDisplay(None)
if d:
    x.XUndefineCursor(d, x.XDefaultRootWindow(d))
    x.XSync(d, 0)
PY
}
stop_saver() {
    restore_cursor_now
    if [ -f "$PID_FILE" ]; then
        while read -r pid; do
            [ -n "$pid" ] && kill "$pid" 2>/dev/null || true
        done < "$PID_FILE"
        : > "$PID_FILE"
    fi
    rm -f "$EXPECTED_FILE"
    log "屏保结束，回到桌面"
}

start_saver() {
    # 桌面首次启动且没有遗留 mpv 时无需 stop_saver（省去恢复光标 Python 进程与杀进程开销）
    if [ -s "$PID_FILE" ]; then
        stop_saver
    else
        rm -f "$EXPECTED_FILE"
    fi
    rm -f /tmp/fresco-screensaver-shader-*.glsl
    # 优先用守护进程预生成的当前分钟播放清单（纯 bash 内建 mapfile，省掉 ~80ms Python 子进程开销）
    lines=""
    if [ -s /tmp/fresco-playlist-current.txt ]; then
        local pl_arr=() first_l=""
        mapfile -t pl_arr < /tmp/fresco-playlist-current.txt
        first_l="${pl_arr[0]:-}"
        if [ "$first_l" = "#min=$(printf '%(%H:%M)T' -1)|$VIDEO_RES|$VIDEO_FPS" ] && [ "${#pl_arr[@]}" -ge 3 ] && [ ! "$CFG_FILE" -nt /tmp/fresco-playlist-current.txt ]; then
            unset 'pl_arr[0]'
            printf -v lines '%s\n' "${pl_arr[@]}"
        fi
    fi
    if [ -z "$lines" ]; then
        lines="$(build_playlist)" || { log "读取 Fresco 配置失败"; return 1; }
    fi
    [ -n "$lines" ] || { log "没有找到可用的视频壁纸，跳过"; return 1; }
    mute_opt="--no-audio"; [ "$MUTE" = "no" ] && mute_opt=""
    local idx mode crop bright contrast shader path
    printf '%s\n' "$lines" | while IFS="$(printf '\t')" read -r idx mode crop bright contrast shader path; do
        [ -n "${path:-}" ] || continue
        ipc="/tmp/fresco-screensaver-ipc-$idx.sock"
        rm -f "$ipc"
        shader_args=()
        [ "$shader" != "none" ] && [ -s "$shader" ] && shader_args=(--glsl-shader="$shader")
        if [ "$mode" = "cpu" ]; then
            # tile 兼容回退：保留轻量 lavfi 平铺滤镜
            crop_args=(--vf="lavfi=[$crop]")
            hwdec="vaapi-copy"; gpu_api="opengl"
        else
            crop_args=(); [ "$crop" != "none" ] && crop_args=(--video-crop="$crop")
            hwdec="vaapi"; gpu_api="opengl"
        fi
        # --x11-bypass-compositor=no：mpv 默认 fs-only 会请求绕过合成器，导致 KWin 挂起合成
        # （全屏播放中途 Compositing.active 掉为 false），密码框透明失效出现黑底。
        # 30fps 限帧 + 便宜的双线性缩放（替代默认 36 次采样的 spline36），显著减轻着色器采样压力
        env -u WAYLAND_DISPLAY mpv --no-config --loop-file=inf --gpu-api="$gpu_api" --hwdec="$hwdec" --vo=gpu \
            --x11-bypass-compositor=no --scale=bilinear --dscale=bilinear \
            $mute_opt --fullscreen --screen="$idx" --ontop "${crop_args[@]}" --vf-append="fps=$VIDEO_FPS" \
            --brightness="$bright" --contrast="$contrast" "${shader_args[@]}" \
            --no-osc --no-osd-bar --osd-level=0 \
            --input-default-bindings=no --input-cursor=no --cursor-autohide=always \
            --input-ipc-server="$ipc" --really-quiet \
            --title="Fresco 动态屏保 ($idx)" -- "$path" \
            >>"$LOG_FILE" 2>&1 &
        echo "$!" >> "$PID_FILE"
        log "启动屏幕 $idx [$mode crop=$crop b=$bright c=$contrast blur=$BLUR] -> $path (pid=$!)"
    done
    # 记录期望的 mpv 个数，供单屏 mpv 异常退出时自愈检测
    expected="$(printf '%s\n' "$lines" | grep -c .)"
    printf '%s\n' "$expected" > "$EXPECTED_FILE"
    # 通知待命密码框驱动双屏画面整体淡入
    send_lock_cmd saver_in
}

# ---------- 刷新登录页浮层（更新时钟） ----------
# 重新生成浮层与着色器文件，通过 mpv IPC 热切换 glsl-shaders（不中断播放、不闪黑帧）
refresh_overlay() {
    if [ "$SHOW_AVATAR" != "true" ] && [ "$BLUR" = "0" ]; then
        return 0
    fi
    lines="$(build_playlist 2>/dev/null)" || return 0
    local idx mode crop bright contrast shader path
    printf '%s\n' "$lines" | while IFS="$(printf '\t')" read -r idx mode crop bright contrast shader path; do
        [ -n "${idx:-}" ] || continue
        sock="/tmp/fresco-screensaver-ipc-$idx.sock"
        [ -S "$sock" ] || continue
        IDX="$idx" SHADER="$shader" /usr/bin/python3 - <<'PY'
import json, os, socket
sock = f"/tmp/fresco-screensaver-ipc-{os.environ['IDX']}.sock"
shader = os.environ["SHADER"]
try:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2); s.connect(sock)
    if shader != "none" and os.path.isfile(shader):
        s.sendall((json.dumps({"command": ["set_property", "glsl-shaders", [shader]]}) + "\n").encode())
    else:
        s.sendall((json.dumps({"command": ["set_property", "glsl-shaders", []]}) + "\n").encode())
    s.close()
except Exception:
    pass
PY
    done
    # 清理旧的着色器临时文件（只保留最近生成的，避免残留堆积）
    ls -1t /tmp/fresco-screensaver-shader-*.glsl 2>/dev/null | tail -n +3 | while read -r old; do
        rm -f "$old"
    done
}

# ---------- 解析当前用户头像路径 ----------
find_avatar() {
    if [ -n "$AVATAR_PATH" ] && [ -f "$AVATAR_PATH" ]; then
        echo "$AVATAR_PATH"; return 0
    fi
    /usr/bin/python3 - <<'PY'
import getpass, os
u = getpass.getuser()
cands = [f"/var/lib/AccountsService/icons/local/{u}", "/var/lib/AccountsService/icons/default"]
d = "/var/lib/AccountsService/icons/local"
if os.path.isdir(d):
    for f in sorted(os.listdir(d)):
        if f.startswith(u) and f.lower().endswith((".png", ".jpg", ".jpeg")):
            cands.insert(0, os.path.join(d, f))
for c in cands:
    if os.path.isfile(c):
        print(c); break
PY
}

# ---------- 常驻密码框管理（预先在后台待命，收到指令毫秒级弹出，取消/超时只隐藏不退出） ----------
DLG_PID=""
DLG_SEQ=0
DLG_SHOWN=0

kill_lock_dialog() {
    if [ -n "$DLG_PID" ] && kill -0 "$DLG_PID" 2>/dev/null; then
        kill "$DLG_PID" 2>/dev/null || true
        wait "$DLG_PID" 2>/dev/null || true
    fi
    DLG_PID=""
    DLG_SHOWN=0
}

start_lock_dialog() {
    kill_lock_dialog
    [ "$REQUIRE_PASSWORD" = "true" ] || return 0
    [ -f "$DLG_FILE" ] || return 1
    rm -f "$DLG_RC_FILE"
    printf '%s init\n' "$DLG_SEQ" > "$DLG_CMD_FILE"
    # Treeland/Wayland 会话使用原生层壳窗口（盖在屏保视频之上 + 抑制合成器快捷键）；X11 会话沿用旧版。
    # 按会话实际类型选择，且不把 WAYLAND_DISPLAY 污染到守护进程全局环境（X11 子进程显式清除）
    local use_wl=0 wl_sock=""
    if is_treeland_session && [ -f "$DLG_WL_FILE" ]; then
        wl_sock="${WAYLAND_DISPLAY:-}"
        if [ -z "$wl_sock" ] || [ ! -S "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/$wl_sock" ]; then
            wl_sock="treeland.socket"
        fi
        use_wl=1
    fi
    if [ "$use_wl" = "1" ]; then
        WAYLAND_DISPLAY="$wl_sock" GDK_BACKEND=wayland GTK_IM_MODULE=gtk-im-context-simple FRESCO_LOCK_PASSWORD="$LOCK_PASSWORD" FRESCO_LOCK_CMD="$DLG_CMD_FILE" FRESCO_LOCK_RC="$DLG_RC_FILE" FRESCO_PID_FILE="$PID_FILE" FRESCO_REQUIRE_PASSWORD="$REQUIRE_PASSWORD" \
            /usr/bin/python3 "$DLG_WL_FILE" "" "$PROMPT_TIMEOUT" >>"$LOG_FILE" 2>&1 &
    else
        env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GDK_SCALE=1 GDK_DPI_SCALE=1 FRESCO_LOCK_PASSWORD="$LOCK_PASSWORD" FRESCO_LOCK_CMD="$DLG_CMD_FILE" FRESCO_LOCK_RC="$DLG_RC_FILE" FRESCO_PID_FILE="$PID_FILE" FRESCO_REQUIRE_PASSWORD="$REQUIRE_PASSWORD" \
            /usr/bin/python3 "$DLG_FILE" "" "$PROMPT_TIMEOUT" >>"$LOG_FILE" 2>&1 &
    fi
    DLG_PID=$!
    DLG_SHOWN=0
}

send_lock_cmd() {
    DLG_SEQ=$(( DLG_SEQ + 1 ))
    printf '%s %s %s\n' "$DLG_SEQ" "$1" "${2:-$PROMPT_TIMEOUT}" > "$DLG_CMD_FILE.tmp"
    mv -f "$DLG_CMD_FILE.tmp" "$DLG_CMD_FILE"
}

# 清理上次守护异常退出遗留的旧密码框进程（用 /proc 精确匹配，绝不误杀当前 shell）
clean_stray_dialogs() {
    /usr/bin/python3 - <<'PY'
import os, signal
me = os.getpid()
for name in os.listdir('/proc'):
    if not name.isdigit() or int(name) == me:
        continue
    try:
        args = open(f'/proc/{name}/cmdline', 'rb').read().split(b'\0')
        a1 = args[1].decode(errors='ignore') if len(args) >= 2 else ''
        if len(args) >= 2 and b'python' in os.path.basename(args[0].decode(errors='ignore')) \
                and (a1.endswith('lock_dialog.py') or a1.endswith('lock_dialog_wayland.py')):
            os.kill(int(name), signal.SIGKILL)
    except Exception:
        pass
PY
}

# ---------- 是否已有全屏应用 ----------
has_fullscreen_window() {
    [ "$SKIP_FULLSCREEN" = "true" ] || return 1
    active state
    active="$(xprop -root _NET_ACTIVE_WINDOW 2>/dev/null | awk '{print $NF}')"
    [ -n "$active" ] && [ "$active" != "0x0" ] || return 1
    state="$(xprop -id "$active" _NET_WM_STATE 2>/dev/null)"
    case "$state" in
        *_NET_WM_STATE_FULLSCREEN*) return 0 ;;
    esac
    return 1
}

# ---------- 服务是否在跑 ----------
service_running() {
    systemctl --user is-active --quiet "$SERVICE" 2>/dev/null
}

# ---------- 真实输入监听（后台子进程） ----------
# 只把「按键/点击」或「鼠标在 0.4 秒内实际位移超过 MOVE_PX」记为真实活动，
# 写时间戳到 ACT_FILE；无线鼠标的原地抖动不会计入。
start_watcher() {
    printf '%s\n' "$MOVE_PX" > "$MOVEPX_FILE"
    python3 -u - "$ACT_FILE" "$MOVEPX_FILE" >>"$LOG_FILE" 2>&1 <<'PY' &
import collections, ctypes, subprocess, sys, threading, time
act_file, movepx_file = sys.argv[1], sys.argv[2]
lock = threading.Lock()
last_bump = [0.0]

def bump():
    now = time.time()
    with lock:
        if now - last_bump[0] < 0.05:
            return
        last_bump[0] = now
    with open(act_file, "w") as f:
        f.write(str(int(now * 1000)))

def get_move_px():
    try:
        return float(open(movepx_file).read().strip())
    except Exception:
        return 60.0

bump()

# 主线程先初始化 X11（XInitThreads 必须在任何 XOpenDisplay 之前）；
# 显示未就绪时原地等待，不退出进程，避免守护每 0.5s 重启一次并产生段错误。
x11 = ctypes.CDLL("libX11.so.6")
try:
    x11.XInitThreads()
except Exception:
    pass
x11.XOpenDisplay.restype = ctypes.c_void_p
x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
x11.XDefaultRootWindow.restype = ctypes.c_ulong
x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
x11.XQueryPointer.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                              ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                              ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                              ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                              ctypes.POINTER(ctypes.c_uint)]
d = None
while not d:
    d = x11.XOpenDisplay(None)
    if not d:
        time.sleep(0.5)
root = x11.XDefaultRootWindow(d)

def mouse_loop():
    pts = collections.deque()
    rr = ctypes.c_ulong(); cr = ctypes.c_ulong()
    rx = ctypes.c_int(); ry = ctypes.c_int()
    wx = ctypes.c_int(); wy = ctypes.c_int(); m = ctypes.c_uint()
    while True:
        now = time.time()
        x11.XQueryPointer(d, root, ctypes.byref(rr), ctypes.byref(cr),
                          ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(wx), ctypes.byref(wy), ctypes.byref(m))
        pts.append((now, rx.value, ry.value))
        while pts and now - pts[0][0] > 0.3:
            pts.popleft()
        # 统计最近 0.3 秒内的累计移动路程（来回甩鼠标也能立刻识别）
        path = 0.0
        for i in range(1, len(pts)):
            path += ((pts[i][1] - pts[i-1][1]) ** 2 + (pts[i][2] - pts[i-1][2]) ** 2) ** 0.5
        if path >= get_move_px():
            bump()
            pts.clear()
            pts.append((now, rx.value, ry.value))
        time.sleep(0.025)

threading.Thread(target=mouse_loop, daemon=True).start()

# 主线程常驻重试 xinput：即使 X 暂时不可用或子进程退出也不结束进程，
# 防止解释器退出阶段后台线程仍在调用 Xlib 导致段错误。
while True:
    try:
        p = subprocess.Popen(["stdbuf", "-oL", "xinput", "test-xi2", "--root"],
                             stdout=subprocess.PIPE, text=True, bufsize=1)
        for line in p.stdout:
            # 只认 XI2 原始事件（RawKeyPress/RawButtonPress）：无论焦点在哪个应用、键盘是否被独占，都会送达 root；
            # 原来的 "(KeyPress)" 匹配不到 "(RawKeyPress)"，且普通 KeyPress 只发向焦点子窗口导致监听失效。
            if line.startswith("EVENT type ") and ("(RawKeyPress)" in line or "(RawButtonPress)" in line):
                bump()
        p.wait()
    except Exception as e:
        print("watcher error:", e, flush=True)
    time.sleep(1.0)
PY
    WATCHER_PID=$!
}

# 读最后真实活动时间戳（毫秒）；文件缺失时用 xprintidle 兜底
last_activity_ms() {
    local v=""
    if [ -s "$ACT_FILE" ]; then
        read -r v < "$ACT_FILE" 2>/dev/null || true
        [ -n "$v" ] && { printf '%s' "$v"; return; }
    fi
    echo $(( $(date +%s%3N) - $(xprintidle 2>/dev/null || echo 0) ))
}

# ---------- 帮助手册 ----------
show_help() {
cat <<EOF
=====================================================================
 Fresco 动态屏保   ~/fresco-screensaver.sh
---------------------------------------------------------------------
 作用：空闲后全屏播放 Fresco 当前正在用的动态视频壁纸 + 登录页式头像
      浮层（圆形头像+用户名+时间+日期）。动一下鼠标/按键后弹出可爱密码框：
      输入系统用户密码正确即解锁回桌面；错误会提示；按 Esc 或发呆
      PROMPT_TIMEOUT 秒无输入则退回屏保画面。默认用系统密码（PAM 验证），
      也可在配置区设 LOCK_PASSWORD 明文后备密码。换壁纸后屏保自动跟着换。

 用法： ~/fresco-screensaver.sh [命令]      （命令前的 "--" 可省略）

 命令：
   test        立即触发一次屏保，动鼠标输密码解锁（命令瞬间返回）
   lock        立即锁屏：播放 Fresco 屏保并要求输密码解锁（Super+L 调用的就是它）
   stop        立刻结束正在播放的屏保
   status      查看当前配置、服务状态、空闲时间与屏保进程数
   sync-wallpaper  立即按 Fresco 最新壁纸生成缓存并同步各工作区系统壁纸
   set 键 值   改参数并立即生效（可一次设多个，无需重启服务）
   on          启用并启动开机自启服务
   off         禁用并停止开机自启服务
   install-power   单独应用电源策略（关系统屏保/锁屏/关屏/唤醒密码）
   restore-power   恢复部分电源策略（唤醒密码）
   help        显示本帮助（不带任何参数时同样显示本帮助）
   daemon      前台运行守护进程（由 systemd 服务自动调用，一般不用手动跑）

 常用示例：
   ~/fresco-screensaver.sh test        # 马上看效果，动鼠标退出
   ~/fresco-screensaver.sh lock        # 立即锁屏（Fresco 屏保 + 密码）
   ~/fresco-screensaver.sh status      # 看配置与运行状态
   ~/fresco-screensaver.sh set BLUR 1 DIM 0.12   # 改虚化/变暗，立即生效
   ~/fresco-screensaver.sh set IDLE_MINUTES 3    # 改为空闲 3 分钟触发
   ~/fresco-screensaver.sh off         # 临时关闭（不再自动触发）
   ~/fresco-screensaver.sh on          # 重新开启

 修改配置（唯一来源是脚本顶部的「配置区」，两种方式任选，改完自动生效）：
   方式一：直接编辑脚本顶部配置区并保存（守护进程检测到变化会自动重载）
     nano ~/fresco-screensaver.sh
   方式二：用 set 命令（也支持 键=值 写法，改完立即生效、无需重启服务）
     ~/fresco-screensaver.sh set BLUR 0 DIM 0
     ~/fresco-screensaver.sh set BLUR=0 DIM=0
     ~/fresco-screensaver.sh set ENABLE=false

 可设置的参数（键名）：
   ENABLE          总开关 true / false
   IDLE_MINUTES    空闲等待分钟数（默认 5）
   FIT_MODE        cover=高度自适应铺满裁切 | tile=同画面平铺
   MUTE            yes / no 是否静音
   SKIP_FULLSCREEN 全屏游戏/视频时不触发 true / false
   APPLY_POWER_POLICY  自动关闭系统锁屏/关屏 true / false
   POLL_SEC        空闲检测间隔（秒，默认 0.5）
   MOVE_PX         鼠标唤醒阈值：0.4 秒内实际位移超该像素才算动鼠标（默认 60，过滤无线鼠标抖动）
   GRACE_SEC       屏保启动后的宽限秒数（默认 1，避免刚触发时误弹密码框）
   BLUR            轻微虚化：0=关闭，1=轻微，2=稍强
   DIM             变暗强度：0=不变暗，0.1~0.3 由轻到明显
   SHOW_AVATAR     登录页式浮层（圆形头像+用户名+时间+日期）：true / false
   AVATAR_PATH     自定义头像图片路径；留空自动用当前系统用户头像
   REQUIRE_PASSWORD  动鼠标后要输密码解锁：true / false（false=直接回桌面）
   PROMPT_TIMEOUT  密码框无输入多少秒后退回屏保（默认 20）
   LOCK_PASSWORD   明文后备密码；留空则用系统用户密码（PAM 验证）

 日志文件： $LOG_FILE
 自启服务： $SERVICE（enabled + active，登录即可用）
=====================================================================
EOF
}

# ---------- 修改脚本配置区的一个键（保留行内注释） ----------
write_conf_key() {
    /usr/bin/python3 - "$SCRIPT_PATH" "$1" "$2" <<'PY'
import sys
path, k, v = sys.argv[1], sys.argv[2], sys.argv[3]
lines = open(path).read().splitlines(keepends=True)
in_block = False
done = False
out = []
for line in lines:
    if "配置区开始" in line:
        in_block = True
    elif "配置区结束" in line:
        in_block = False
    elif in_block and not done and line.startswith(k + "="):
        comment = ""
        if "#" in line:
            comment = "  #" + line.split("#", 1)[1]
        nl = "\n" if line.endswith("\n") else ""
        out.append(f"{k}={v}{comment}{nl}")
        done = True
        continue
    out.append(line)
open(path, "w").writelines(out)
PY
}

# ---------- 修改配置（直接改脚本顶部配置区 + 通知守护重载） ----------
set_config() {
    # 支持 `set K V [K V ...]` 和 `set K=V [K=V ...]`
    shift   # 去掉 "set"
    [ $# -gt 0 ] || { echo "用法：$0 set 键 值 [键 值 ...]"; echo "可用键：$CONFIG_KEYS"; return 1; }
    /usr/bin/python3 - "$SCRIPT_PATH" "$CONFIG_KEYS" "$@" <<'PY'
import sys, re
path, keys = sys.argv[1], set(sys.argv[2].split())
args = sys.argv[3:]
pairs = []
i = 0
while i < len(args):
    a = args[i]
    if "=" in a:
        k, v = a.split("=", 1)
        pairs.append((k, v)); i += 1
    elif i + 1 < len(args):
        pairs.append((a, args[i+1])); i += 2
    else:
        print("缺少值：", a, file=sys.stderr); sys.exit(1)
for k, v in pairs:
    if k not in keys:
        print(f"未知配置项：{k}（可用：{' '.join(sorted(keys))}）", file=sys.stderr)
        sys.exit(1)
lines = open(path).read().splitlines(keepends=True)
in_block = False
updates = dict(pairs)
for idx, line in enumerate(lines):
    if "配置区开始" in line:
        in_block = True
    elif "配置区结束" in line:
        in_block = False
    elif in_block:
        m = re.match(r'^([A-Z_]+)=', line)
        if m and m.group(1) in updates:
            k = m.group(1)
            comment = ""
            if "#" in line:
                comment = "  #" + line.split("#", 1)[1]
            nl = "\n" if line.endswith("\n") else ""
            lines[idx] = f"{k}={updates[k]}{comment}{nl}"
open(path, "w").writelines(lines)
print("已保存：" + "  ".join(f"{k}={v}" for k, v in pairs))
PY
    [ $? -eq 0 ] || return 1
    if service_running; then
        : > "$RELOAD_FILE"
        echo "已生效（守护服务已热重载，无需重启）。"
    else
        echo "已保存（服务未运行，下次启动时生效）。"
    fi
}

# ---------- 命令行参数 ----------
# 统一去掉可选的前导横线，--test / test、-t 都能识别
arg="${1:-}"; arg="${arg#--}"; arg="${arg#-}"
case "$arg" in
    set|config)
        set_config "$@"; exit $? ;;
    stop)
        if service_running; then
            : > "$STOP_FILE"
            echo "已通知屏保服务结束屏保。"
        else
            stop_saver
            echo "屏保已结束。"
        fi
        exit 0 ;;
    sync-wallpaper|syncwallpaper|sync)
        sync_wallpaper; exit $? ;;
    status)
        echo "ENABLE=$ENABLE  IDLE_MINUTES=$IDLE_MINUTES (${IDLE_MS}ms)  FIT_MODE=$FIT_MODE  MUTE=$MUTE"
        echo "BLUR=$BLUR  DIM=$DIM  MOVE_PX=$MOVE_PX  GRACE_SEC=$GRACE_SEC  POLL_SEC=$POLL_SEC  VIDEO_RES=$VIDEO_RES  VIDEO_FPS=$VIDEO_FPS"
        echo "服务状态: $(systemctl --user is-active "$SERVICE" 2>/dev/null) / 自启: $(systemctl --user is-enabled "$SERVICE" 2>/dev/null)"
        _act="$(last_activity_ms 2>/dev/null || echo 0)"
        _idle=$(( $(date +%s%3N) - _act ))
        [ "$_idle" -lt 0 ] && _idle=0
        echo "当前空闲: ${_idle}ms   屏保 mpv 进程数: $(pgrep -cx mpv 2>/dev/null || true)"
        exit 0 ;;
    install-power)
        apply_power_policy; exit 0 ;;
    restore-power)
        restore_power_policy; exit 0 ;;
    on)
        write_conf_key ENABLE true
        systemctl --user enable --now "$SERVICE"
        echo "已启用并启动：$SERVICE"; exit 0 ;;
    off)
        if service_running; then : > "$STOP_FILE"; else stop_saver; fi
        systemctl --user disable --now "$SERVICE"
        write_conf_key ENABLE false
        echo "已禁用并停止：$SERVICE"; exit 0 ;;
    test|t|lock)
        if service_running; then
            : > "$TRIGGER_FILE"
            # 立即用 SIGUSR1 唤醒守护进程，打断它的 POLL_SEC sleep（避免最多等 0.5s 轮询间隔）
            dp=""
            [ -s "$DAEMON_PID_FILE" ] && read -r dp < "$DAEMON_PID_FILE" 2>/dev/null || true
            if [ -n "$dp" ] && [ -r "/proc/$dp/cmdline" ] && tr '\0' ' ' < "/proc/$dp/cmdline" 2>/dev/null | grep -q "fresco-screensaver.sh"; then
                kill -USR1 "$dp" 2>/dev/null || true
            fi
            if [ "$arg" = "lock" ]; then
                if [ "$REQUIRE_PASSWORD" != "true" ]; then
                    echo "提示：当前 REQUIRE_PASSWORD=false，锁屏后动鼠标会直接回桌面；需要密码保护请设 REQUIRE_PASSWORD=true。"
                fi
                echo "已锁定屏幕（Fresco 动态屏保，各显示器播放各自壁纸），动一下鼠标或按任意键输入密码解锁。"
            else
                echo "已触发动态屏保（双屏全屏播放 Fresco 当前视频），动一下鼠标或按任意键即可解锁退出。"
            fi
        else
            echo "屏保服务未运行，无法锁屏/触发屏保；请先执行：~/fresco-screensaver.sh on"
            echo "（或直接前台运行：bash ~/fresco-screensaver.sh）"
            exit 1
        fi
        exit 0 ;;
    daemon|run)
        if [ "$ENABLE" != "true" ]; then
            echo "ENABLE=false，动态屏保未启用（把脚本里 ENABLE 改成 true，或运行 on）"
            exit 0
        fi
        : > "$PID_FILE"; rm -f "$TRIGGER_FILE" "$STOP_FILE" "$DLG_RC_FILE" "$DLG_CMD_FILE"
        printf '%s\n' "$$" > "$DAEMON_PID_FILE"
        # 空 trap：收到 USR1 时 bash 立即从 sleep 返回并进入下一轮循环（及时响应 test 触发）
        trap ':' USR1
        clean_stray_dialogs
        start_watcher
        start_lock_dialog
        trap 'rm -f "$DAEMON_PID_FILE"; if [ "$DLG_SHOWN" = "1" ]; then send_lock_cmd hide; fi; kill_lock_dialog; stop_saver; kill "$WATCHER_PID" 2>/dev/null; exit 0' INT TERM
        [ "$APPLY_POWER_POLICY" = "true" ] && apply_power_policy
        log "守护启动 enable=$ENABLE idle=${IDLE_MS}ms fit=$FIT_MODE blur=$BLUR dim=$DIM move_px=${MOVE_PX}"
        ;;
    ""|help|-h|h)
        show_help; exit 0 ;;
    *)
        echo "未知参数：$1"; echo "输入 $0 查看帮助手册"; exit 1 ;;
esac

# ---------- 守护循环（仅由后台服务运行） ----------
# 空闲/唤醒都依据「真实输入监听」写出的最后活动时间，
# 不再用 xprintidle（本机无线鼠标原地抖动会不断把它归零导致误退）。
# 屏保播放期间每 50ms 轮询一次，且时间/读文件/分钟全部用 bash 内建完成，不再反复 fork 外部命令。
start_ts=0
wake_base=0
er=$EPOCHREALTIME
now_ms=$(( ${er%.*} * 1000 + 10#${er#*.} / 1000 ))
printf -v last_minute '%(%M)T' -1
script_mtime="$(stat -c %Y "$SCRIPT_PATH" 2>/dev/null || echo 0)"
printf '%s\n' "$script_mtime" > "$SCRIPT_MTIME_FILE"
last_mtime_check=$now_ms
last_dlg_restart=0
mpv_restart_win_start=0
mpv_restart_count=0
last_preheat_min=""
last_cfg_mtime="$(stat -c '%y:%s' "$CFG_FILE" 2>/dev/null || echo 0)"
while true; do
    er=$EPOCHREALTIME
    now_ms=$(( ${er%.*} * 1000 + 10#${er#*.} / 1000 ))
    act_ms=""
    if [ -s "$ACT_FILE" ]; then
        read -r act_ms < "$ACT_FILE" 2>/dev/null || true
    fi
    if [ -z "$act_ms" ]; then act_ms="$(last_activity_ms)"; fi
    idle=$(( now_ms - act_ms ))
    [ "$idle" -lt 0 ] && idle=0

    # 配置热重载（set 命令立即触发，或每秒检查一次手动编辑 mtime）
    do_reload=0
    if [ -f "$RELOAD_FILE" ]; then
        do_reload=1
    elif [ $(( now_ms - last_mtime_check )) -ge 1000 ]; then
        last_mtime_check=$now_ms
        cur_mtime="$(stat -c %Y "$SCRIPT_PATH" 2>/dev/null || echo 0)"
        [ "$cur_mtime" != "$script_mtime" ] && do_reload=1
    fi
    if [ "$do_reload" -eq 1 ]; then
        rm -f "$RELOAD_FILE"
        script_mtime="$(stat -c %Y "$SCRIPT_PATH" 2>/dev/null || echo 0)"
        printf '%s\n' "$script_mtime" > "$SCRIPT_MTIME_FILE"
        load_config
        printf '%s\n' "$MOVE_PX" > "$MOVEPX_FILE"
        [ "$APPLY_POWER_POLICY" = "true" ] && apply_power_policy
        DLG_SHOWN=0
        rm -f "$DLG_RC_FILE"
        start_lock_dialog
        if [ "$ENABLE" != "true" ]; then
            stop_saver
        elif [ -s "$PID_FILE" ]; then
            start_saver
            start_ts=$now_ms
            wake_base=$act_ms
            printf -v last_minute '%(%M)T' -1
        fi
        log "配置已热重载 enable=$ENABLE idle=${IDLE_MS}ms fit=$FIT_MODE blur=$BLUR dim=$DIM move_px=${MOVE_PX}"
        last_preheat_min=""   # 配置变化后立即重新后台预生成缓存
        continue
    fi

    # watcher 存活自愈
    if ! kill -0 "$WATCHER_PID" 2>/dev/null; then
        log "输入监听异常退出，重启 watcher"
        start_watcher
    fi
    # 手动停止
    if [ -f "$STOP_FILE" ]; then
        rm -f "$STOP_FILE"
        if [ "$DLG_SHOWN" = "1" ]; then
            send_lock_cmd hide
            DLG_SHOWN=0
        fi
        rm -f "$DLG_RC_FILE"
        stop_saver
        # 手动停止视作一次明确活动：重置空闲计时基准，避免旧空闲时间戳导致下一轮立刻重新拉起屏保
        printf '%s\n' "$now_ms" > "$ACT_FILE"
        act_ms=$now_ms
        wake_base=$now_ms
        sleep "$POLL_SEC" & wait $! 2>/dev/null || true
        continue
    fi
    # 手动触发
    if [ -f "$TRIGGER_FILE" ]; then
        rm -f "$TRIGGER_FILE"
        log "收到手动触发，启动动态屏保"
        if [ "$DLG_SHOWN" = "1" ]; then
            send_lock_cmd hide
            DLG_SHOWN=0
        fi
        rm -f "$DLG_RC_FILE"
        start_saver
        start_ts=$now_ms
        wake_base=$act_ms
        printf -v last_minute '%(%M)T' -1
        sleep 0.1
        continue
    fi

    # 换壁纸自动预热完成后的热切换（仅屏保正在播放时执行，在主守护进程上下文里安全调用 start_saver）
    if [ -f "$WP_SWITCH_FILE" ]; then
        rm -f "$WP_SWITCH_FILE"
        if [ -s "$PID_FILE" ]; then
            log "Fresco 壁纸变化自动同步完成，热更新正在播放的屏保画面"
            if [ "$DLG_SHOWN" = "1" ]; then
                send_lock_cmd hide
                DLG_SHOWN=0
            fi
            rm -f "$DLG_RC_FILE"
            start_saver
            start_ts=$now_ms
            wake_base=$act_ms
            printf -v last_minute '%(%M)T' -1
        fi
    fi

    if [ -s "$PID_FILE" ]; then
        # 每分钟刷新一次登录页浮层时钟（不中断播放）
        printf -v cur_minute '%(%M)T' -1
        if [ "$cur_minute" != "$last_minute" ]; then
            last_minute="$cur_minute"
            refresh_overlay
        fi

        # 处理密码框结果（常驻进程通过 RC 文件异步回报）
        if [ -s "$DLG_RC_FILE" ]; then
            rc_val=""
            read -r rc_val < "$DLG_RC_FILE" 2>/dev/null || true
            rm -f "$DLG_RC_FILE"
            if [ "$rc_val" = "ok" ]; then
                log "密码正确，解锁回桌面(t=${now_ms}ms)"
                DLG_SHOWN=0
                stop_saver
                start_lock_dialog   # 后台重新拉起待命密码框，供下次屏保零延迟使用
                wake_base=$act_ms
                continue
            elif [ "$rc_val" = "cancel" ]; then
                # 无论之前 DLG_SHOWN 是什么（对话框可能自行打断了淡出），统一对齐为隐藏
                [ "$DLG_SHOWN" = "1" ] && log "密码框取消/超时，淡出退回屏保画面(t=${now_ms}ms)"
                DLG_SHOWN=0
                wake_base=$(( now_ms + 120 ))
                start_ts=0
                continue
            elif [ "$rc_val" = "shown" ]; then
                # 对话框自行反向淡入时同步为显示状态（覆盖 RC 文件里最新的 shown/cancel）
                DLG_SHOWN=1
            elif [ "$rc_val" = "unlocking" ]; then
                # 密码已通过，正在整体淡出画面中；保持 DLG_SHOWN=1 防止淡出期间重复弹框
                DLG_SHOWN=1
            fi
        fi

        # 密码框进程存活自愈（若异常退出，2 秒内最多重启一次，避免刷进程）
        if [ "$REQUIRE_PASSWORD" = "true" ] && { [ -z "$DLG_PID" ] || ! kill -0 "$DLG_PID" 2>/dev/null; }; then
            if [ $(( now_ms - last_dlg_restart )) -ge 2000 ]; then
                last_dlg_restart=$now_ms
                log "密码框待命进程退出，重新拉起"
                start_lock_dialog
            fi
        fi

        # mpv 存活检测：任何一块屏的 mpv 掉线都不能让桌面裸露
        alive=0
        while read -r pid; do
            [ -n "$pid" ] || continue
            kill -0 "$pid" 2>/dev/null && alive=$((alive + 1))
        done < "$PID_FILE"
        expected=0
        [ -s "$EXPECTED_FILE" ] && read -r expected < "$EXPECTED_FILE"
        [ "$expected" -gt 0 ] || expected=1

        if [ "$alive" -eq 0 ]; then
            # 全部退出：直接清场（密码框进程会因 _saver_alive 为假自动释放键盘与光标）
            if [ "$DLG_SHOWN" = "1" ]; then
                send_lock_cmd hide
                DLG_SHOWN=0
            fi
            rm -f "$EXPECTED_FILE"
            : > "$PID_FILE"
            log "屏保 mpv 全部退出，已清理屏保状态"
        elif [ "$alive" -lt "$expected" ]; then
            # 部分屏幕 mpv 掉线：优先整体重拉双屏屏保；1 分钟内超过 3 次则安全退回桌面，避免裸露或死循环
            if [ $(( now_ms - mpv_restart_win_start )) -ge 60000 ]; then
                mpv_restart_win_start=$now_ms
                mpv_restart_count=0
            fi
            mpv_restart_count=$((mpv_restart_count + 1))
            if [ "$DLG_SHOWN" = "1" ]; then
                send_lock_cmd hide
                DLG_SHOWN=0
            fi
            rm -f "$DLG_RC_FILE"
            if [ "$mpv_restart_count" -le 3 ]; then
                log "检测到屏幕 mpv 掉线（存活 $alive/$expected），整体重启屏保（第 $mpv_restart_count 次）"
                start_saver
                start_ts=$now_ms
                wake_base=$act_ms
            else
                log "mpv 1 分钟内多次掉线（存活 $alive/$expected），安全结束屏保退回桌面"
                stop_saver
                wake_base=$act_ms
            fi
        fi

        cur_act=$act_ms
        if [ "$DLG_SHOWN" = "0" ] && [ $(( now_ms - start_ts )) -ge $(( GRACE_SEC * 1000 )) ] && [ "$cur_act" -gt "$wake_base" ]; then
            if [ "$REQUIRE_PASSWORD" = "true" ]; then
                rm -f "$DLG_RC_FILE"
                send_lock_cmd show "$PROMPT_TIMEOUT"
                DLG_SHOWN=1
                log "检测到真实输入(act=${cur_act} base=${wake_base})，下发弹出指令(t=${now_ms}ms)"
            else
                log "检测到真实输入(act=${cur_act} base=${wake_base})，退出屏保"
                stop_saver
                wake_base=$cur_act
            fi
        fi
    else
        if [ "$idle" -ge "$IDLE_MS" ] && ! has_fullscreen_window; then
            log "空闲 ${idle}ms 达阈值，触发动态屏保"
            start_saver
            start_ts=$now_ms
            wake_base=$act_ms
            printf -v last_minute '%(%M)T' -1
        fi
    fi
    # Fresco 壁纸配置一变化（换壁纸/切换静态图或视频，纳秒级 mtime 检测不漏秒）立即：
    # 1) 单独立即同步系统壁纸（不等慢速视频转码）  2) 后台立即预生成新壁纸缓存与当前分钟指针
    #    若屏保正在播放则预热完成后自动热切换（WP_SWITCH_FILE），无需手动点「同步壁纸」。
    cur_cfg_mtime="$(stat -c '%y:%s' "$CFG_FILE" 2>/dev/null || echo 0)"
    if [ "$cur_cfg_mtime" != "$last_cfg_mtime" ]; then
        last_cfg_mtime="$cur_cfg_mtime"
        rm -f /tmp/fresco-playlist-current.txt "$WP_SWITCH_FILE"
        last_preheat_min="$(printf '%(%H:%M)T' -1)"
        log "检测到 Fresco 壁纸配置变化，立即同步系统壁纸并后台预生成最新壁纸缓存"
        if [ "$SYNC_SYSTEM_WALLPAPER" = "true" ]; then
            sync_system_wallpapers >/dev/null 2>&1 &
        fi
        prewarm_playlist switch >/dev/null 2>&1 &
    fi
    # 桌面空闲且未播放屏保时，每分钟在后台静默预生成当前/下一分钟缓存（不抢触发时的 CPU）
    if [ ! -s "$PID_FILE" ]; then
        printf -v cur_hm '%(%H:%M)T' -1
        if [ "$cur_hm" != "$last_preheat_min" ]; then
            last_preheat_min="$cur_hm"
            prewarm_playlist >/dev/null 2>&1 &
        fi
    fi
    if [ -s "$PID_FILE" ]; then sleep 0.05; else sleep "$POLL_SEC" & wait $! 2>/dev/null || true; fi
done
