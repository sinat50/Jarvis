"""
Direct control of Stremio's player (mpv) through Stremio's own interface, over WebView2's
local debugging port (Stremio must be started by Jarvis / stremio_debug_start.ps1).

  python tools/stremio_player.py status            what's playing, where, how long
  python tools/stremio_player.py seek -300         relative seek in seconds (+/-)
  python tools/stremio_player.py goto 2700         absolute position in seconds
  python tools/stremio_player.py restart           back to the start
  python tools/stremio_player.py pause | play
  python tools/stremio_player.py subs off | on
  python tools/stremio_player.py duck | unduck    mute while you talk to Jarvis, then unmute
  python tools/stremio_player.py fullscreen on | off   (checks first, so it never toggles the wrong way)

Prints one short sentence for Jarvis. Exit 2 = debugging port not available (fall back).
"""
import json
import sys
import time
import urllib.request

PORT = 9223

HOOK = r"""
(()=>{ if (window.__jarvis) return 'present';
  const J = window.__jarvis = {props:{}, at:{}};
  const rec = (raw) => { try {
      const m = typeof raw === 'string' ? JSON.parse(raw) : raw;
      const a = m && m.args;
      if (a && a[0] === 'mpv-prop-change' && a[1]) { J.props[a[1].name] = a[1].data; J.at[a[1].name] = Date.now(); }
    } catch (e) {} };
  const w = window.chrome && window.chrome.webview;
  if (w) w.addEventListener('message', e => rec(e.data));
  return 'installed'; })()
"""


def fail(msg, code=1):
    print(msg)
    sys.exit(code)


def connect():
    import websocket
    targets, why = None, ""
    for attempt in range(2):
        try:
            targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list", timeout=3).read())
            break
        except Exception as e:
            why = f"port {PORT}: {e.__class__.__name__} {e}"
            time.sleep(0.3)
    if targets is None:
        print(why[:200], file=sys.stderr)
        fail("NO_DEBUG", 2)
    pages = [t for t in targets if t.get("type") == "page"]
    page = next((t for t in pages if "stremio" in t.get("url", "")), None) or (pages[0] if len(pages) == 1 else None)
    if not page:
        print("pages: " + " | ".join(t.get("url", "")[:80] for t in targets), file=sys.stderr)
        fail("NO_DEBUG", 2)
    return websocket.create_connection(page["webSocketDebuggerUrl"], timeout=8, suppress_origin=True)


class Page:
    def __init__(self):
        self.ws = connect()
        self.n = 0

    def ev(self, expr):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": "Runtime.evaluate",
                                 "params": {"expression": expr, "returnByValue": True, "awaitPromise": True}}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.n:
                r = m.get("result", {})
                if "exceptionDetails" in r:
                    raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", "js error"))
                return r.get("result", {}).get("value")

    def send(self, *args):
        msg = json.dumps({"id": 0, "type": 6, "args": list(args)})
        return self.ev("(()=>{const m=%s;const t=window.qt&&window.qt.webChannelTransport;"
                       "if(t&&t.send){t.send(m);return 'qt'}"
                       "if(window.chrome&&window.chrome.webview){window.chrome.webview.postMessage(m);return 'webview'}"
                       "return 'none'})()" % json.dumps(msg))

    def set_prop(self, name, value):
        return self.send("mpv-set-prop", [name, value])

    def props(self, wait_for=("time-pos",), timeout=2.0):
        self.ev(HOOK)
        end = time.time() + timeout
        while True:
            p = self.ev("window.__jarvis.props")
            if all(k in p for k in wait_for) or time.time() > end:
                return p
            time.sleep(0.1)

    def info(self):
        """Title/episode/duration from Stremio's own player state."""
        try:
            s = self.ev("(async()=>{try{const s=await window.core.getState('player');"
                        "const m=s.metaItem&&(s.metaItem.content||s.metaItem);"
                        "const v=s.selected&&s.selected.streamRequest;"
                        "const li=s.libraryItem;"
                        "return {name:(m&&m.name)||(s.title)||null, video:s.selected&&s.selected.metaRequest&&s.selected.metaRequest.path&&s.selected.metaRequest.path.id,"
                        "videoId:(s.selected&&s.selected.streamRequest&&s.selected.streamRequest.path&&s.selected.streamRequest.path.id)||null,"
                        "duration:li&&li.state&&li.state.duration, title:s.title||null,"
                        "ep:(s.seriesInfo)||null}}catch(e){return {err:String(e)}}})()")
        except Exception as e:
            s = {"err": str(e)}
        try:
            s["ui_title"] = self.ev("(()=>{const e=document.querySelector('[class*=player-title]');return e?e.textContent.trim():null})()")
        except Exception:
            pass
        return s or {}


def hms(sec):
    sec = int(max(0, sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    if h:
        return f"{h} hour{'s' if h > 1 else ''} {m} minute{'s' if m != 1 else ''}"
    if m:
        return f"{m} minute{'s' if m != 1 else ''}" + (f" {s} seconds" if s and m < 5 else "")
    return f"{s} seconds"


def main():
    if len(sys.argv) < 2:
        fail(__doc__)
    cmd, arg = sys.argv[1].lower(), (sys.argv[2] if len(sys.argv) > 2 else "")
    p = Page()
    if cmd in ("pause", "play"):   # no need to wait for the position first
        if not p.ev("location.href.includes('/player/')"):
            fail("Nothing's open in Stremio's player.", 3)
        if arg == "if-needed":   # bare "pause"/"play": only if Stremio is the thing to pause/resume
            paused = p.props(wait_for=("pause",), timeout=0.8).get("pause")
            if (cmd == "pause" and paused is True) or (cmd == "play" and paused is False):
                fail("Stremio's already " + ("paused." if paused else "playing."), 5)
        p.set_prop("pause", cmd == "pause")
        print("Paused." if cmd == "pause" else "Resuming.")
        return
    if cmd == "fullscreen":
        want = (arg or "on").lower() not in ("off", "exit", "no", "false")
        is_fs = "(()=>!!document.fullscreenElement || (window.innerWidth>=screen.width-2 && window.innerHeight>=screen.height-2))()"
        if bool(p.ev(is_fs)) == want:
            print("It's already full screen." if want else "It's not full screen.")
            return
        for _ in range(1):   # one press only: never toggle twice
            for typ in ("keyDown", "keyUp"):   # Stremio's own F shortcut, sent straight to the page
                p.n += 1
                p.ws.send(json.dumps({"id": p.n, "method": "Input.dispatchKeyEvent", "params": {
                    "type": typ, "key": "f", "code": "KeyF", "text": "f" if typ == "keyDown" else "",
                    "windowsVirtualKeyCode": 70, "nativeVirtualKeyCode": 70}}))
                while json.loads(p.ws.recv()).get("id") != p.n:
                    pass
            end = time.time() + 2.5
            while time.time() < end:
                time.sleep(0.15)
                if bool(p.ev(is_fs)) == want:
                    print("Full screen." if want else "Out of full screen.")
                    return
        fail("I pressed full screen but couldn't confirm it changed, sir.", 1)
    if cmd == "duck":
        p.ev(HOOK)
        playing = p.ev("(()=>location.href.includes('/player/') && !(window.__jarvis.props||{}).pause"
                       " && !(window.__jarvis.props||{}).mute)()")
        if playing:
            p.set_prop("mute", True)
            p.ev("window.__jarvis.ducked = Date.now()")
        print("ducked" if playing else "not playing")
        return
    if cmd == "unduck":
        p.ev(HOOK)
        if p.ev("!!window.__jarvis.ducked"):
            p.set_prop("mute", False)
            p.ev("window.__jarvis.ducked = 0")
        print(" ")
        return
    props = p.props(timeout=1.0)
    pos = props.get("time-pos")
    dur = props.get("duration")
    if pos is None or not dur:
        # paused (no live updates) or hook just installed: use Stremio's saved progress
        try:
            st = p.ev("(async()=>{try{const s=await window.core.getState('player');const li=s.libraryItem;"
                      "return li&&li.state?{t:li.state.timeOffset,d:li.state.duration}:null}catch(e){return null}})()") or {}
        except Exception:
            st = {}
        if pos is None and st.get("t") is not None:
            pos = st["t"] / 1000.0
        if not dur and st.get("d"):
            dur = st["d"] / 1000.0
    if cmd == "where":
        # machine-readable: which episode and how far in (used to guard "next episode")
        href = p.ev("location.href") or ""
        vid = None
        import re as _re
        from urllib.parse import unquote
        m = _re.search(r"/player/.*/([^/?#]+)(?:\?|$)", href)
        if m:
            vid = unquote(m.group(1))
        print(json.dumps({"video": vid, "pos": pos, "playing": "/player/" in href}))
        return
    if cmd == "status":
        inf = p.info()
        dur = dur or (inf.get("duration") or 0) / (1000 if (inf.get("duration") or 0) > 100000 else 1)
        what = inf.get("title") or inf.get("ui_title") or inf.get("name") or "something"
        if pos is None:
            fail(f"Stremio is open on {what}, but nothing's playing.", 0)
        left = f", {hms(dur - pos)} left" if dur else ""
        state = " It's paused." if props.get("pause") else ""
        print(f"You're watching {what}, {hms(pos)} in{left}.{state}")
        return
    if pos is None and cmd in ("seek", "goto", "restart"):
        fail("Nothing's playing in Stremio, sir.")
    if cmd == "seek":
        new = pos + float(arg)
        if dur:
            new = min(new, dur - 2)
        new = max(0.0, new)
        p.set_prop("time-pos", round(new, 2))
        print(" ")
    elif cmd == "goto":
        p.set_prop("time-pos", max(0.0, float(arg)))
        print(" ")
    elif cmd == "restart":
        p.set_prop("time-pos", 0.0)
        print("Starting it over.")
    elif cmd in ("pause", "play"):
        p.set_prop("pause", cmd == "pause")
        print("Paused." if cmd == "pause" else "Resuming.")
    elif cmd == "subs":
        if arg.lower() in ("off", "no", "none"):
            p.set_prop("sid", "no")
            print("Subtitles off.")
        else:
            p.set_prop("sid", "auto")
            print("Subtitles on.")
    else:
        fail(f"Unknown player command {cmd}.")


if __name__ == "__main__":
    main()
