# Fresco 动态屏保（Deepin 25 / DDE 25）

把 [Fresco](https://github.com) 当前的动态视频壁纸变成一套**空闲后自动全屏播放的动态屏保**：登录页式的圆形头像 + 用户名 + 时间日期浮层，动一下鼠标/按键弹出密码框，输入系统用户密码（PAM）即可解锁回桌面。Fresco 换壁纸时，屏保和系统壁纸都会自动跟着换，不用手动干预。

> 适用环境：Deepin 25（DDE 25 / X11 + `kwin_x11`）以及 Deepin 27（DDE 的 X11 / LightDM 与 Treeland Wayland 两种会话，通过 X11 / XWayland 运行屏保窗口）、Fresco 动态壁纸（`fresco-bin` + `frescod`）、`dde-shell` 系统桌面。脚本内含大量针对该环境的硬编码路径（默认用户 `chenchao`），换机器/用户时需相应调整。
>
> X11 / Treeland 双会话自动适配：启动时自动探测 X 显示（X11 为 `:0` + `~/.Xauthority`，Treeland 为 XWayland `:1` + `treeland-xauthority`）；按实际会话选择密码框——X11 用 `lock_dialog.py`（`GDK_BACKEND=x11`），Treeland 用原生 Wayland 层壳 `lock_dialog_wayland.py`（GTK4 + `gtk4-layer-shell`，透明盖在屏保视频之上并抑制 Super / Alt+Tab 等合成器全局快捷键，需 `libgtk4-layer-shell0` + `gir1.2-gtk4layershell-1.0`）。Treeland 仅以合成器进程 `treeland` 为准，X11 下残留的 `treeland-sd.socket`/`treeland.socket` 不会再误判；屏保 mpv 始终走 X11/XWayland（`env -u WAYLAND_DISPLAY`）。

## 核心特性

- **系统壁纸自动联动**：Fresco 换壁纸时，自动把**当前桌面各工作区与锁屏壁纸**一起替换；视频取第一帧、图片用原图，裁切模式与屏保一致，缩放到显示器原生分辨率，不加模糊/变暗。Deepin 27 Treeland 下直接写 Wayland 用户 DConfig（按 EDID 输出 ID 对应两块屏，只按现有工作区数量填充、不改工作区数量也不切换当前工作区），同时对齐旧外观服务的兼容壁纸值（供控制中心读取，避免其用旧路径覆盖回去），壁纸缓存放到公共可读的 `/var/cache/wallpapers/custom-wallpapers/<用户>/fresco-screensaver`，避免以 `dde` 用户运行的壁纸进程读不到 `/home` 而黑屏；X11（Deepin 25 / Deepin 27 KWin，工作区数读取 kwinrc `[VirtualDesktops]` 或旧版 `[Desktops]`）仍走 `Appearance1` 兼容接口，并在写入后切换 DConfig `org.deepin.dde.appearance` 的 `Wallpaper_Uris` 尾部换行以触发 `valueChanged`，确保 `dde-shell` 桌面背景插件立即重绘（多屏下该键可能只跟随最后一块屏变化）。
- **自动同步、无需手点**：守护进程以纳秒级精度监听 `~/.config/fresco/config.toml`；检测到变化立即单独设置系统壁纸（约 2 秒）并后台刷新屏保缓存（约 6 秒），屏保播放中也支持热切换；`mtime_ns` 一致性守卫与 `flock` 互斥防止旧预热任务晚完成顶包。
- **低显卡占用**：预转码 720p/30fps 缓存视频（VAAPI 硬解）+ 8 taps GLSL 模糊 + 30fps 限帧，配合双线性放大，屏保自身 GPU 引擎占用约 5~6%、UVD 约 9%、显存约 290MB。
- **清晰度与帧率可选**：`VIDEO_RES` 支持 `720`（默认，最省显卡）/ `1080` / `2k`；`VIDEO_FPS` 支持 `30`（默认）/ `60`。默认 720p/30。
- **静态图片壁纸支持**：`kind=image` 时生成 3 秒轻量静帧循环缓存，不会错误回退到全局旧视频。
- **图形设置界面**（GTK3）：固定窗口尺寸、不可最大化/调整大小，保存后自动热重载并在后台预转码缓存。
- **开机自启与稳定性**：systemd 用户服务自启；守护循环等待 `DISPLAY`/`XAUTHORITY` 就绪再启动播放器，避免开机早于桌面时的崩溃；保持 KWin 合成器 active，密码框无黑底、0.4s 淡入。
- **防误触与电源策略**：鼠标位移阈值（默认 60px/0.4s）过滤无线鼠标抖动；启动宽限、全屏程序时不触发、自动接管系统锁屏/关屏策略。

## 文件清单

| 文件 | 原始路径 | 说明 |
|---|---|---|
| `fresco-screensaver.sh` | `~/fresco-screensaver.sh` | 主控脚本（配置区、守护进程、清单/转码缓存、系统壁纸同步、命令入口） |
| `settings_app.py` | `~/.local/share/fresco-screensaver/settings_app.py` | GTK3 图形设置界面 |
| `lock_dialog.py` | `~/.local/share/fresco-screensaver/lock_dialog.py` | X11 会话解锁密码框（PAM 验证、0.4s 淡入） |
| `lock_dialog_wayland.py` | `~/.local/share/fresco-screensaver/lock_dialog_wayland.py` | Treeland/Wayland 原生层壳密码框（盖在屏保之上 + 抑制全局快捷键） |
| `overlay.py` | `~/.local/share/fresco-screensaver/overlay.py` | 头像/用户名/时间日期浮层与光晕 |
| `fresco-video-screensaver.service` | `~/.config/systemd/user/fresco-video-screensaver.service` | systemd 用户自启服务 |
| `fresco-screensaver-settings.desktop` | `~/.local/share/applications/fresco-screensaver-settings.desktop` | 设置界面桌面入口 |
| `fresco-screensaver-settings.svg` | `~/.local/share/icons/hicolor/scalable/apps/fresco-screensaver-settings.svg` | 设置界面图标 |
| `fresco-screensaver-lock.desktop` | `~/.local/share/applications/fresco-screensaver-lock.desktop` | 锁屏桌面入口（启动器中搜索「锁屏」） |
| `fresco-screensaver-lock.svg` | `~/.local/share/icons/hicolor/scalable/apps/fresco-screensaver-lock.svg` | 锁屏入口图标 |
| `config.toml` | `~/.config/fresco/config.toml` | Fresco 壁纸配置快照（含各显示器壁纸路径，还原时按需选择） |
| `原始路径对照.txt` | — | 各文件原始路径、还原命令与历次更新记录 |
| `SHA256SUMS` | — | 上述核心文件的 SHA-256 校验和 |

## 安装 / 还原

在本仓库目录执行：

```bash
cp -p fresco-screensaver.sh ~/fresco-screensaver.sh
cp -p fresco-video-screensaver.service ~/.config/systemd/user/
mkdir -p ~/.local/share/fresco-screensaver
cp -p settings_app.py lock_dialog.py lock_dialog_wayland.py overlay.py ~/.local/share/fresco-screensaver/
cp -p fresco-screensaver-settings.desktop fresco-screensaver-lock.desktop ~/.local/share/applications/
cp -p fresco-screensaver-settings.svg fresco-screensaver-lock.svg ~/.local/share/icons/hicolor/scalable/apps/

# 如需连 Fresco 壁纸配置一起还原（会覆盖当前壁纸选择），取消下一行注释：
# cp -p config.toml ~/.config/fresco/config.toml

chmod +x ~/fresco-screensaver.sh ~/.local/share/fresco-screensaver/*.py
systemctl --user daemon-reload
systemctl --user enable --now fresco-video-screensaver.service
sha256sum -c SHA256SUMS   # 校验下载/复制是否完整
```

> 若不是 `chenchao` 用户，需同步修改 `fresco-screensaver.sh` 里的 `LOG_FILE` 以及 `settings_app.py` 中对应的路径常量。

## 常用命令

```bash
~/fresco-screensaver.sh test                     # 立即触发一次屏保（秒响应，动鼠标输密码解锁）
~/fresco-screensaver.sh lock                     # 立即锁屏（Fresco 屏保 + 密码，各显示器播放各自壁纸）
~/fresco-screensaver.sh status                   # 查看当前配置、服务状态、空闲时间与屏保进程数
~/fresco-screensaver.sh stop                     # 立刻结束正在播放的屏保
~/fresco-screensaver.sh sync-wallpaper           # 按 Fresco 最新壁纸立即生成缓存并同步当前工作区桌面与锁屏壁纸
~/fresco-screensaver.sh set BLUR 1 DIM 0.12      # 改参数并立即生效（无需重启服务）
~/fresco-screensaver.sh set IDLE_MINUTES 3       # 改为空闲 3 分钟触发
~/fresco-screensaver.sh on / off                 # 启用并自启 / 停用并关闭自启服务
~/fresco-screensaver.sh help                     # 显示完整帮助
```

## 锁屏入口（X11 下用 Fresco 屏保当锁屏）

Deepin 自带锁屏 `dde-lock` 在 X11 下只取单张用户 `GreeterBackground` 并用 `ImageEffect` 模糊后铺到所有显示器（每个屏显示同一张图，竖屏会被裁切），做不到每块屏用自己的桌面壁纸；而 Fresco 屏保的播放清单本来就是按屏独立播放各自桌面的壁纸，并且自带 PAM 密码框，所以把锁屏入口切到它：

1. **`Super+L`**：快捷键设置里有一条自定义快捷键「屏幕保护锁屏」，绑定 `Meta+L`，执行 `bash /home/chenchao/fresco-screensaver.sh lock`（系统自带的「锁屏界面」快捷键已解绑，避免冲突）。
2. **电源菜单**：系统关机界面里的「锁屏」按钮走的是 dde-lock 自己的单图锁屏，无法外部重定向，因此将其隐藏：
   ```bash
   dde-dconfig set -a org.deepin.dde.session-shell -r org.deepin.dde.session-shell -k systemLock -v 2
   ```
   （`0` 恢复显示，`1` 禁用但仍显示，`2` 隐藏）。
3. **启动器入口**：`fresco-screensaver-lock.desktop` 在启动器里提供「Fresco 锁屏」，点击即执行 `fresco-screensaver.sh lock`。
4. **空闲自动锁屏**：守护进程空闲 `IDLE_MINUTES` 分钟后自动进入同一个屏保，动鼠标/按键弹出密码框；`APPLY_POWER_POLICY=true` 时会关闭系统自动锁屏/关屏/休眠策略，避免系统自带的单图锁屏抢先出现。

锁屏后各显示器分别全屏播放各自桌面壁纸的缓存视频 + 虚化/暗化 + 头像时钟浮层，输系统密码（或 `LOCK_PASSWORD`）解锁；`REQUIRE_PASSWORD=false` 时动鼠标直接回桌面。

## 配置说明

唯一配置来源是 `fresco-screensaver.sh` 顶部「配置区」；可直接编辑保存（守护进程自动重载），也可用 `set 键 值` 命令即时修改。图形界面中的开关与下拉框对应同样的键。

| 键 | 默认值 | 说明 |
|---|---|---|
| `ENABLE` | `true` | 总开关 |
| `IDLE_MINUTES` | `10` | 空闲多少分钟后进入动态屏保 |
| `FIT_MODE` | `cover` | `cover` 铺满裁切（无黑边不变形）/ `tile` 平铺 |
| `VIDEO_RES` | `720` | 预转码短边：`720` / `1080` / `2k` |
| `VIDEO_FPS` | `30` | 帧率：`30` / `60` |
| `SYNC_SYSTEM_WALLPAPER` | `true` | 做缓存时同步替换各工作区桌面与锁屏壁纸（Wayland 走 DConfig，X11 走 Appearance1；视频取第一帧，模式与屏保一致） |
| `BLUR` | `1` | 轻微虚化：`0` 关闭 / `1` 轻微 / `2` 稍强 |
| `DIM` | `0.3` | 变暗强度：`0` 不变暗，`0.1~0.3` 由轻到明显 |
| `MUTE` | `yes` | 屏保视频是否静音 |
| `SHOW_AVATAR` | `true` | 显示圆形头像 + 用户名 + 时间 + 日期浮层 |
| `AVATAR_PATH` | 空 | 自定义头像路径；留空自动用当前系统用户头像 |
| `REQUIRE_PASSWORD` | `true` | 动鼠标后是否要输密码解锁（`false` 直接回桌面） |
| `PROMPT_TIMEOUT` | `20` | 密码框无输入多少秒后退回屏保 |
| `LOCK_PASSWORD` | 空 | 明文后备密码；留空用系统用户密码（PAM 验证） |
| `SKIP_FULLSCREEN` | `true` | 已有全屏程序时不触发 |
| `APPLY_POWER_POLICY` | `true` | 启动时接管系统锁屏/关屏/唤醒密码策略，避免打断屏保 |
| `POLL_SEC` | `0.5` | 空闲检测间隔（秒） |
| `MOVE_PX` | `60` | 鼠标唤醒位移阈值（0.4 秒内位移超过该像素才算动鼠标） |
| `GRACE_SEC` | `1` | 屏保启动后的宽限秒数，避免刚触发时误弹密码框 |

## 工作原理简述

1. **壁纸来源**：按 Fresco 的 `~/.config/fresco/config.toml` 解析每块显示器的壁纸（优先 `monitors.<name>`，否则回退全局 `wallpaper`），支持视频与静态图片。
2. **缓存预热**：ffmpeg 抽帧/预转码到 `~/.cache/fresco-screensaver/prewarm-videos/`（VAAPI 硬解播放），生成分钟级播放清单指针；`test` 通过 SIGUSR1 唤醒 + 清单/着色器缓存预热实现秒响应。
3. **系统壁纸联动**：Deepin 27 Treeland 通过系统 D-Bus `org.desktopspec.ConfigManager` 直接更新用户 DConfig `org.deepin.dde.treeland.user` 的 `wallpaperConfig`（`outputName` 由 `/sys/class/drm/card*-<connector>/edid` 映射，工作区索引从 0 开始，同时写 `lockScreenWallpaper`），只读取 `numWorkspace`，不修改工作区数量与当前工作区；首帧 PNG 写入 `/var/cache/wallpapers/custom-wallpapers/<用户>/fresco-screensaver`（权限 644/755，dde 用户可读）。Deepin 25 / X11 回退到 `org.deepin.dde.Appearance1.SetWorkspaceBackgroundForMonitor`（工作区数兼容 kwinrc `[VirtualDesktops]` / `[Desktops]`），写完后以外观服务 `Wallpaper_Uris` 的 `valueChanged`（仅切换尾部换行、不改 JSON 内容）通知 `dde-shell` 桌面背景插件重绘；写入失败时不更新同步状态以便下次重试。`cover_crop` 与屏保一致。
4. **并发防护**：`write_current_ptr` 校验 `config.toml` 的 `mtime_ns` 一致性；`prewarm_playlist` 与系统壁纸同步各自持 `flock` 互斥；播放器缓存刷新完成后经标记文件交回守护主循环热切换。

运行时缓存（`~/.cache/fresco-screensaver/`、`/tmp/fresco-*`）在重启后自动生成，无需纳入备份。

## 备份

NAS 长期归档路径：`/media/chenchao/家庭存储/备份恢复/deepin备份/ai备份/fresco屏保自动壁纸联动-2026-12-26/`，内含完整文件、日志快照与还原说明（`README.md`）。
