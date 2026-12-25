"""
Open a show/movie in Stremio and start the best-sized stream.

  python tools/stremio_play.py "the office" --season 3 --episode 5
  python tools/stremio_play.py "interstellar"                 (movie, or opens a show's page)
  python tools/stremio_play.py "severance" --open-only
  python tools/stremio_play.py --pick                          (just pick a stream from the list on screen)
  python tools/stremio_play.py --resume "the office"           (carry on where you left off, from Stremio's library)

Looks titles up in Stremio's own catalog (Cinemeta), opens Stremio with a stremio:// link,
reads the stream list (Torrentio etc.) and clicks the best stream under the size limit in
stremio_settings.json. Prints one sentence for Jarvis to say. Exit 1 on failure.
"""
import difflib
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CINEMETA = "https://v3-cinemeta.strem.io"
NO_WINDOW = 0x08000000


def say(msg, ok=True):
    print(msg)
    sys.exit(0 if ok else 1)


def settings():
    d = {"series_max_gb_per_hour": 1.5, "movie_max_gb": 4.0, "min_gb_per_hour": 0.3, "preferred_quality": "1080p", "min_seeders": 3,
         "avoid": ["CAM", "HDCAM", "TS", "TELESYNC", "TELECINE", "SCR"]}
    try:
        with open(os.path.join(HERE, "stremio_settings.json"), encoding="utf-8-sig") as f:
            d.update({k: v for k, v in json.load(f).items() if not k.startswith("_")})
    except Exception:
        pass
    return d


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=12) as r:
        return json.loads(r.read().decode("utf-8"))


def find_title(query, kind=None):
    q = urllib.parse.quote(query)
    results = []
    for t in ([kind] if kind else ["series", "movie"]):
        try:
            metas = get_json(f"{CINEMETA}/catalog/{t}/top/search={q}.json").get("metas", [])
        except Exception:
            metas = []
        for rank, m in enumerate(metas[:8]):
            sim = difflib.SequenceMatcher(None, query.lower(), m.get("name", "").lower()).ratio()
            results.append((sim - rank * 0.03, t, m))
    if not results:
        return None
    results.sort(key=lambda x: -x[0])
    return results[0][1], results[0][2]


def runtime_hours(meta, kind):
    rt = str(meta.get("runtime") or "")
    m = re.search(r"(\d+)\s*h(?:ours?)?\s*(\d+)?", rt)
    if m:
        return int(m.group(1)) + int(m.group(2) or 0) / 60
    m = re.search(r"(\d+)\s*min", rt)
    if m:
        return int(m.group(1)) / 60
    return 1.0 if kind == "series" else 2.0


def ps_streams(mode, index=None, name=None):
    args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
            os.path.join(HERE, "tools", "stremio_streams.ps1"), "-Mode", mode]
    if index is not None:
        args += ["-Index", str(index)]
    if name:
        args += ["-Name", name]
    r = subprocess.run(args, capture_output=True, timeout=40, creationflags=NO_WINDOW)
    return r.returncode, r.stdout.decode("utf-8", "replace").strip()


# Clues that a release has subtitle tracks built in (best guess from the release name)
SUBS_YES = re.compile(r"(?<![a-z])(m?subs?|e-?subs?|multi[ .-]?subs?|eng[ .-]?subs?|subbed|subtitles?)(?![a-z])", re.I)
SUBS_LIKELY = re.compile(r"(?<![a-z])(amzn|nf|netflix|dsnp|disney\+?|hmax|max|atvp|hulu|pcok|pmtp|it|crav|stan|bcore|"
                         r"web[ .-]?dl|bluray|blu-ray|bdrip|brrip|remux|ntb|flux|cmrg|edith|smurf|tepes|kings|playweb|ethel|"
                         r"rarbg|psa|qxr|tgx|successfulcrab|nogroup)(?![a-z])", re.I)
SUBS_NO = re.compile(r"(?<![a-z])(yts|yify|korsub|hc|hardcoded|hardsub|hdcam)(?![a-z])|\.mp4\b", re.I)


def subs_score(name: str) -> int:
    """2 = says it has subs, 1 = release type that usually does, 0 = unknown, -1 = usually doesn't."""
    if SUBS_NO.search(name):
        return -1
    if SUBS_YES.search(name):
        return 2
    if SUBS_LIKELY.search(name):
        return 1
    return 0


QUALITY_RANK = {"2160p": 4, "4k": 4, "1440p": 3.5, "1080p": 3, "720p": 2, "576p": 1.5, "480p": 1}


def parse_stream(name):
    size = None
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(GB|MB)\b", name, re.I)
    if m:
        size = float(m.group(1).replace(",", "."))
        if m.group(2).upper() == "MB":
            size /= 1024
    q = None
    m = re.search(r"\b(2160p|4k|1440p|1080p|720p|576p|480p)\b", name, re.I)
    if m:
        q = m.group(1).lower()
    seeds = 0
    m = re.search(r"(\d+)\s*\S{0,3}\s*(?=\d+(?:[.,]\d+)?\s*(?:GB|MB))", name)  # torrentio: "👤 123 💾 2.1 GB"
    if m:
        seeds = int(m.group(1))
    cached = bool(re.search(r"\[(?:RD|AD|PM|DL|TB|ED|OC|PR)\+\]|\bRD\+|⚡", name))
    return {"size": size, "quality": q, "seeds": seeds, "cached": cached}


def size_cap(kind, hours, cfg):
    if kind == "movie":
        return float(cfg.get("movie_max_gb", 4.0))
    return max(float(cfg.get("series_max_gb_per_hour", 1.5)) * hours, float(cfg.get("series_min_limit_gb", 0.8)))


def pick(items, hours, cfg, kind="series"):
    cap = size_cap(kind, hours, cfg)
    floor = cfg["min_gb_per_hour"] * hours
    # your list plus the usual spellings of cinema recordings (CAMRip, HDTS, HDTC, DVDScr...)
    bad = list(cfg["avoid"] or []) + ["CAMRip", "HDCAM", "HQCAM", "HDTS", "HD-TS", "HDTC", "TC", "TELESYNC",
                                     "TELECINE", "SCR", "SCREENER", "DVDSCR", "PDVD", "PREDVD"]
    avoid = re.compile(r"(?<![a-z0-9])(" + "|".join(map(re.escape, bad)) + r")(?![a-z0-9])", re.I)
    pref = QUALITY_RANK.get(str(cfg["preferred_quality"]).lower(), 3)
    good = []
    for it in items:
        s = parse_stream(it["name"])
        if s["size"] is None or not (floor <= s["size"] <= cap):
            continue
        if avoid and avoid.search(it["name"]):
            continue
        if not s["cached"] and s["seeds"] and s["seeds"] < cfg["min_seeders"]:
            continue
        qr = QUALITY_RANK.get(s["quality"] or "", 0)
        # preferred quality first, then lower ones (best first), then higher ones
        qscore = 10 if qr == pref else (qr if qr < pref else qr - 5)
        sub = subs_score(it["name"]) if cfg.get("prefer_embedded_subtitles", True) else 0
        s["subs"] = sub
        # subtitles first (out-of-sync OpenSubtitles are worse than a lower resolution),
        # then quality, then instant/cached, then seeders
        good.append(((sub, qscore, s["cached"], math.log1p(s["seeds"]), -s["size"]), it, s))
    if not good:
        return None, cap
    good.sort(key=lambda x: x[0], reverse=True)
    return good[0], cap


def gb(x):
    return f"{x:.1f}".rstrip("0").rstrip(".")


def ensure_stremio(reconnect=False):
    """If Stremio isn't running, start it with Jarvis's player connection on. reconnect=True: if it's
    running WITHOUT the connection, restart it with it (fine when you're about to start watching)."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(HERE, "tools", "stremio_debug_start.ps1"), "-IfNotRunning"],
                           capture_output=True, timeout=40, creationflags=NO_WINDOW)
        if reconnect and r.returncode == 3:   # running, but not talking to Jarvis
            r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                os.path.join(HERE, "tools", "stremio_debug_start.ps1"), "-Force"],
                               capture_output=True, timeout=60, creationflags=NO_WINDOW)
        if b"Started" in r.stdout:
            time.sleep(4)  # let it load before sending it a link
            return True
    except Exception:
        pass
    return False


def open_link(url):
    ensure_stremio()
    os.startfile(url)


def pick_and_play(label, hours, kind="series"):
    cfg = settings()
    code, out = ps_streams("list")
    try:
        items = json.loads(out) if out else []
        if isinstance(items, dict):
            items = [items]
    except ValueError:
        items = []
    if not items:
        say(f"I opened {label}, but couldn't read the stream list, sir.", False)
    best, cap = pick(items, hours, cfg, kind)
    if best is None:
        say(f"No streams under {gb(cap)} gigabytes for {label}, sir. I've left the list open for you.", False)
    _, it, s = best
    code, out = ps_streams("click", it["i"], it.get("name"))
    if code != 0:
        say(f"I found a {gb(s['size'])} gigabyte stream for {label} but couldn't start it, sir.", False)
    q = (s["quality"] or "").replace("2160p", "4K")
    note = " It may not have built-in subtitles." if s.get("subs", 1) <= 0 and settings().get("prefer_embedded_subtitles", True) else ""
    say(f"Playing {label}" + (f", {q}" if q else "") + f", {gb(s['size'])} gigabytes." + note)


LIBRARY_JS = r"""
(async () => {
  const found = {};
  const links = {};
  const seen = new Set();
  const walk = (o, depth) => {
    if (!o || typeof o !== 'object' || depth > 6 || seen.has(o)) return;
    seen.add(o);
    const dl = o.deepLinks && (o.deepLinks.player || o.deepLinks.metaDetailsStreams) ? o.deepLinks : null;
    const owner = dl ? (typeof o._id === 'string' ? o : (o.libraryItem && o.libraryItem._id ? o.libraryItem : null)) : null;
    if (owner) links[owner._id] = {player: dl.player || null, streams: dl.metaDetailsStreams || null};
    if (typeof o._id === 'string' && typeof o.name === 'string' && o.state && typeof o.state === 'object') {
      const st = o.state;
      const prev = found[o._id];
      const when = Date.parse(st.lastWatched || o._mtime || 0) || 0;
      if (!prev || when > prev.when) found[o._id] = {id: o._id, name: o.name, type: o.type, when,
        video: st.video_id || null, offset: st.timeOffset || 0, duration: st.duration || 0, removed: !!o.removed};
    }
    for (const k in o) { try { walk(o[k], depth + 1); } catch (e) {} }
  };
  for (const name of ['continue_watching_preview', 'continue_watching', 'library', 'ctx']) {
    try { walk(await window.core.getState(name), 0); } catch (e) {}
  }
  for (const id in found) { if (links[id]) { found[id].player = links[id].player; found[id].streams = links[id].streams; } }
  return Object.values(found);
})()
"""


def library_items():
    """Shows/movies from Stremio's library with where you got to (needs the debug connection)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import stremio_player
    try:
        page = stremio_player.Page()
    except SystemExit:
        return None, None
    try:
        return page, page.ev(LIBRARY_JS) or []
    except Exception:
        return page, []


def resume(query):
    started = ensure_stremio(reconnect=True)
    page, items = None, None
    for _ in range(6 if started else 1):   # only wait if Stremio has only just started
        page, items = library_items()
        if page is not None:
            break
        time.sleep(2)
    if page is None:
        say("I can't see Stremio's library right now, sir. Say restart Stremio and try again.", False)
    q = query.lower().strip()
    if q in ("", "it", "that", "my show", "the show", "what i was watching", "watching", "my movie"):
        pool = [i for i in items if i.get("video") or i.get("offset")]
        best = max(pool, key=lambda i: i.get("when", 0)) if pool else None
    else:
        scored = [(difflib.SequenceMatcher(None, q, i["name"].lower()).ratio() + (0.3 if q in i["name"].lower() else 0), i)
                  for i in items]
        scored = [x for x in scored if x[0] >= 0.6]
        best = max(scored, key=lambda x: (x[0], x[1].get("when", 0)))[1] if scored else None
    if not best:
        say(f"I can't find {query} in your Stremio library, sir.", False)
    name, mid, kind = best["name"], best["id"], best.get("type") or "series"
    if best.get("player"):
        # same as the play button on Stremio's home screen: same episode, same stream, same spot
        link = best["player"]
        if link.startswith("stremio://"):
            link = "/" + link.split("://", 1)[1].lstrip("/")
        elif link.startswith("#"):
            link = link[1:]
        elif not link.startswith("/"):
            link = "/" + link
        try:
            page.ev("(()=>{window.location.hash=%s;return true})()" % json.dumps(link))
            vid = (best.get("video") or "").split(":")
            label = f"{name}, season {vid[1]} episode {vid[2]}" if len(vid) >= 3 else name
            mins = int((best.get("offset") or 0) / 60000)
            # make sure THIS video actually started (a saved stream can expire)
            from urllib.parse import unquote
            want = unquote(link.split("?")[0])
            end = time.time() + 15
            started = False
            while time.time() < end and not started:
                time.sleep(1.5)
                try:
                    here = page.ev("decodeURIComponent(location.hash)") or ""
                    if want in "/" + here.lstrip("#/") or want in here:
                        page.ev("window.__jarvis && (window.__jarvis.props = {})")   # forget the old video's position
                        time.sleep(1.0)
                        pos = page.props(timeout=2.0).get("time-pos")
                        started = isinstance(pos, (int, float)) and pos > 0
                except BaseException:
                    pass
            try:
                page.ws.close()
            except BaseException:
                pass
            if started:
                say(f"Resuming {label}" + (f" from {mins} minutes in." if mins else "."))
        except SystemExit:
            raise
        except Exception:
            pass
        # the saved stream didn't start: find a fresh one below
    video = best.get("video") or (mid if kind == "movie" else None)
    offset, duration = (best.get("offset") or 0) / 1000.0, (best.get("duration") or 0) / 1000.0
    try:
        full = get_json(f"{CINEMETA}/meta/{kind}/{mid}.json").get("meta", {})
    except Exception:
        full = {}
    hours = runtime_hours(full, kind) if full else (1.0 if kind == "series" else 2.0)
    if kind != "series":
        open_link(f"stremio:///detail/movie/{mid}/{mid}")
        label = name
    else:
        vids = [v for v in (full.get("videos") or []) if v.get("season")]
        vids.sort(key=lambda v: (v.get("season", 0), v.get("episode") or v.get("number") or 0))
        if not video and vids:
            video = vids[0]["id"]
        if duration and offset >= duration * 0.92 and vids:   # finished that one: next episode
            ids = [v.get("id") for v in vids]
            if video in ids and ids.index(video) + 1 < len(ids):
                video, offset = ids[ids.index(video) + 1], 0
        if not video:
            open_link(f"stremio:///detail/series/{mid}")
            say(f"Opened {name}.")
        parts = video.split(":")
        label = f"{name}, season {parts[1]} episode {parts[2]}" if len(parts) >= 3 else name
        open_link(f"stremio:///detail/series/{mid}/{video}")
    time.sleep(2.5)
    try:
        pick_and_play(label, hours, kind)
    except SystemExit as e:
        if e.code not in (0, None) or offset < 60:
            raise
    # Stremio normally resumes by itself; if it started from the beginning, jump to where you were
    import stremio_player
    end = time.time() + 30
    pos = None
    while time.time() < end:
        time.sleep(2)
        try:
            pos = stremio_player.Page().props(timeout=1.5).get("time-pos")
        except BaseException:
            pos = None
        if isinstance(pos, (int, float)) and pos > 0:
            break
    if isinstance(pos, (int, float)) and pos < offset - 30:
        try:
            stremio_player.Page().set_prop("time-pos", offset)
        except BaseException:
            pass
    mins = int(offset // 60)
    say(f"Resuming {label}" + (f" from {mins} minutes in." if mins else "."))


def main():
    a = sys.argv[1:]
    if a[:1] == ["--resume"]:
        resume(" ".join(a[1:]))
    def opt(name, conv=str):
        if name in a:
            i = a.index(name)
            v = a[i + 1] if i + 1 < len(a) else None
            del a[i:i + 2]
            return conv(v) if v is not None else None
        return None
    if "--pick" in a:
        pick_and_play("that", 1.0, "series")
    season, episode = opt("--season", int), opt("--episode", int)
    kind = opt("--type")
    open_only = "--open-only" in a
    a = [x for x in a if x != "--open-only"]
    query = " ".join(a).strip()
    if not query:
        say("Which show or movie, sir?", False)
    if season is not None:
        kind = "series"
    try:
        found = find_title(query, kind)
    except Exception as e:
        say(f"I couldn't search Stremio's catalog, sir. ({e.__class__.__name__})", False)
    if not found:
        say(f"I couldn't find {query} in Stremio, sir.", False)
    kind, meta = found
    name, mid = meta.get("name", query), meta["id"]
    try:
        full = get_json(f"{CINEMETA}/meta/{kind}/{mid}.json").get("meta", meta)
    except Exception:
        full = meta
    hours = runtime_hours(full, kind)

    if kind == "series":
        if season is None or open_only:
            open_link(f"stremio:///detail/series/{mid}")
            say(f"Opened {name}.")
        if episode is None:
            episode = 1
        vids = full.get("videos") or []
        ep = next((v for v in vids if v.get("season") == season and (v.get("episode") or v.get("number")) == episode), None)
        if vids and not ep:
            say(f"{name} doesn't have a season {season} episode {episode}, sir.", False)
        open_link(f"stremio:///detail/series/{mid}/{mid}:{season}:{episode}")
        label = f"{name}, season {season} episode {episode}"
    else:
        open_link(f"stremio:///detail/movie/{mid}/{mid}")
        label = name
        if open_only:
            say(f"Opened {name}.")
    time.sleep(2.5)
    pick_and_play(label, hours, kind)


if __name__ == "__main__":
    main()
