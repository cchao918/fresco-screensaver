#!/usr/bin/env python3
# 生成登录页风格的叠加层 PNG（透明背景：圆形用户头像 + 用户名 + 时间 + 日期）
# 用法：overlay.py 输出png 宽 高 [头像路径] [--blur 0|1|2] [--shader 输出glsl路径]
#   --shader 与 --blur 同时给出（或单独 --blur）时，额外生成 GPU 模糊+浮层合成的 GLSL 着色器。
#   若浮层不需要显示（对应参数传空文件路径或 --no-overlay），着色器只做模糊。
import sys, time, getpass, os
from PIL import Image, ImageDraw, ImageFont, ImageFilter

args = sys.argv[1:]
opts = {}
pos = []
i = 0
while i < len(args):
    if args[i].startswith("--") and i + 1 < len(args):
        opts[args[i][2:]] = args[i + 1]
        i += 2
    else:
        pos.append(args[i])
        i += 1

out_path = pos[0]
W, H = int(pos[1]), int(pos[2])
avatar = pos[3] if len(pos) > 3 else ""
blur_level = int(opts.get("blur", "-1"))
shader_out = opts.get("shader", "")
overlay_enabled = opts.get("no-overlay", "0") != "1"
if not avatar or not os.path.isfile(avatar):
    # 自动找当前用户的头像
    candidates = [
        f"/var/lib/AccountsService/icons/local/{getpass.getuser()}",
        "/var/lib/AccountsService/icons/local",
    ]
    avatar = ""
    for c in candidates:
        if os.path.isfile(c):
            avatar = c
            break
        if os.path.isdir(c):
            for f in os.listdir(c):
                if f.startswith(getpass.getuser()) and f.lower().endswith((".png", ".jpg", ".jpeg")):
                    avatar = os.path.join(c, f)
                    break
            if avatar:
                break
    if not avatar:
        avatar = "/var/lib/AccountsService/icons/default"

font_dirs = ["/usr/share/fonts/opentype/noto", "/usr/share/fonts/truetype/noto"]
def font(name, size):
    for d in font_dirs:
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()

layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
cx = W // 2
# 柔和暗色光晕改由 GLSL 数学实时计算（见下方 glow_glsl）：
# 1) 不再把 1000x1000 柔光像素编码成 7.8MB hex 纹理（纹理只剩头像+文字，mpv 加载更快）
# 2) 也省去 PIL 全屏高斯模糊与 PNG 落盘
d = ImageDraw.Draw(layer)

# 圆形头像
size = max(160, min(240, int(min(W, H) * 0.17)))
pad = 14
cy = H // 2 - int(size * 0.62)
if avatar and os.path.isfile(avatar):
    im = Image.open(avatar).convert("RGBA")
    s = min(im.size)
    im = im.crop(((im.width - s)//2, (im.height - s)//2, (im.width + s)//2, (im.height + s)//2))
    im = im.resize((size, size), Image.LANCZOS)
    x0, y0 = cx - (size//2 + pad), cy - (size//2 + pad)
    d.ellipse((x0+4, y0+8, x0+size+2*pad+4, y0+size+2*pad+8), fill=(0, 0, 0, 110))
    d.ellipse((x0-2, y0-2, x0+size+2*pad+2, y0+size+2*pad+2), fill=(255, 255, 255, 240))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size-1, size-1), fill=255)
    layer.paste(im, (x0+pad, y0+pad), mask)
    d = ImageDraw.Draw(layer)

font_u = font("NotoSansCJK-Bold.ttc", max(24, int(size * 0.15)))
font_t = font("NotoSansCJK-Bold.ttc", max(48, int(size * 0.32)))
font_d = font("NotoSansCJK-Regular.ttc", max(18, int(size * 0.1)))

def center(text, y, f, fill):
    bb = d.textbbox((0, 0), text, font=f)
    w = bb[2] - bb[0]
    d.text((cx - w/2, y), text, font=f, fill=fill,
           stroke_width=2, stroke_fill=(0, 0, 0, 150))

base_y = cy + size//2 + pad + 20
ts_opt = opts.get("ts", "")
try:
    tm_now = time.localtime(float(ts_opt)) if ts_opt else time.localtime()
except ValueError:
    tm_now = time.localtime()
center(getpass.getuser(), base_y, font_u, (255, 255, 255, 250))
center(time.strftime("%H:%M", tm_now), base_y + int(size*0.28), font_t, (255, 255, 255, 255))
week = "一二三四五六日"[tm_now.tm_wday]
center(time.strftime("%Y年%m月%d日", tm_now) + "  星期" + week, base_y + int(size*0.72), font_d, (255, 255, 255, 230))

# 原子保存 PNG，避免 mpv 或读图线程读到覆盖写一半的文件
# GPU 着色器模式不需要落盘 PNG 时传 --no-png 1 跳过（省约 180ms PNG 编码）
if opts.get("no-png", "0") != "1":
    tmp_png = f"{out_path}.tmp.{os.getpid()}.png"
    layer.save(tmp_png, format="PNG")
    os.replace(tmp_png, out_path)

# 可选：生成纯 GPU 端执行的「模糊 + 裁边浮层纹理」着色器（配合 hwdec=vaapi 零拷贝）
if shader_out and (blur_level >= 0 or overlay_enabled):
    blur_pass = ""
    if blur_level > 0:
        radius = 8.0 if blur_level == 1 else 15.0
        blur_pass = f"""    vec2 pt = HOOKED_pt;
    vec4 acc = vec4(0.0);
    float wsum = 0.0;
    for (int i = 0; i < 8; i++) {{
        float r = sqrt((float(i) + 0.5) / 8.0);
        float theta = float(i) * 2.39996323;
        vec2 off = vec2(cos(theta), sin(theta)) * r * {radius:.1f} * pt;
        float w = exp(-1.5 * r * r);
        acc += HOOKED_tex(p + off) * w;
        wsum += w;
    }}
    vec4 bg = acc / wsum;"""
    else:
        blur_pass = "    vec4 bg = HOOKED_tex(p);"

    ov_header = ""
    ov_body = ""
    if overlay_enabled:
        rgba = layer.convert("RGBA")
        bb = rgba.split()[3].getbbox()
        if bb:
            bx0 = max(0, bb[0] - 4); by0 = max(0, bb[1] - 4)
            bx1 = min(W, bb[2] + 4); by1 = min(H, bb[3] + 4)
            crop = rgba.crop((bx0, by0, bx1, by1))
            cw, ch = crop.size
            u0, v0 = bx0 / float(W), by0 / float(H)
            u1, v1 = (bx0 + cw) / float(W), (by0 + ch) / float(H)
            ov_header = (
                f"//!TEXTURE OV_TEX\n//!SIZE {cw} {ch}\n//!FORMAT rgba8\n"
                f"//!FILTER LINEAR\n//!BORDER CLAMP\n{crop.tobytes().hex()}\n\n"
            )
            # 解析式柔光暗晕（等价于原椭圆高斯柔光的柔和暗色衬托，峰值 alpha ~0.34，sigma ~240px）
            gcx, gcy = W / 2.0, H / 2.0 + 20.0
            glow_line = (
                f"    vec2 gp = (p - vec2({gcx / W:.6f}, {gcy / H:.6f})) * vec2({W:.1f}, {H:.1f});\n"
                f"    bg.rgb *= (1.0 - 0.34 * exp(-dot(gp, gp) / 115200.0));\n"
            )
            ov_body = glow_line + f"""    if (p.x >= {u0:.6f} && p.x <= {u1:.6f} && p.y >= {v0:.6f} && p.y <= {v1:.6f}) {{
        vec2 tuv = vec2((p.x - {u0:.6f}) / ({u1-u0:.6f}), (p.y - {v0:.6f}) / ({v1-v0:.6f}));
        vec4 fg = texture(OV_TEX, tuv);
        bg.rgb = mix(bg.rgb, fg.rgb, fg.a);
    }}"""

    glsl = ov_header + f"""//!DESC FrescoBlurOverlay
//!HOOK SCALED
//!BIND HOOKED
//!BIND {('OV_TEX' if ov_header else '')}

vec4 hook() {{
    vec2 p = HOOKED_pos;
{blur_pass}
{ov_body}
    return bg;
}}
"""
    # 未绑 OV_TEX 时去掉空的 BIND 行，避免解析器报错
    glsl = glsl.replace("//!BIND \n", "")
    tmp_glsl = f"{shader_out}.tmp.{os.getpid()}"
    with open(tmp_glsl, "w") as f:
        f.write(glsl)
    os.replace(tmp_glsl, shader_out)
