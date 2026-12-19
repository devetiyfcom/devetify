import sys, os, re, asyncio, pathlib, shutil, subprocess, time
from playwright.async_api import async_playwright

# usage: record_invite.py <index.html> <out.mp4> [n_sections]
# "Invitation feel" clip: the real invitation as a guest sees it on the phone —
# tap-to-open intro, then smooth real scrolling that stops on the hero and the most
# striking whole sections. 10-15 s, 1080x1920, dates/venues/countdowns blurred, @devetify mark.
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from blur import BLUR_JS
from record_book import pick   # same "most striking sections" choice as the book style

src = pathlib.Path(sys.argv[1]).resolve()
out = pathlib.Path(sys.argv[2]).resolve()
n_keep = int(sys.argv[3]) if len(sys.argv) > 3 else 3
W, H = 540, 960
INTRO = float(os.environ.get("DV_INTRO", 3.0))   # seconds after the tap for the opening animation
# DV_SPEED: speed up the page timeline (CSS animations + timers) for invitations with a long intro, e.g. 1.6
COVER_HOLD = float(os.environ.get("DV_COVER_HOLD", 0))   # with DV_FROM_TAP: seconds the cover stays before the tap
SPEED = float(os.environ.get("DV_SPEED", 1.0))
HOLD = float(os.environ.get("DV_HOLD", 1.3))
AST = float(os.environ.get("DV_AUDIO_START", 0))   # seconds into the music track   # pause on each section (short clip = watched to the end, ~8 s total)
SCROLL_MS = 600      # smooth scroll duration between sections
# DV_HOOK: text shown on top for the first ~2.5 s so the first second already says what this is
# ("|" = new line). Default is a generic hook; put the couple's names in it when possible.
# DV_ACT: JS to run after scrolling to a section, e.g. DV_ACT='1=>document.querySelector("#x").click();;2=>...'
# DV_NOTE: caption shown while a section is on screen, e.g. DV_NOTE='1=>Şəklə toxun|tarix açılır;;2=>...' ("|" = new line)
NOTES = {int(k): v for k, v in (a.split("=>", 1) for a in os.environ.get("DV_NOTE", "").split(";;") if "=>" in a)}
NOTE_Y = int(os.environ.get("DV_NOTE_Y", 300))
ACTS = {int(k): v for k, v in (a.split("=>", 1) for a in os.environ.get("DV_ACT", "").split(";;") if "=>" in a)}
HOOK = os.environ.get("DV_HOOK", "Qonaqlarınız dəvətnaməni|telefonda belə açacaq")
HOOK_FONT = next((f for f in ["/usr/share/fonts/opentype/inter/Inter-Bold.otf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"] if os.path.exists(f)), "")

FIND_SECTIONS = """() => {
  const vis = e => { const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
    return r.height > 160 && r.width > 200 && cs.display !== 'none' && cs.visibility !== 'hidden' && cs.position !== 'fixed'; };
  const rsvp = e => /rsvp|count|timer|anket|cavab/i.test((e.className||'') + ' ' + (e.id||'')) || e.querySelector('form,input,textarea,select');
  let secs = [...document.querySelectorAll(window.DV_SEC_SEL || 'section')].filter(vis);
  secs = secs.filter(e => !secs.some(o => o !== e && o.contains(e)));
  const nonR = secs.filter(e => !rsvp(e)); if (nonR.length >= 2 && !window.DV_FORMS) secs = nonR;
  secs.forEach((e, i) => e.dataset.dvSec = i);
  return secs.length; }"""

# smooth-scroll the element's top (or centre, if it fits) into view over `ms`
SCROLL_TO = """async ([i, ms, vh]) => {
  const el = document.querySelector('[data-dv-sec="' + i + '"]'); if (!el) return;
  const scroller = (() => { let p = el.parentElement;
    while (p && p !== document.body) { const s = getComputedStyle(p).overflowY;
      if ((s === 'auto' || s === 'scroll') && p.scrollHeight > p.clientHeight) return p; p = p.parentElement; }
    return document.scrollingElement || document.documentElement; })();
  const r = el.getBoundingClientRect();
  const base = scroller === (document.scrollingElement || document.documentElement) ? 0 : scroller.getBoundingClientRect().top;
  let delta = r.top - base;
  if (r.height < vh) delta -= (vh - r.height) / 2;
  const start = scroller.scrollTop, t0 = performance.now();
  await new Promise(res => { const step = now => { const k = Math.min(1, (now - t0) / ms);
      const e = k < .5 ? 2*k*k : 1 - Math.pow(-2*k + 2, 2) / 2;
      scroller.scrollTop = start + delta * e; k < 1 ? requestAnimationFrame(step) : res(); };
    requestAnimationFrame(step); });
}"""

async def open_page(b, rec_dir=None):
    kw = dict(viewport={"width": W, "height": H}, is_mobile=True, has_touch=True)
    if rec_dir: kw.update(record_video_dir=str(rec_dir), record_video_size={"width": W, "height": H})
    ctx = await b.new_context(**kw)
    if os.environ.get("DV_KEEP"):   # sections allowed to stay sharp, e.g. DV_KEEP='#mekan'
        await ctx.add_init_script("window.DV_KEEP=" + repr(os.environ["DV_KEEP"]) + ";")
    # never write into a client's real database while recording: answer Supabase/REST calls locally
    await ctx.route(re.compile(r".*/rest/v1/.*"), lambda r: r.fulfill(status=200, content_type="application/json", body="{}"))
    if os.environ.get("DV_NOW"):    # pretend "now" is this ISO time (e.g. a past event: live countdown, open vote)
        await ctx.add_init_script("(() => { const off = Date.parse(" + repr(os.environ["DV_NOW"]) + ") - Date.now(), D = Date;"
            " const N = function(...a) { return a.length ? new D(...a) : new D(D.now() + off); };"
            " N.now = () => D.now() + off; N.parse = D.parse; N.UTC = D.UTC; N.prototype = D.prototype; window.Date = N; })();")
    if os.environ.get("DV_FORMS"):   # keep sections with forms/inputs selectable (e.g. a striking vote section)
        await ctx.add_init_script("window.DV_FORMS=1;")
    if os.environ.get("DV_SEC_SEL"):  # what counts as a section when the page uses e.g. <div class="page">
        await ctx.add_init_script("window.DV_SEC_SEL=" + repr(os.environ["DV_SEC_SEL"]) + ";")
    if os.environ.get("DV_TIMERS") and SPEED != 1.0:   # with DV_SPEED: also speed up the page's setTimeout-driven steps
        await ctx.add_init_script("(() => { const k = " + str(SPEED) + ", st = window.setTimeout;"
            " window.setTimeout = (f, ms, ...a) => st(f, (ms || 0) / k, ...a); })();")
    if os.environ.get("DV_SHOW"):   # elements to keep sharp despite the blur rules, e.g. DV_SHOW='#dateBig,.cd'
        await ctx.add_init_script("window.DV_SHOW=" + repr(os.environ["DV_SHOW"]) + ";")
    await ctx.add_init_script(BLUR_JS)
    if SPEED != 1.0:
        await ctx.add_init_script(f"""(() => {{ const k = {SPEED}, st = window.setTimeout, si = window.setInterval;
          window.setTimeout = (f, d, ...a) => st(f, (d || 0) / k, ...a);
          window.setInterval = (f, d, ...a) => si(f, (d || 0) / k, ...a); }})();""")
    return ctx

async def new_page(ctx):
    pg = await ctx.new_page()
    if SPEED != 1.0:
        cdp = await ctx.new_cdp_session(pg)
        await cdp.send("Animation.enable"); await cdp.send("Animation.setPlaybackRate", {"playbackRate": SPEED})
    return pg

def find_music():
    # the invitation's own music: DV_AUDIO=path, DV_AUDIO=none to mute, else the mp3 the page's <audio> uses
    m = os.environ.get("DV_AUDIO")
    if m: return "" if m == "none" else m
    for ref in re.findall(r'["\']([^"\']+\.(?:mp3|m4a|ogg))["\']', src.read_text(errors="ignore")):
        f = (src.parent / ref).resolve()
        if f.is_file(): return str(f)
    m = re.search(r'<audio[^>]*src=["\']data:audio/[a-z0-9.+-]+;base64,([^"\']+)', src.read_text(errors="ignore"))
    if m:                          # music embedded as a data URI
        import base64
        f = out.parent / ("_bgm_" + out.stem + ".mp3"); f.write_bytes(base64.b64decode(m.group(1))); return str(f)
    return ""

async def tap_open(pg, mark=None):
    # DV_FROM_TAP=1: start the clip right at the first tap so the whole envelope opening is shown
    if mark and os.environ.get("DV_FROM_TAP"): mark()
    if mark and os.environ.get("DV_FROM_TAP"): await pg.wait_for_timeout(int(COVER_HOLD * 1000))   # let the cover be seen before the tap
    if os.environ.get("DV_TAP_SEL"):   # intro opens only from a specific element (e.g. a wax seal), one tap
        await pg.click(os.environ["DV_TAP_SEL"], force=True)
        if mark and not os.environ.get("DV_FROM_TAP"): mark()
    else:
        await pg.mouse.click(W / 2, H / 2)
        await pg.wait_for_timeout(1500)
        if mark and not os.environ.get("DV_FROM_TAP"): mark()                      # clip starts here: no static cover frames at the start
        await pg.mouse.click(W / 2, H / 2)
    for d in [x for x in os.environ.get("DV_TAPS", "").split(",") if x.strip()]:   # extra taps for multi-step intros (ms to wait before each)
        await pg.wait_for_timeout(int(d)); await pg.mouse.click(W / 2, H / 2)
    await pg.wait_for_timeout(int(INTRO * 1000))

async def main():
    work = out.parent / ("_inv_" + out.stem)
    shutil.rmtree(work, ignore_errors=True); work.mkdir(parents=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        # pass 1: find and rank sections
        ctx = await open_page(b)
        pg = await new_page(ctx)
        await pg.goto(src.as_uri(), wait_until="load"); await pg.wait_for_timeout(1200)
        await tap_open(pg)
        if 0 in ACTS: await pg.evaluate(ACTS[0]); await pg.wait_for_timeout(2500)
        n = await pg.evaluate(FIND_SECTIONS)
        chosen = []
        if n >= 2:
            shots = []
            for i in range(min(n, 8)):
                loc = pg.locator(f'[data-dv-sec="{i}"]')
                await loc.evaluate("e => e.scrollIntoView({block:'start'})"); await pg.wait_for_timeout(700)
                f = work / f"s{i}.png"
                try: await loc.screenshot(path=str(f), timeout=8000); shots.append(f)
                except Exception: pass
            keep = pick(shots, n_keep)
            chosen = [int(f.stem[1:]) for f in keep]
        if os.environ.get("DV_SECTIONS"):   # manual pick, e.g. DV_SECTIONS=0,1,2 (keeps the names section)
            chosen = [int(s) for s in os.environ["DV_SECTIONS"].split(",")]
        await ctx.close()
        # pass 2: record the real experience
        ctx = await open_page(b, work / "v")
        t0 = time.monotonic()
        pg = await new_page(ctx)
        await pg.goto(src.as_uri(), wait_until="load"); await pg.wait_for_timeout(1500)
        t_mark = []
        await tap_open(pg, lambda: t_mark.append(time.monotonic() - t0))
        t_tap = t_mark[0]
        await pg.evaluate(FIND_SECTIONS)
        note_t = []
        if chosen:
            for k, i in enumerate(chosen):
                if k == 0 and i == 0:            # hero is already on screen after the intro
                    await pg.wait_for_timeout(int(float(os.environ.get("DV_HERO_HOLD", HOLD)) * 1000))
                    if 0 in ACTS:                # DV_ACT 0=>...: tap something on the hero (e.g. a button that reveals the rest)
                        await pg.evaluate(ACTS[0]); await pg.wait_for_timeout(int(float(os.environ.get("DV_ACT0_WAIT", 2.0)) * 1000))
                        await pg.evaluate(FIND_SECTIONS)
                    continue
                ts = time.monotonic() - t0
                await pg.evaluate(SCROLL_TO, [i, SCROLL_MS, H])
                if i in ACTS:                    # DV_ACT: interact with this section like a guest would
                    await pg.wait_for_timeout(250); await pg.evaluate(ACTS[i])
                await pg.wait_for_timeout(int(HOLD * 1000))
                if i in NOTES: note_t.append((i, ts, time.monotonic() - t0))
        else:                                    # no <section> markup: gentle scroll
            for _ in range(int(HOLD * 3 * 4)):
                await pg.mouse.wheel(0, 40); await pg.wait_for_timeout(250)
        await pg.wait_for_timeout(int(float(os.environ.get("DV_END_HOLD", 0)) * 1000))   # let the last section be seen
        t_end = time.monotonic() - t0
        await ctx.close(); await b.close()
    webm = next((work / "v").glob("*.webm"))
    a0 = max(t_tap - 0.1, 0); dur = min(t_end - a0, 15.0)
    wm = "drawtext=text='@devetify':font='Cormorant Garamond':fontsize=46:fontcolor=white@0.55:shadowcolor=black@0.35:shadowx=2:shadowy=2:x=(w-text_w)/2:y=h-150"
    if HOOK:
        alpha = "if(lt(t,2.2),1,max(0,1-(t-2.2)/0.4))"
        for k, line in enumerate(HOOK.split("|")):
            tf = work / f"hook{k}.txt"; tf.write_text(line)
            wm += (f",drawtext=textfile='{tf}':fontfile='{HOOK_FONT}':fontsize=58:fontcolor=white:alpha='{alpha}'"
                   f":box=1:boxcolor=black@0.6:boxborderw=20:x=(w-text_w)/2:y={230 + k*100}")
    for i, ta, tb in note_t:
        ta, tb = ta - a0 + 0.3, tb - a0
        al = f"if(lt(t,{ta:.2f}),0,if(lt(t,{ta+0.25:.2f}),(t-{ta:.2f})/0.25,if(lt(t,{tb-0.2:.2f}),1,max(0,({tb:.2f}-t)/0.2))))"
        for k, line in enumerate(NOTES[i].split("|")):
            tf = work / f"note{i}_{k}.txt"; tf.write_text(line)
            wm += (f",drawtext=textfile='{tf}':fontfile='{HOOK_FONT}':fontsize=52:fontcolor=white:alpha='{al}'"
                   f":box=1:boxcolor=black@0.6:boxborderw=18:x=(w-text_w)/2:y={NOTE_Y + k*90}")
    music = find_music()
    if os.environ.get("DV_PHONE"):        # "watched on a phone" mockup, see phone.py
        import phone
        phone.make_frame(work / "frame.png", status_dark=bool(os.environ.get("DV_STATUS") == "dark"))
        phone.make_ring(work / "ring.png")
        taps = [0.15 + COVER_HOLD] if os.environ.get("DV_FROM_TAP") else []
        fg = phone.filter_graph(work, HOOK.split("|") if HOOK else [], HOOK_FONT, taps)
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{a0:.2f}", "-t", f"{dur:.2f}", "-i", str(webm),
               "-i", str(work / "frame.png"), "-loop", "1", "-t", f"{dur:.2f}", "-i", str(work / "ring.png")]
        if music: cmd += ["-i", music]
        cmd += ["-filter_complex", fg, "-map", "[vout]"]
        cmd += (["-map", "3:a", "-af", f"atrim={AST:.2f}:{AST+dur:.2f},asetpts=PTS-STARTPTS,loudnorm=I=-14:TP=-1.5,afade=t=in:d=0.3,afade=t=out:st={dur-1.2:.2f}:d=1.2",
                 "-c:a", "aac", "-b:a", "160k", "-shortest"] if music else ["-an"])
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart", str(out)]
        subprocess.run(cmd, check=True)
        shutil.rmtree(work, ignore_errors=True)
        print(f"duration={dur:.1f}s sections={chosen} phone=1")
        return
    au = (["-i", music, "-map", "0:v", "-map", "1:a", "-af", f"atrim={AST:.2f}:{AST+dur:.2f},asetpts=PTS-STARTPTS,loudnorm=I=-14:TP=-1.5,afade=t=in:d=0.3,afade=t=out:st={dur-1.2:.2f}:d=1.2",
           "-c:a", "aac", "-b:a", "160k", "-shortest"] if music else ["-an"])
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{a0:.2f}", "-t", f"{dur:.2f}", "-i", str(webm), *au[:2],
                    "-vf", f"scale=1080:1920:flags=lanczos,fps=30,setsar=1,{wm}", *au[2:], "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)], check=True)
    shutil.rmtree(work, ignore_errors=True)
    print(f"duration={dur:.1f}s sections={chosen}")

asyncio.run(main())
