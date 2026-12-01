# "Watched on a phone" look for record_invite.py (DV_PHONE=1):
# the recorded invitation plays inside a phone mockup (bezel, dynamic island, status bar)
# over a soft blurred copy of itself, with a tap ripple where the guest taps to open.
# Hook text sits above the phone, @devetify below it.
# DV_STATUS=dark → dark status-bar icons (for light invitations); default white.
import os
from PIL import Image, ImageDraw, ImageFilter, ImageFont

CW, CH = 1080, 1920
SW, SH = 792, 1408                  # screen (9:16)
BZ = 22                             # bezel
PW, PH = SW + 2 * BZ, SH + 2 * BZ
PX, PY = (CW - PW) // 2, 290
SX, SY = PX + BZ, PY + BZ
R_PHONE, R_SCREEN = 112, 90

def _font(size, bold=True):
    for f in (["/usr/share/fonts/opentype/inter/Inter-SemiBold.otf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
              if bold else ["/usr/share/fonts/opentype/inter/Inter-Medium.otf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]):
        if os.path.exists(f): return ImageFont.truetype(f, size)
    return ImageFont.load_default()

def make_frame(path, status_dark=False, clock="9:41"):
    im = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    # soft drop shadow
    sh = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((PX + 6, PY + 30, PX + PW + 6, PY + PH + 40), R_PHONE, fill=(0, 0, 0, 150))
    im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(38)))
    d = ImageDraw.Draw(im)
    # side buttons
    for (x, y, h) in [(PX - 7, PY + 260, 70), (PX - 7, PY + 370, 120), (PX - 7, PY + 510, 120), (PX + PW - 1, PY + 400, 180)]:
        d.rounded_rectangle((x, y, x + 8, y + h), 4, fill=(48, 48, 52, 255))
    # body: metal rim + black bezel
    d.rounded_rectangle((PX, PY, PX + PW, PY + PH), R_PHONE, fill=(70, 70, 76, 255))
    d.rounded_rectangle((PX + 4, PY + 4, PX + PW - 4, PY + PH - 4), R_PHONE - 4, fill=(12, 12, 14, 255))
    # screen hole
    hole = Image.new("L", (CW, CH), 255)
    ImageDraw.Draw(hole).rounded_rectangle((SX, SY, SX + SW, SY + SH), R_SCREEN, fill=0)
    a = im.getchannel("A"); im.putalpha(Image.composite(a, Image.new("L", (CW, CH), 0), hole))
    d = ImageDraw.Draw(im)
    # dynamic island
    iw, ih = 230, 64
    d.rounded_rectangle((CW // 2 - iw // 2, SY + 22, CW // 2 + iw // 2, SY + 22 + ih), ih // 2, fill=(0, 0, 0, 255))
    # status bar
    c = (20, 20, 22, 255) if status_dark else (255, 255, 255, 255)
    f = _font(34)
    cy = SY + 22 + ih // 2
    tw = d.textlength(clock, font=f)
    d.text((SX + 118 - tw / 2, cy), clock, font=f, fill=c, anchor="lm")
    x = SX + SW - 190                                   # signal bars
    for k in range(4):
        hh = 9 + k * 6
        d.rounded_rectangle((x + k * 11, cy + 13 - hh, x + k * 11 + 7, cy + 13), 2, fill=c)
    x += 58                                             # wifi
    for k, r in enumerate((26, 18, 10)):
        d.arc((x + 18 - r, cy + 12 - r, x + 18 + r, cy + 12 + r), 225, 315, fill=c, width=5)
    d.ellipse((x + 15, cy + 8, x + 21, cy + 14), fill=c)
    x += 50                                             # battery
    d.rounded_rectangle((x, cy - 11, x + 46, cy + 12), 7, outline=c, width=3)
    d.rounded_rectangle((x + 5, cy - 6, x + 37, cy + 7), 3, fill=c)
    d.rounded_rectangle((x + 48, cy - 4, x + 52, cy + 5), 2, fill=c)
    # thin glass highlight on the rim
    im.save(path)

def make_ring(path):
    s = 200
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    d.ellipse((50, 50, 150, 150), fill=(255, 255, 255, 110))
    d.ellipse((20, 20, 180, 180), outline=(255, 255, 255, 200), width=6)
    im.filter(ImageFilter.GaussianBlur(1)).save(path)

def filter_graph(work, hook_lines, hook_font, taps):
    """inputs: 0 = recording, 1 = frame png, 2 = ring png. returns -filter_complex string ending in [vout]."""
    rx, ry = SX + SW // 2 - 100, SY + SH // 2 - 100
    g = ["[0:v]fps=30,split[a][b]",
         f"[a]scale={CW}:{CH}:force_original_aspect_ratio=increase,crop={CW}:{CH},boxblur=40:3,eq=brightness=-0.12:saturation=0.85[bg]",
         f"[b]scale={SW}:{SH}:flags=lanczos,setsar=1[scr]",
         f"[bg][scr]overlay={SX}:{SY}[s1]",
         "[s1][1:v]overlay=0:0[s2]"]
    last = "s2"
    for k, t in enumerate(taps):
        g.append(f"[2:v]format=rgba,fade=t=in:st={t:.2f}:d=0.08:alpha=1,fade=t=out:st={t + 0.2:.2f}:d=0.35:alpha=1[r{k}]")
        g.append(f"[{last}][r{k}]overlay={rx}:{ry}:enable='between(t,{t:.2f},{t + 0.6:.2f})'[t{k}]")
        last = f"t{k}"
    txt = ("drawtext=text='@devetify':font='Cormorant Garamond':fontsize=50:fontcolor=white@0.8"
           f":shadowcolor=black@0.4:shadowx=2:shadowy=2:x=(w-text_w)/2:y={PY + PH + 50}")
    alpha = "1"   # in phone mode the hook stays above the phone for the whole clip
    n = len(hook_lines)
    for k, line in enumerate(hook_lines):
        tf = work / f"hook{k}.txt"; tf.write_text(line)
        y = PY // 2 - n * 48 + k * 96 + 4
        txt += (f",drawtext=textfile='{tf}':fontfile='{hook_font}':fontsize=56:fontcolor=white:alpha='{alpha}'"
                f":box=1:boxcolor=black@0.55:boxborderw=18:x=(w-text_w)/2:y={y}")
    g.append(f"[{last}]{txt},format=yuv420p[vout]")
    return ";".join(g)
