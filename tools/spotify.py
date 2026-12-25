"""
Spotify control for Jarvis (needs Spotify Premium).

  python tools/spotify.py login                    one-time sign-in (opens your browser)
  python tools/spotify.py play "bohemian rhapsody"  best match: song, or "song by artist"
  python tools/spotify.py play "daft punk" --type artist|album|playlist|track
  python tools/spotify.py liked [--shuffle]         your Liked Songs
  python tools/spotify.py queue "song name"
  python tools/spotify.py pause | resume | next | previous | now
  python tools/spotify.py volume 50
  python tools/spotify.py shuffle on|off

Prints one short sentence for Jarvis to say. Exit code 0 = done, 1 = failed.
"""
import json
import os
import random
import re
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(HERE, "spotify_config.json")
CACHE = os.path.join(HERE, ".spotify_token")
REDIRECT = "http://127.0.0.1:8888/callback"
SCOPES = ("user-read-playback-state user-modify-playback-state user-read-currently-playing "
          "user-library-read playlist-read-private playlist-read-collaborative")


def say(msg, ok=True):
    print(msg)
    sys.exit(0 if ok else 1)


def client(interactive=False):
    import spotipy
    from spotipy.oauth2 import SpotifyPKCE
    try:
        with open(CONFIG, encoding="utf-8-sig") as f:
            cid = json.load(f)["client_id"].strip()
    except Exception:
        say("Spotify isn't set up yet, sir. The client ID is missing.", False)
    auth = SpotifyPKCE(client_id=cid, redirect_uri=REDIRECT, scope=SCOPES,
                       cache_path=CACHE, open_browser=interactive)
    if not interactive and not auth.get_cached_token():
        say("Spotify isn't signed in yet, sir. Run the Spotify login once.", False)
    return spotipy.Spotify(auth_manager=auth, requests_timeout=10, retries=2)


WANT_DEVICE = None  # set by --device: a Spotify Connect device name (phone, TV app, speaker)


def ensure_device(sp):
    """Return a device id to play on, waking up the Spotify app on this PC if needed."""
    if WANT_DEVICE:
        want = norm(WANT_DEVICE)
        devs = sp.devices().get("devices", [])
        for d in devs:
            n = norm(d.get("name", ""))
            if want and (want in n or n in want or want == norm(d.get("type", ""))):
                return d["id"]
        print(f"NO_DEVICE: {', '.join(d.get('name', '') for d in devs) or 'none'}")
        sys.exit(3)
    def pick():
        devs = sp.devices().get("devices", [])
        active = [d for d in devs if d.get("is_active")]
        if active:
            return active[0]["id"]
        comp = [d for d in devs if d.get("type") == "Computer"]
        return (comp or devs or [{}])[0].get("id")
    dev = pick()
    if dev:
        return dev
    try:
        os.startfile("spotify:")  # open the desktop app
    except Exception:
        pass
    for _ in range(20):
        time.sleep(0.75)
        dev = pick()
        if dev:
            return dev
    say("I couldn't find Spotify running on any device, sir.", False)


def nice(name):
    """'Tennessee Whiskey - Live' / 'Song (2011 Remaster)' -> 'Tennessee Whiskey' for speech."""
    name = re.sub(r"\s+-\s+.*$", "", name)
    name = re.sub(r"\s*[\(\[][^\)\]]*(?:remaster|live|version|edit|mix|feat|ft\.|mono|stereo|deluxe)[^\)\]]*[\)\]]", "", name, flags=re.I)
    return name.strip() or name


def norm(s):
    return re.sub(r"[^a-z0-9 ]", "", s.lower()).strip()


def best_playlist(sp, query):
    q = norm(query)
    offset = 0
    mine = []
    while offset < 200:
        page = sp.current_user_playlists(limit=50, offset=offset)
        mine += page.get("items", [])
        if not page.get("next"):
            break
        offset += 50
    for p in mine:
        if p and norm(p["name"]) == q:
            return p
    for p in mine:
        if p and q in norm(p["name"]):
            return p
    res = sp.search(q=query, type="playlist", limit=5).get("playlists", {}).get("items", [])
    res = [p for p in res if p]
    return res[0] if res else None


def play(sp, query, kind=None):
    query = query.strip().strip("\"'")
    m = re.match(r"^(?:the )?(song|track|album|playlist|artist)\s+(.+)$", query, re.I)
    if m and not kind:
        kind, query = m.group(1).lower().replace("song", "track"), m.group(2)
    dev = ensure_device(sp)

    if kind == "playlist":
        p = best_playlist(sp, query)
        if not p:
            say(f"I couldn't find a playlist called {query}, sir.", False)
        sp.start_playback(device_id=dev, context_uri=p["uri"])
        say(f"Playing the playlist {p['name']}.")

    if kind == "album":
        q = query
        m2 = re.match(r"(.+?)\s+by\s+(.+)$", query, re.I)
        if m2:
            q = f"album:{m2.group(1)} artist:{m2.group(2)}"
        items = sp.search(q=q, type="album", limit=1)["albums"]["items"]
        if not items:
            say(f"I couldn't find the album {query}, sir.", False)
        a = items[0]
        sp.start_playback(device_id=dev, context_uri=a["uri"])
        say(f"Playing {nice(a['name'])} by {a['artists'][0]['name']}.")

    if kind == "artist":
        items = sp.search(q=query, type="artist", limit=1)["artists"]["items"]
        if not items:
            say(f"I couldn't find {query} on Spotify, sir.", False)
        a = items[0]
        sp.start_playback(device_id=dev, context_uri=a["uri"])
        say(f"Playing {a['name']}.")

    # track (default): "song by artist" or best match
    q = query
    m2 = re.match(r"(.+?)\s+by\s+(.+)$", query, re.I)
    if m2:
        q = f"track:{m2.group(1)} artist:{m2.group(2)}"
    items = sp.search(q=q, type="track", limit=5)["tracks"]["items"]
    if not items and m2:
        items = sp.search(q=query, type="track", limit=5)["tracks"]["items"]
    if not items:
        if kind is None:  # maybe it's an artist ("play some Daft Punk")
            arts = sp.search(q=query, type="artist", limit=1)["artists"]["items"]
            if arts:
                sp.start_playback(device_id=dev, context_uri=arts[0]["uri"])
                say(f"Playing {arts[0]['name']}.")
        say(f"I couldn't find {query} on Spotify, sir.", False)
    # if the query is exactly an artist's name, play the artist instead of one song
    if kind is None and not m2:
        arts = sp.search(q=query, type="artist", limit=1)["artists"]["items"]
        if arts and norm(arts[0]["name"]) == norm(query) and norm(items[0]["name"]) != norm(query):
            sp.start_playback(device_id=dev, context_uri=arts[0]["uri"])
            say(f"Playing {arts[0]['name']}.")
    t = items[0]
    sp.start_playback(device_id=dev, uris=[t["uri"]])
    say(f"Playing {nice(t['name'])} by {t['artists'][0]['name']}.")


def liked(sp, shuffle=False):
    dev = ensure_device(sp)
    uris, offset = [], 0
    while offset < 200:
        page = sp.current_user_saved_tracks(limit=50, offset=offset)
        uris += [i["track"]["uri"] for i in page.get("items", []) if i.get("track")]
        if not page.get("next"):
            break
        offset += 50
    if not uris:
        say("You don't have any liked songs, sir.", False)
    if shuffle:
        random.shuffle(uris)
    sp.start_playback(device_id=dev, uris=uris[:100])
    say("Playing your liked songs" + (" on shuffle." if shuffle else "."))


def main():
    args = sys.argv[1:]
    if not args:
        say(__doc__, False)
    cmd, rest = args[0].lower(), args[1:]
    if cmd == "login":
        sp = client(interactive=True)
        me = sp.me()
        say(f"Signed in to Spotify as {me.get('display_name') or me.get('id')}.")
    sp = client()
    global WANT_DEVICE
    if "--device" in rest:
        i = rest.index("--device")
        WANT_DEVICE = rest[i + 1] if i + 1 < len(rest) else None
        rest = rest[:i] + rest[i + 2:]
    kind = None
    if "--type" in rest:
        i = rest.index("--type")
        kind = rest[i + 1].lower() if i + 1 < len(rest) else None
        rest = rest[:i] + rest[i + 2:]
    arg = " ".join(rest).strip()
    try:
        if cmd == "play":
            if not arg:
                sp.start_playback(device_id=ensure_device(sp))
                say("Resuming.")
            play(sp, arg, kind)
        elif cmd == "liked":
            liked(sp, shuffle="--shuffle" in rest or "shuffle" in arg)
        elif cmd == "queue":
            items = sp.search(q=arg, type="track", limit=1)["tracks"]["items"]
            if not items:
                say(f"I couldn't find {arg}, sir.", False)
            sp.add_to_queue(items[0]["uri"], device_id=ensure_device(sp))
            say(f"Added {nice(items[0]['name'])} by {items[0]['artists'][0]['name']} to the queue.")
        elif cmd in ("pause", "stop"):
            sp.pause_playback()
            say("Paused.")
        elif cmd == "resume":
            sp.start_playback(device_id=ensure_device(sp))
            say("Resuming.")
        elif cmd == "next":
            sp.next_track()
            say("Skipping.")
        elif cmd == "previous":
            sp.previous_track()
            say("Going back.")
        elif cmd == "now":
            cur = sp.current_playback()
            if not cur or not cur.get("item"):
                say("Nothing's playing on Spotify, sir.")
            it = cur["item"]
            say(f"This is {nice(it['name'])} by {', '.join(a['name'] for a in it['artists'][:2])}.")
        elif cmd == "volume":
            n = max(0, min(100, int(re.sub(r"\D", "", arg) or 50)))
            sp.volume(n, device_id=ensure_device(sp))
            say(f"Spotify volume at {n}.")
        elif cmd == "shuffle":
            on = arg.lower() not in ("off", "false", "no")
            sp.shuffle(on, device_id=ensure_device(sp))
            say("Shuffle " + ("on." if on else "off."))
        else:
            say(f"Unknown Spotify command {cmd}.", False)
    except SystemExit:
        raise
    except Exception as e:
        msg = str(e)
        if "PREMIUM_REQUIRED" in msg or "Premium" in msg:
            say("Spotify says that needs Premium, sir.", False)
        if "NO_ACTIVE_DEVICE" in msg or "No active device" in msg:
            say("Spotify isn't open on any device, sir.", False)
        say(f"Spotify had a problem: {msg[:120]}", False)


if __name__ == "__main__":
    main()
