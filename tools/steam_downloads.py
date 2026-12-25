"""
What's Steam downloading, how far along, and how long is left?
Reads Steam's own app manifests (BytesDownloaded / BytesToDownload), samples twice to get
the speed, and prints one sentence for Jarvis. Exit 1 if Steam can't be found.
"""
import os
import re
import sys
import time
import winreg


def steam_root():
    for hive, key in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam")):
        try:
            with winreg.OpenKey(hive, key) as k:
                for name in ("SteamPath", "InstallPath"):
                    try:
                        return winreg.QueryValueEx(k, name)[0].replace("/", "\\")
                    except OSError:
                        pass
        except OSError:
            pass
    return None


def libraries(root):
    libs = [os.path.join(root, "steamapps")]
    vdf = os.path.join(root, "steamapps", "libraryfolders.vdf")
    try:
        for m in re.finditer(r'"path"\s+"(.+?)"', open(vdf, encoding="utf-8", errors="replace").read()):
            libs.append(os.path.join(m.group(1).replace("\\\\", "\\"), "steamapps"))
    except OSError:
        pass
    return list(dict.fromkeys(libs))


def snapshot(libs):
    out = {}
    for lib in libs:
        try:
            files = [f for f in os.listdir(lib) if f.startswith("appmanifest_") and f.endswith(".acf")]
        except OSError:
            continue
        for f in files:
            try:
                txt = open(os.path.join(lib, f), encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            def val(k):
                m = re.search(r'"%s"\s+"([^"]*)"' % k, txt)
                return m.group(1) if m else None
            todo, done = int(val("BytesToDownload") or 0), int(val("BytesDownloaded") or 0)
            flags = int(val("StateFlags") or 0)
            if todo > 0 and done < todo:
                out[val("appid")] = {"name": val("name") or f, "todo": todo, "done": done, "flags": flags}
    return out


def human_time(sec):
    sec = int(sec)
    h, r = divmod(sec, 3600)
    m = r // 60
    if h:
        return f"{h} hour{'s' if h > 1 else ''}" + (f" {m} minutes" if m else "")
    if m:
        return f"{m} minute{'s' if m > 1 else ''}"
    return "under a minute"


def from_steam_window():
    """Read the live numbers from Steam's Downloads page. Returns a sentence or None."""
    import subprocess
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(here, "steam_ui_text.ps1"), "-OpenDownloads"],
                           capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception:
        return None
    text = r.stdout.decode("utf-8", "replace")
    try:  # keep a copy for tuning
        with open(os.path.join(os.path.dirname(here), "cache", "steam_ui_text.txt"), "w", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass
    if "NO_STEAM_WINDOW" in text or not text.strip():
        return None
    flat = " | ".join(l.strip() for l in text.splitlines() if l.strip())
    rem = re.search(r"(\d+\s*(?:hours?|hrs?|h)\b(?:\s*\d+\s*(?:minutes?|mins?|m)\b)?|\d+\s*(?:minutes?|mins?|m)\b(?:\s*\d+\s*(?:seconds?|secs?|s)\b)?|"
                    r"\d+\s*(?:seconds?|secs?|s)\b|\d{1,2}:\d{2}(?::\d{2})?)\s*(?:remaining|left)", flat, re.I)
    pct = re.search(r"(\d{1,3}(?:\.\d)?)\s*%", flat)
    # a speed always has "/s" or "ps" (45.2 GB on its own is a size, not a speed)
    speed = re.search(r"(\d+(?:\.\d+)?)\s*(KB/s|MB/s|GB/s|Mbps|Kbps|Gbps)\b", flat, re.I)
    if not (rem or pct):
        return None
    def spoken_time(x):
        x = x.strip().lower()
        m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", x)
        if m:  # "01:17:31" -> "1 hour 17 minutes"
            h, mi, se = (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m.group(3) else (0, int(m.group(1)), int(m.group(2)))
            return human_time(h * 3600 + mi * 60 + se)
        x = re.sub(r"\bhrs?\b|\bh\b", "hours", x)
        x = re.sub(r"\bmins?\b|\bm\b", "minutes", x)
        x = re.sub(r"\bsecs?\b|\bs\b", "seconds", x)
        return re.sub(r"\b1 (hour|minute|second)s\b", r"1 \1", x)

    def spoken_speed(num, unit):
        n = float(num)
        u = unit.lower()
        if u in ("mbps", "kbps", "gbps"):
            return f"{n:g} {'megabits' if u == 'mbps' else 'kilobits' if u == 'kbps' else 'gigabits'} a second"
        word = {"kb": "kilobytes", "mb": "megabytes", "gb": "gigabytes"}.get(u.rstrip("/s"), unit)
        return f"{round(n) if n >= 10 else n:g} {word} a second"

    bits = []
    if pct:
        bits.append(f"{round(float(pct.group(1)))} percent done")
    if rem:
        bits.append(f"about {spoken_time(rem.group(1))} left")
    if speed:
        bits.append("at " + spoken_speed(speed.group(1), speed.group(2)))
    name = None
    try:  # name the game from Steam's own records, if exactly one big download is pending
        root = steam_root()
        pending = [x for x in snapshot(libraries(root)).values() if x["todo"] > 1e9] if root else []
        if len(pending) == 1:
            name = pending[0]["name"]
    except Exception:
        pass
    return (name or "Your download") + " is " + ", ".join(bits) + "."


def main():
    root = steam_root()
    if not root:
        print("I can't find Steam on this PC, sir.")
        sys.exit(1)
    live = from_steam_window()
    if live:
        print(live)
        return
    libs = libraries(root)
    a = snapshot(libs)
    if not a:
        print("Steam isn't downloading anything right now, sir.")
        return
    time.sleep(4)
    b = snapshot(libs)
    parts = []
    for appid, x in a.items():
        y = b.get(appid)
        if not y:
            parts.append(f"{x['name']} just finished")
            continue
        pct = 100 * y["done"] / y["todo"]
        gb_left = (y["todo"] - y["done"]) / 1e9
        rate = (y["done"] - x["done"]) / 4.0
        if rate > 50_000:
            parts.append(f"{y['name']} is {pct:.0f} percent done, about {human_time((y['todo'] - y['done']) / rate)} left "
                         f"at {rate * 8 / 1e6:.0f} megabits")
        else:
            parts.append(f"{y['name']} has {gb_left:.1f} gigabytes to go; I couldn't read its live speed from Steam")
    print("; ".join(parts[:3]) + ".")


if __name__ == "__main__":
    main()
