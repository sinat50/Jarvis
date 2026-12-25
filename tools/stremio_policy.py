"""
Make every Stremio launch open Jarvis's player connection (WebView2's local debugging port),
however Stremio is started: one per-app WebView2 setting for stremio-shell-ng.exe only.

  python tools/stremio_policy.py          set it (backs up the key first; does nothing if already set)
  python tools/stremio_policy.py --undo   put the key back exactly as it was

Key: HKCU\\Software\\Policies\\Microsoft\\Edge\\WebView2\\AdditionalBrowserArguments
Value: stremio-shell-ng.exe = --remote-debugging-port=9223 --remote-allow-origins=http://127.0.0.1:9223
(the port only accepts connections from this PC itself)
"""
import json
import os
import sys
import winreg

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY = r"Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments"
NAME = "stremio-shell-ng.exe"
ARGS = "--remote-debugging-port=9223 --remote-allow-origins=http://127.0.0.1:9223"
BACKUP = os.path.join(HERE, "cache", "stremio_policy_backup.json")


def current():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as k:
            return {"key_existed": True, "value": winreg.QueryValueEx(k, NAME)[0]}
    except FileNotFoundError:
        pass
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY).Close()
        return {"key_existed": True, "value": None}
    except FileNotFoundError:
        return {"key_existed": False, "value": None}


def set_it():
    now = current()
    if now["value"] == ARGS:
        print("Stremio's connection setting is already on.")
        return 0
    if not os.path.exists(BACKUP):   # remember how it was, once
        os.makedirs(os.path.dirname(BACKUP), exist_ok=True)
        with open(BACKUP, "w", encoding="utf-8") as f:
            json.dump(now, f)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, ARGS)
    print("Stremio will now always start with Jarvis's connection.")
    return 0


def undo():
    try:
        with open(BACKUP, encoding="utf-8") as f:
            was = json.load(f)
    except FileNotFoundError:
        print("No backup found; nothing to undo.")
        return 1
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as k:
        if was.get("value") is not None:
            winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, was["value"])
        else:
            try:
                winreg.DeleteValue(k, NAME)   # only the one value Jarvis added
            except FileNotFoundError:
                pass
    print("Stremio's connection setting is back the way it was.")
    return 0


if __name__ == "__main__":
    sys.exit(undo() if "--undo" in sys.argv else set_it())
