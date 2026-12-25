"""
Jarvis - hands-free voice front end for Claude Code on Windows.

Say "Hey Jarvis", wait for the beep, then speak your request.
Jarvis records until you stop talking, transcribes locally with Whisper,
hands the text to Claude Code, and reads the reply out loud.
"""
import os
import sys
import time
import collections
import json
import queue
import random
import re
import shutil
import logging
import subprocess
import threading
import winsound

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT_PATH = os.path.join(HERE, "jarvis.py")
LOG_PATH = os.path.join(HERE, "jarvis.log")


def _setup_gpu_libs() -> None:
    """Let the speech models find the NVIDIA CUDA/cuDNN libraries installed by pip."""
    base = os.path.join(sys.prefix, "Lib", "site-packages", "nvidia")
    if not os.path.isdir(base):
        return
    for pkg in os.listdir(base):
        for sub in ("bin", "lib"):
            d = os.path.join(base, pkg, sub)
            if os.path.isdir(d) and any(f.lower().endswith(".dll") for f in os.listdir(d)):
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
                try:
                    os.add_dll_directory(d)
                except (OSError, AttributeError):
                    pass


LIGHT_MODE = "--light" in sys.argv     # gaming: no graphics card at all (frees all video memory)
QUIET_START = "--quiet" in sys.argv    # don't announce "Jarvis online" (mode switches mid-game)


def _arg_value(name):
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


GAME_PID = int(_arg_value("--game-pid") or 0)   # program that put us in gaming mode by graphics-card load
if LIGHT_MODE:
    os.environ["ONNX_PROVIDER"] = "CPUExecutionProvider"   # Kokoro voice on the processor
else:
    _setup_gpu_libs()

import numpy as np  # noqa: E402
import sounddevice as sd  # noqa: E402
import pyttsx3  # noqa: E402
try:  # onnxruntime-gpu: load CUDA libraries up front so Kokoro can use the GPU
    import onnxruntime as _ort  # noqa: E402
    if hasattr(_ort, "preload_dlls") and not LIGHT_MODE:
        _ort.preload_dlls()
except Exception:
    pass
from openwakeword.model import Model  # noqa: E402
from faster_whisper import WhisperModel  # noqa: E402

# ---- settings you can tweak -------------------------------------------------
WAKE_THRESHOLD = 0.5        # higher = fewer false triggers, lower = more sensitive
ECHO_GUARD = True           # ignore "Hey Jarvis" when it comes out of this PC's own speakers/TV
ECHO_DEVICES = []            # outputs to listen to (filled in from config.json: TV, desk speakers, Jarvis's own voice)
AEC_ENABLED = True          # subtract what the PC is playing (TV, speakers, Jarvis) from the mic
AEC_NOISE_SUPPRESSION = True  # also clean up steady background noise
WAKE_FRAMES = 2             # how many 80 ms frames must sound like "Hey Jarvis"...
WAKE_WINDOW = 6             # ...within this many frames (~0.5 s); brief dips in between are fine
SILENCE_SECONDS = 1.2       # how long a pause ends your request
WAKE_STRONG = 0.9           # one frame this confident is enough on its own...
WAKE_STRONG_TV = 0.7        # ...or this confident while the TV is playing (it drowns you out a bit; the echo guard
                            #    still rejects "Hey Jarvis" coming from the TV itself)
WAKE_VOICE_MIN = 0.40       # an uncertain wake must be at least this close to a known voice (learn my voice)
ECHO_SPEECH_MARGIN = 1.8    # while the TV plays: your voice must be this much louder than the TV's leftover echo
MAX_REQUEST_SECONDS = 15    # hard cap on one request
WHISPER_DEVICE = "auto"     # "auto" = graphics card if it works, else processor; or "cpu"
WHISPER_MODEL_GPU = "large-v3-turbo"  # best model, used on the graphics card once downloaded
WHISPER_MODEL_GPU_BACKUP = "small.en"  # used on the graphics card until the best one is downloaded
WHISPER_MODEL = "small.en"  # model used on the processor (backup, and while gaming)
GAME_MODE_AUTO = True       # free the graphics card while a game is running
GAME_PROCESSES = []         # games Steam may not report, e.g. "SkyrimSE.exe" (config.json: games_outside_steam)
NOT_GAMES = {431960, 250820, 228980}  # Steam app ids that aren't games: Wallpaper Engine, SteamVR, redistributables
CALL_MUTE = True            # stop listening while a voice-call app is using the mic
CALL_APPS = ["discord"]     # programs whose mic use means you're in a call (e.g. add "zoom", "teams")
GPU_GAME_DETECT = True      # also treat anything that keeps the graphics card busy as a game
GPU_GAME_LOAD = 40          # percent of the graphics card...
GPU_GAME_SECONDS = 30       # ...held this long counts as a game
GPU_IDLE_LOAD = 10          # in gaming mode: below this...
GPU_IDLE_MINUTES = 5        # ...for this long means the program is done (even if left open)
GPU_IGNORE = ["dwm", "python", "pythonw", "Jarvis", "stremio-shell-ng", "stremio-runtime", "msedgewebview2",
              "msedge", "chrome", "firefox", "brave", "opera", "discord", "spotify", "steamwebhelper",
              "wallpaper32", "wallpaper64", "webwallpaper32", "explorer", "csrss", "vlc", "mpv",
              "obs64", "nvcontainer", "nvidia overlay", "searchhost", "shellexperiencehost",
              "startmenuexperiencehost", "textinputhost", "applicationframehost", "systemsettings"]
CLAUDE_TIMEOUT = 300        # seconds Claude may work on one request
MIC_DEVICE = None           # None = Windows default mic, or a device index/name
MIC_GAIN = 1.0              # boost for a quiet mic (1.0 = none); config.json: mic_gain
TTS_ENGINE = "kokoro"        # "kokoro" (local, natural) or "edge" (online Microsoft voice)
KOKORO_VOICE = "bm_george"   # British male: bm_george, bm_lewis, bm_daniel, bm_fable
KOKORO_SPEED = 0.95          # 1.0 = normal, lower = slower
VOICE = "en-GB-RyanNeural"  # edge voice (backup). Try "en-GB-ThomasNeural" or "en-GB-SoniaNeural"
VOICE_RATE = "-10%"          # speed, e.g. "-10%" slower, "+15%" faster
VOICE_PITCH = "-4Hz"         # lower = deeper
WAKE_REPLY = "Yes, sir?"     # what Jarvis says when he hears his name ("" = beep instead)
WAKE_REPLY_DELAY = 0.4       # seconds to pause before answering, so it feels natural
NO_PAUSE_COMMANDS = True     # "Hey Jarvis, pause my show" in one go: if you keep talking, he skips "Yes, sir?"
FOLLOWUP_WINDOW = 300       # seconds Jarvis remembers the conversation (follow-ups like "now close it")
ADDRESS_BY_VOICE = True     # "ma'am" instead of "sir" when the voice sounds like a woman's
SPEAKER_ID = True           # recognise who's talking (people taught with "learn my voice")
SPEAKER_MODEL = os.path.join(HERE, "models", "speaker_id.onnx")
VOICES_PATH = os.path.join(HERE, "voices.json")
SPEAKER_MATCH = 0.40        # voice similarity to count as a match (same person ~0.5-0.75, others <0.3)
FEMALE_PITCH_HZ = 175       # typical voices: men ~85-155 Hz, women ~165-255 Hz
WORKING_REPLY = "Right away, sir."
# Variety: one is picked at random each time (never the same twice in a row). "sir" becomes
# "ma'am" automatically. Empty list = always use the single phrase above.
WAKE_REPLIES = ["Yes, sir?", "Go ahead, sir.", "Listening, sir.", "At your service."]   # (one-word lines sound garbled)
WORKING_REPLIES = ["Right away, sir.", "On it, sir.", "One moment, sir.", "Certainly, sir.",
                   "Just a moment.", "Leave it with me.", "Very good, sir."]
NOT_CAUGHT_REPLIES = ["Sorry, I didn't catch that.", "I beg your pardon, sir?", "Sorry, sir, say that again?",
                      "I missed that, I'm afraid."]
THANKS_REPLIES = ["Of course, sir.", "My pleasure, sir.", "Any time, sir.", "Always a pleasure.",
                  "You're most welcome, sir."]
SMART_MODEL = "sonnet"      # used for questions that need real thinking
SITUATION_AWARENESS = True  # tell Claude what's playing, what's on screen, etc.
CLAUDE_MODEL = "haiku"      # fast model for anything the quick commands don't cover
# -----------------------------------------------------------------------------

# ---- your setup: config.json (copy config.example.json; setup.ps1 fills it in) ---
CONFIG_PATH = os.path.join(HERE, "config.json")


def _load_config() -> dict:
    try:
        with open(CONFIG_PATH, encoding="utf-8-sig") as fh:   # (tolerates Notepad's BOM)
            return json.load(fh)
    except FileNotFoundError:
        return {}
    except Exception as e:
        print(f"config.json couldn't be read ({e}); using defaults", file=sys.stderr)
        return {}


CONFIG = _load_config()
_dev = CONFIG.get("audio_devices", {})
TV_AUDIO = _dev.get("tv", "")                 # part of the TV's audio device name, e.g. "LG TV"
DESK_AUDIO = _dev.get("desk_speakers", "")    # part of the desk speakers' device name
MONITOR_AUDIO = _dev.get("monitor", "")       # part of the desk monitor's own speakers' name
HEADPHONES_AUDIO = _dev.get("headphones", "")
JARVIS_OUTPUT = _dev.get("jarvis_voice", "")  # where Jarvis's own voice plays ("" = the default output)
ECHO_DEVICES = [d for d in dict.fromkeys([TV_AUDIO, DESK_AUDIO, MONITOR_AUDIO, JARVIS_OUTPUT]) if d]
OWNER_NAME = CONFIG.get("owner", {}).get("name", "")
LOCATION = CONFIG.get("location", "")
GAME_PROCESSES = list(CONFIG.get("games_outside_steam", GAME_PROCESSES))
CALL_APPS = list(CONFIG.get("call_apps", CALL_APPS))
MIC_GAIN = float(CONFIG.get("mic_gain", MIC_GAIN))
KOKORO_VOICE = CONFIG.get("voice", {}).get("kokoro_voice", KOKORO_VOICE)
KOKORO_SPEED = float(CONFIG.get("voice", {}).get("speed", KOKORO_SPEED))
EXTRA_HOTWORDS = list(CONFIG.get("hotwords", []))   # names you use a lot (apps, games, places)
# Voices Jarvis doesn't know (once anyone has done "learn my voice"): "basic" = only simple local
# commands (volume, pause, timers...), nothing sent to Claude and no shutdown/sleep; "full" = anything.
UNKNOWN_VOICES = str(CONFIG.get("unknown_voices", "basic")).lower()

class State:
    paused = False
    in_call = None   # name of the call app using the mic, or None
    busy = 0         # how many Claude requests are being worked on
    title = "sir"    # how to address whoever is speaking
    speaker = None   # profile (from voices.json) of who's speaking, if recognised
    status = "Starting"
    icon = None  # set by the tray


STATE = State()


def set_status(status: str) -> None:
    STATE.status = status
    if STATE.icon is not None:
        try:
            STATE.icon.icon = make_icon_image(status)
            STATE.icon.title = f"Jarvis: {status}"
        except Exception:
            pass


RATE = 16000
CHUNK = 1280  # 80 ms, what openWakeWord expects

import logging.handlers  # noqa: E402
# The log holds what you've said to Jarvis: keep it bounded (5 MB, plus 2 older files).
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=5_000_000, backupCount=2, encoding="utf-8")],
)
log = logging.getLogger("jarvis")


def _speak_windows(text: str) -> None:
    import comtypes
    comtypes.CoInitialize()
    engine = pyttsx3.init()
    engine.say(text)
    engine.runAndWait()
    engine.stop()


def _play_mp3(path: str) -> None:
    import ctypes
    mci = ctypes.windll.winmm.mciSendStringW
    alias = f"jv{threading.get_ident()}"
    mci(f'open "{path}" type mpegvideo alias {alias}', None, 0, None)
    mci(f"play {alias} wait", None, 0, None)
    mci(f"close {alias}", None, 0, None)


_kokoro = None
_kokoro_lock = threading.Lock()


def get_kokoro():
    global _kokoro
    with _kokoro_lock:
        if _kokoro is None:
            from kokoro_onnx import Kokoro
            models = os.path.join(HERE, "models")
            _kokoro = Kokoro(os.path.join(models, "kokoro-v1.0.onnx"),
                             os.path.join(models, "voices-v1.0.bin"))
        return _kokoro


PRONUNCIATIONS_PATH = os.path.join(HERE, "pronunciations.json")
_pron = None


def pronounce(text: str) -> str:
    """Respell names the voice gets wrong (pronunciations.json: {"Siobhan": "Shivawn"})."""
    global _pron
    if _pron is None:
        try:
            with open(PRONUNCIATIONS_PATH, encoding="utf-8-sig") as fh:
                _pron = {k: v for k, v in json.load(fh).items() if k and v and not k.startswith("_")}
        except Exception:
            _pron = {}
    for word, say in _pron.items():
        text = re.sub(rf"\b{re.escape(word)}\b", say, text, flags=re.I)
    return text


def _synth_kokoro(text: str) -> str:
    import tempfile
    import wave
    text = pronounce(text)
    k = get_kokoro()
    with _kokoro_lock:  # one synthesis at a time
        samples, sr = k.create(text, voice=KOKORO_VOICE, speed=KOKORO_SPEED, lang="en-gb")
    pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
    fd, path = tempfile.mkstemp(suffix=".wav", prefix="jarvis_")
    os.close(fd)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return path


def _synth_edge(text: str) -> str:
    import asyncio
    import tempfile
    import edge_tts
    fd, path = tempfile.mkstemp(suffix=".mp3", prefix="jarvis_")
    os.close(fd)
    comm = edge_tts.Communicate(pronounce(text), VOICE, rate=VOICE_RATE, pitch=VOICE_PITCH)
    asyncio.run(comm.save(path))
    return path


def synth_to_file(text: str) -> str:
    """Render speech to a temp audio file (Kokoro first, Microsoft voice as backup)."""
    if TTS_ENGINE == "kokoro":
        try:
            return _synth_kokoro(text)
        except Exception as e:
            log.warning("Kokoro failed, using backup voice: %s", e)
    return _synth_edge(text)


_stop_flag = threading.Event()
_last_out = {"name": None, "warned": 0.0}
PREFS_PATH = os.path.join(HERE, "jarvis_prefs.json")


def load_prefs() -> dict:
    try:
        with open(PREFS_PATH, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return {}


def save_pref(key: str, value) -> None:
    d = load_prefs()
    d[key] = value
    try:
        with open(PREFS_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2)
    except Exception as e:
        log.warning("Couldn't save preference: %s", e)


if "jarvis_output" in load_prefs():
    JARVIS_OUTPUT = load_prefs()["jarvis_output"]
VOICE_GAIN = float(load_prefs().get("voice_gain", 1.8))   # how loud Jarvis's voice is (1 = as recorded)


def louder(data: np.ndarray) -> np.ndarray:
    """Boost Jarvis's voice by VOICE_GAIN with a soft limiter, so loud words round off instead of crackling."""
    if abs(VOICE_GAIN - 1.0) < 0.01:
        return data
    return (np.tanh(data * VOICE_GAIN) * 0.97).astype(np.float32)


def _com_init() -> None:
    try:
        import ctypes
        ctypes.windll.ole32.CoInitializeEx(None, 0)
    except Exception:
        pass


def jarvis_speaker():
    """Find Jarvis's own output (e.g. the desk monitor's speakers) fresh every time, so it comes back
    as soon as the monitor is on again. Returns a soundcard speaker or None (= default)."""
    if not JARVIS_OUTPUT:
        return None
    try:
        import soundcard as sc
        _com_init()
        spk = next((x for x in sc.all_speakers() if JARVIS_OUTPUT.lower() in x.name.lower()), None)
    except Exception as e:
        log.warning("Couldn't list speakers: %s", e)
        return None
    name = spk.name if spk else None
    if name != _last_out["name"]:
        if name:
            log.info("Jarvis voice plays on: %s", name)
        else:
            log.info("%r isn't available right now (monitor off?); using the default output", JARVIS_OUTPUT)
        _last_out["name"] = name
    return spk




def stop_playback() -> None:
    """Cut off whatever Jarvis is saying."""
    _stop_flag.set()
    try:
        sd.stop()
    except Exception:
        pass
    try:
        winsound.PlaySound(None, 0)
    except Exception:
        pass


_play_lock = threading.RLock()


def play_file(path: str) -> None:
    with _play_lock:  # one voice at a time (timers vs. answers)
        _stop_flag.clear()
        _play_file(path)


def _play_file(path: str) -> None:
    if path.lower().endswith(".wav"):
        spk = jarvis_speaker()
        if spk is not None:
            try:
                import wave
                with wave.open(path, "rb") as w:
                    sr = w.getframerate()
                    data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
                data = louder(data)
                step = sr // 10  # 100 ms pieces, so "Hey Jarvis" can cut him off
                # play() returns before the sound has finished, and closing the player stops it,
                # so end with a little silence to let the last word play out
                data = np.concatenate([data, np.zeros(int(sr * 0.35), dtype=np.float32)])
                with spk.player(samplerate=sr, channels=1, blocksize=step) as pl:
                    for i in range(0, len(data), step):
                        if _stop_flag.is_set():
                            break
                        pl.play(data[i:i + step])
                return
            except Exception as e:
                log.warning("Playback on %r failed, using default: %s", JARVIS_OUTPUT, e)
        winsound.PlaySound(path, winsound.SND_FILENAME)
    else:
        _play_mp3(path)


def _speak_neural(text: str) -> None:
    path = synth_to_file(text)
    try:
        play_file(path)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def cached_phrase(text: str):
    """Pre-render a short phrase so it plays instantly."""
    import hashlib
    voice_id = f"{TTS_ENGINE}|{KOKORO_VOICE}|{KOKORO_SPEED}" if TTS_ENGINE == "kokoro" \
        else f"edge|{VOICE}|{VOICE_RATE}|{VOICE_PITCH}"
    key = hashlib.md5(f"{text}|{voice_id}".encode()).hexdigest()[:10]
    folder = os.path.join(HERE, "cache")
    os.makedirs(folder, exist_ok=True)
    for ext in (".wav", ".mp3"):
        existing = os.path.join(folder, f"phrase_{key}{ext}")
        if os.path.exists(existing):
            return existing
    tmp = synth_to_file(text)
    path = os.path.join(folder, f"phrase_{key}{os.path.splitext(tmp)[1]}")
    os.replace(tmp, path)
    return path


_last_pick = {}


def vary(options, key=None):
    """A random choice, never the same as last time for this list."""
    key = key or id(options)
    choices = [o for o in options if o != _last_pick.get(key)] or list(options)
    pick = random.choice(choices)
    _last_pick[key] = pick
    return pick


def prepare_phrases(texts, what):
    """Pre-render each phrase (sir and ma'am versions) so it plays instantly: {title: [(text, path)]}."""
    out = {"sir": [], "ma'am": []}
    keep = STATE.title
    for text in texts:
        for title in out:
            STATE.title = title
            try:
                t = address(text)
                out[title].append((t, cached_phrase(t)))
            except Exception as e:
                log.warning("Could not prepare %s %r: %s", what, text, e)
    STATE.title = keep
    return out if out["sir"] else None


def pick_phrase(phrases):
    if not phrases:
        return None
    options = phrases.get(STATE.title) or phrases["sir"]
    text, path = vary(options, key=("phrase", id(phrases), STATE.title))
    log.info("Said: %s", text)
    return path


def acknowledge(phrase_path) -> None:
    if phrase_path:
        try:
            play_file(phrase_path)
            return
        except Exception as e:
            log.warning("Could not play wake reply: %s", e)
    winsound.Beep(880, 120)


def address(text: str) -> str:
    """Swap 'sir' for 'ma'am' when a woman is speaking."""
    if STATE.title == "sir" or not text:
        return text
    return re.sub(r"\b([Ss])ir\b", lambda m: "Ma'am" if m.group(1) == "S" else "ma'am", text)


def voice_pitch(audio) -> float:
    """Median speaking pitch (Hz) of 16 kHz audio, 0 if there's no clear voice."""
    x = np.asarray(audio, dtype=np.float32)
    n, hop = 640, 320                       # 40 ms frames
    if x.size < n * 4:
        return 0.0
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::hop]
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    loud = frames[rms > max(rms.max() * 0.3, 200)]
    lo, hi = RATE // 350, RATE // 70        # 70-350 Hz
    f0s = []
    win = np.hanning(n).astype(np.float32)
    for f in loud:
        f = (f - f.mean()) * win
        spec = np.fft.rfft(f, 2 * n)
        r = np.fft.irfft(np.abs(spec) ** 2)[:n]
        if r[0] <= 0:
            continue
        r = r / r[0]
        seg = r[lo:hi]
        best = float(seg.max())
        if best < 0.45:
            continue
        # first strong peak, so a lower octave isn't picked by mistake
        for i in range(1, len(seg) - 1):
            if seg[i] >= 0.85 * best and seg[i] >= seg[i - 1] and seg[i] >= seg[i + 1]:
                f0s.append(RATE / (lo + i))
                break
    return float(np.median(f0s)) if len(f0s) >= 4 else 0.0


_MEL = None


def _mel_banks():
    global _MEL
    if _MEL is None:
        n_fft, nbins, lo, hi = 512, 80, 20.0, 8000.0
        mel = lambda f: 1127.0 * np.log(1.0 + f / 700.0)
        mlo, mhi = mel(lo), mel(hi)
        delta = (mhi - mlo) / (nbins + 1)
        m = mel(np.arange(n_fft // 2) * RATE / n_fft)
        banks = np.zeros((nbins, n_fft // 2), dtype=np.float32)
        for b in range(nbins):
            left, center, right = mlo + b * delta, mlo + (b + 1) * delta, mlo + (b + 2) * delta
            banks[b] = np.maximum(0.0, np.minimum((m - left) / (center - left), (right - m) / (right - center)))
        _MEL = banks
    return _MEL


def fbank(samples):
    """Kaldi-style 80-band log mel filterbank (what the voice-ID model expects)."""
    x = np.asarray(samples, dtype=np.float32)
    n, shift = 400, 160
    if x.size < n:
        return np.zeros((0, 80), dtype=np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::shift].astype(np.float32)
    frames = frames - frames.mean(axis=1, keepdims=True)
    pre = frames.copy()
    pre[:, 1:] -= 0.97 * frames[:, :-1]
    pre[:, 0] -= 0.97 * frames[:, 0]
    win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n) / (n - 1))) ** 0.85
    spec = np.abs(np.fft.rfft(pre * win, 512)) ** 2
    return np.log(np.maximum(spec[:, :256] @ _mel_banks().T, np.finfo(np.float32).eps)).astype(np.float32)


_spk_sess = None
_voices = None
_voices_lock = threading.Lock()


def voice_embedding(audio):
    """A 256-number 'voiceprint' of 16 kHz audio (WeSpeaker ResNet34), or None if too short."""
    global _spk_sess
    x = np.asarray(audio, dtype=np.float32)
    if x.size < RATE or not os.path.exists(SPEAKER_MODEL):
        return None
    if _spk_sess is None:
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.log_severity_level = 3
        _spk_sess = ort.InferenceSession(SPEAKER_MODEL, opts, providers=["CPUExecutionProvider"])
    f = fbank(x)
    f = f - f.mean(axis=0, keepdims=True)
    e = _spk_sess.run(None, {"feats": f[None]})[0][0]
    n = float(np.linalg.norm(e))
    return e / n if n else None


def load_voices():
    global _voices
    if _voices is None:
        try:
            with open(VOICES_PATH, encoding="utf-8") as fh:
                _voices = json.load(fh)
        except Exception:
            _voices = {"people": []}
    return _voices


def save_voices():
    tmp = VOICES_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(load_voices(), fh)
    os.replace(tmp, VOICES_PATH)


def owner_name():
    return next((p["name"] for p in load_voices()["people"] if p.get("owner")), None)


def _centroid(person):
    m = np.mean(np.array(person["embeddings"], dtype=np.float32), axis=0)
    return m / (np.linalg.norm(m) or 1.0)


def identify_voice(audio, learn=False):
    """(profile, score) of the best-matching known voice; profile is None below SPEAKER_MATCH.
    learn=True: if very sure, add this sample to the profile (only for real requests)."""
    people = load_voices()["people"]
    if not SPEAKER_ID or not people:
        return None, 0.0
    e = voice_embedding(audio)
    if e is None:
        return None, 0.0
    best, score = None, -1.0
    for person in people:
        sim = float(_centroid(person) @ e)
        if sim > score:
            best, score = person, sim
    if learn and score >= 0.55 and audio.size >= RATE * 2:   # very sure: keep the profile up to date
        with _voices_lock:
            best["embeddings"] = (best["embeddings"] + [np.round(e, 4).tolist()])[-40:]
            try:
                save_voices()
            except Exception as ex:
                log.warning("Couldn't save voices: %s", ex)
    return (best if score >= SPEAKER_MATCH else None), score


_last_title = ("sir", 0.0)   # who spoke last, and when


def set_title_from_voice(audio, label):
    """'Hey Jarvis' alone is too short to judge (people raise their pitch calling out), so the
    "Yes, sir/ma'am?" uses whoever spoke in the last few minutes; the full request decides the rest."""
    global _last_title
    if not ADDRESS_BY_VOICE:
        return
    try:
        person, score = identify_voice(audio, learn=(label == "request"))
        if person:
            STATE.speaker, STATE.title = person, person.get("title", "sir")
            _last_title = (STATE.title, time.time())
            log.info("Voice (%s): %s (%.2f)", label, person["name"], score)
            return
        STATE.speaker = None
        if score:
            log.info("Voice (%s): not recognised (best match %.2f)", label, score)
        if label == "wake word":
            title, when = _last_title
            STATE.title = title if time.time() - when < 300 else "sir"
            return
        hz = voice_pitch(audio)
        if hz:
            STATE.title = "ma'am" if hz >= FEMALE_PITCH_HZ else "sir"
            _last_title = (STATE.title, time.time())
        log.info("Voice pitch: %.0f Hz -> %s", hz, STATE.title)
    except Exception as e:
        log.warning("Pitch check failed: %s", e)


def speak(text: str) -> None:
    text = address((text or "").strip())
    if not text:
        return
    try:
        _speak_neural(text)
        return
    except Exception as e:  # offline or package missing: fall back
        log.warning("Neural voice failed, using Windows voice: %s", e)
    try:
        _speak_windows(text)
    except Exception as e:  # never let TTS kill the listener
        log.warning("TTS failed: %s", e)


def find_claude() -> str:
    path = shutil.which("claude")
    if path:
        return path
    candidates = [
        os.path.expanduser(r"~\.local\bin\claude.exe"),
        os.path.expandvars(r"%APPDATA%\npm\claude.cmd"),
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    raise FileNotFoundError("Claude Code ('claude') was not found. Run setup.ps1 again.")


class EchoCanceller:
    """WebRTC echo cancellation (via the livekit package): the sound the PC is playing,
    captured by the echo guard's loopback listeners, is the reference; the mic gets that
    sound subtracted out, so the TV and Jarvis's own voice barely reach the wake word
    and speech recognition."""
    FRAME = 160  # 10 ms at 16 kHz

    def __init__(self):
        import livekit.rtc as rtc
        self.rtc = rtc
        self.apm = rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=AEC_NOISE_SUPPRESSION,
                                             high_pass_filter=True, auto_gain_control=False)
        self.apm.set_stream_delay_ms(50)  # starting guess; WebRTC finds the real delay itself
        self.refs = {}  # device -> deque of reference samples
        self.lock = threading.Lock()
        self.errors = 0
        self.last_ref_rms = 0.0   # loudness of what the PC played during the last mic chunk
        self.erle = collections.deque(maxlen=3000)   # dB of TV removed, per chunk (TV on, you quiet)

    def feed(self, device: str, pcm: np.ndarray) -> None:
        with self.lock:
            buf = self.refs.setdefault(device, collections.deque())
            buf.extend(pcm.tolist())
            while len(buf) > RATE:  # (safety net; _pull keeps it far smaller)
                for _ in range(len(buf) - RATE // 5):
                    buf.popleft()

    def _pull(self) -> np.ndarray:
        out = np.zeros(self.FRAME, dtype=np.float32)
        with self.lock:
            for buf in self.refs.values():
                # The TV's clock and the mic's clock drift apart, so this buffer slowly grows. Left alone it
                # drifts out of the range the echo canceller can track (it stopped cancelling after ~1 h).
                # Keep it near one block (80 ms) by skipping a few samples at a time: too small to hear,
                # small enough for the canceller to follow.
                excess = len(buf) - (CHUNK + self.FRAME)
                for _ in range(min(max(excess, 0), 8)):
                    buf.popleft()
                n = min(self.FRAME, len(buf))
                if n:
                    out[:n] += np.fromiter((buf.popleft() for _ in range(n)), dtype=np.float32, count=n)
        return np.clip(out, -32768, 32767).astype(np.int16)

    def process(self, mic: np.ndarray) -> np.ndarray:
        if self.errors > 20:
            return mic
        out = np.empty_like(mic)
        sumsq, count = 0.0, 0
        try:
            for i in range(0, len(mic) - self.FRAME + 1, self.FRAME):
                pulled = self._pull()
                f = pulled.astype(np.float32)
                sumsq += float(np.dot(f, f))
                count += len(f)
                ref = self.rtc.AudioFrame(pulled.tobytes(), RATE, 1, self.FRAME)
                self.apm.process_reverse_stream(ref)
                near = self.rtc.AudioFrame(mic[i:i + self.FRAME].tobytes(), RATE, 1, self.FRAME)
                self.apm.process_stream(near)
                out[i:i + self.FRAME] = np.frombuffer(near.data, dtype=np.int16)
            self.last_ref_rms = (sumsq / count) ** 0.5 if count else 0.0
            if self.last_ref_rms > 500 and STATE.status == "Listening":
                rin = float(np.sqrt(np.mean(mic.astype(np.float32) ** 2)))
                rout = float(np.sqrt(np.mean(out.astype(np.float32) ** 2)))
                if rin > 30:
                    self.erle.append(20 * np.log10(rin / max(rout, 1.0)))
            return out

        except Exception as e:
            self.errors += 1
            if self.errors in (1, 21):
                log.warning("Echo cancellation error%s: %s", " (turning it off)" if self.errors > 20 else "", e)
            return mic


    def report(self, log_it: bool = True) -> None:
        """How well the TV is being cancelled (dB removed). If it has collapsed, start the canceller afresh."""
        if len(self.erle) >= 100:
            v = np.array(self.erle)
            med = float(np.median(v))
            if log_it:
                log.info("Echo cancelling: TV turned down by %.0f dB on average (%.0f-%.0f dB, %d s of TV)",
                         med, float(np.percentile(v, 10)), float(np.percentile(v, 90)), len(v) * CHUNK // RATE)
            if med < 12:
                log.info("Echo cancelling has slipped (%.0f dB): restarting it", med)
                with self.lock:
                    self.apm = self.rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=AEC_NOISE_SUPPRESSION,
                                                              high_pass_filter=True, auto_gain_control=False)
                    self.apm.set_stream_delay_ms(50)
                    for buf in self.refs.values():
                        buf.clear()
        self.erle.clear()

AEC = None


def start_aec():
    global AEC
    if not AEC_ENABLED or AEC is not None:
        return
    try:
        import livekit.rtc  # noqa: F401
    except ImportError:
        log.info("Installing livekit for echo cancellation")
        subprocess.run([sys.executable, "-m", "pip", "install", "livekit"], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        AEC = EchoCanceller()
        log.info("Echo cancellation on")
    except Exception as e:
        log.warning("Echo cancellation unavailable: %s", e)


class EchoGuard:
    """Listens to what this PC is playing (WASAPI loopback) on the TV and speakers and
    runs the same wake-word model on it. If "Hey Jarvis" was just in the PC's own
    sound, a wake word heard by the mic at the same moment came from the TV, not you."""

    def __init__(self, devices):
        self.last_hit = 0.0
        self.last_source = ""
        self.running = []
        for name in devices:
            threading.Thread(target=self._watch, args=(name,), daemon=True).start()

    def recent(self, window: float = 2.5) -> bool:
        return time.time() - self.last_hit < window

    def _watch(self, name: str):
        import ctypes
        try:
            ctypes.windll.ole32.CoInitializeEx(None, 0)
        except Exception:
            pass
        while True:
            try:
                import soundcard as sc
                spk = next((x for x in sc.all_speakers() if name.lower() in x.name.lower()), None)
                if spk is None:
                    time.sleep(30)
                    continue
                mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
                model = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
                log.info("Echo guard listening to: %s", spk.name)
                self.running.append(spk.name)
                run = 0
                with mic.recorder(samplerate=RATE, channels=1, blocksize=CHUNK) as rec:
                    while True:
                        data = rec.record(numframes=CHUNK)
                        mono = data.mean(axis=1) if data.ndim > 1 else data
                        pcm = (np.clip(mono, -1, 1) * 32767).astype(np.int16)
                        if pcm.size != CHUNK:
                            pcm = np.resize(pcm, CHUNK)
                        if AEC is not None:
                            AEC.feed(spk.name, pcm)
                        score = max(model.predict(pcm).values())
                        run = run + 1 if score >= WAKE_THRESHOLD * 0.8 else 0
                        if run >= 2:
                            self.last_hit = time.time()
                            self.last_source = spk.name
            except Exception as e:
                log.warning("Echo guard on %s stopped (%s); retrying in 30s", name, e)
                if name in self.running:
                    self.running.remove(name)
                time.sleep(30)


ECHO = None


class Listener:
    current = None   # the open mic stream (closed if Jarvis's main loop restarts)

    def __init__(self):
        if Listener.current is not None:
            try:
                Listener.current.stream.close()
            except Exception:
                pass
        Listener.current = self
        self.q: "queue.Queue[np.ndarray]" = queue.Queue()
        self.stream = sd.InputStream(
            samplerate=RATE, channels=1, dtype="int16",
            blocksize=CHUNK, device=MIC_DEVICE, callback=self._cb,
        )

    def _cb(self, indata, frames, t, status):
        x = indata[:, 0].copy()
        ref = 0.0
        if AEC is not None:   # cancel the TV first, on the mic's own undistorted signal...
            x = AEC.process(x)
            ref = AEC.last_ref_rms
        if MIC_GAIN != 1.0:   # ...then boost what's left (you)
            x = np.clip(x.astype(np.float32) * MIC_GAIN, -32768, 32767).astype(np.int16)
        self.q.put((x, ref))

    def start(self):
        self.stream.start()

    def flush(self):
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

    last_ref = 0.0                                   # what the PC was playing (loudness) for the last chunk
    couplings = collections.deque(maxlen=400)       # how much TV gets through the echo canceller
    recording = False

    def read(self) -> np.ndarray:
        try:
            x, self.last_ref = self.q.get(timeout=5)
        except queue.Empty:
            log.warning("Microphone went quiet: restarting it")
            try:
                self.stream.stop()
                self.stream.start()
                x, self.last_ref = self.q.get(timeout=5)
            except Exception:
                raise RuntimeError("the microphone stopped sending sound (unplugged or changed?)")
        if not self.recording and self.last_ref > 300 and STATE.status == "Listening":   # learn the TV's leftover echo while you're not talking to him
            level = float(np.sqrt(np.mean(x.astype(np.float32) ** 2)))
            self.couplings.append(level / self.last_ref)
        return x

    def echo_level(self) -> float:
        """Expected leftover TV loudness in the mic for the last chunk (0 if nothing's playing)."""
        if self.last_ref <= 300 or len(self.couplings) < 50:
            return 0.0
        # 40th percentile: room chatter mixed into the learning shouldn't make him think the TV is louder
        return float(np.percentile(self.couplings, 40)) * self.last_ref


_vad = None


def get_vad():
    """openWakeWord ships Silero VAD; much better than loudness at telling voice from music."""
    global _vad
    if _vad is None:
        try:
            from openwakeword.vad import VAD
            _vad = VAD()
        except Exception as e:
            log.warning("Silero VAD unavailable, using loudness only: %s", e)
            _vad = False
    return _vad


def is_speech(chunk: np.ndarray, level: float, threshold: float) -> bool:
    vad = get_vad()
    if vad:
        try:
            return float(vad.predict(chunk, frame_size=640)) > 0.5
        except Exception:
            pass
    return level > threshold












def keeps_talking(listener: Listener, seconds: float = 0.6):
    """Right after "Hey Jarvis": did you carry straight on ("Hey Jarvis, pause my show")?
    Returns the audio so far if you did (so nothing is lost), else None."""
    vad = get_vad()
    if not vad:
        return None
    vad.reset_states()
    frames, speech = [], 0
    for i in range(max(1, int(seconds * RATE / CHUNK))):
        chunk = listener.read()
        frames.append(chunk)
        if i == 0:
            continue   # may still be the end of "Jarvis"
        level = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
        echo = listener.echo_level()
        if float(vad.predict(chunk, frame_size=640)) > 0.5 and not (echo and level < ECHO_SPEECH_MARGIN * echo):
            speech += 1
    return frames if speech >= 2 else None


def record_request(listener: Listener, noise_floor: float, lead=None) -> np.ndarray:
    """Record after the wake word until the speaker goes quiet. lead: audio already heard
    (you started talking straight after "Hey Jarvis")."""
    frames = list(lead or [])
    started = bool(lead)
    quiet_chunks = 0
    peak = 0.0
    chunk_s = CHUNK / RATE
    threshold = max(noise_floor * 1.6, 100.0)
    vad = get_vad()
    if vad:
        vad.reset_states()
    start = time.time()
    gated = 0
    listener.recording = True
    while time.time() - start < MAX_REQUEST_SECONDS:
        chunk = listener.read()
        frames.append(chunk)
        level = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
        peak = max(peak, level)
        speech = is_speech(chunk, level, threshold)
        echo = listener.echo_level() if hasattr(listener, "echo_level") else 0.0
        if speech and echo and level < ECHO_SPEECH_MARGIN * echo:
            speech = False   # that's the TV's dialogue, not you
            gated += 1
        if speech:
            started = True
            quiet_chunks = 0
        elif started:
            quiet_chunks += 1
            if quiet_chunks * chunk_s >= SILENCE_SECONDS:
                break
        elif time.time() - start > 6:  # nobody spoke after the beep
            break
    listener.recording = False
    log.info("Recorded %.1fs (noise %.0f, threshold %.0f, peak %.0f, speech=%s%s)",
             time.time() - start, noise_floor, threshold, peak, started,
             f", ignored {gated} TV chunks" if gated else "")
    if not started:
        # nobody spoke after "Yes, sir?" - probably a false wake from the TV or a
        # conversation, so don't transcribe the background noise.
        return np.array([], dtype=np.int16)
    return np.concatenate(frames) if frames else np.array([], dtype=np.int16)


# ---- timers and reminders ----------------------------------------------------
import datetime as _dt  # noqa: E402

TIMERS_PATH = os.path.join(HERE, "timers.json")
REMINDER_INBOX = os.path.join(HERE, "reminders_inbox")  # Claude drops new reminders here
_timers_lock = threading.Lock()
_timers = []  # [{"id", "due", "kind": "timer"|"reminder", "label", "length"}]

NUM_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "forty five": 45, "fifty": 50, "sixty": 60, "ninety": 90,
    "a couple": 2, "a couple of": 2, "couple": 2, "a few": 3, "few": 3,
}
_NUM = r"(\d+(?:\.\d+)?|" + "|".join(sorted((re.escape(k) for k in NUM_WORDS), key=len, reverse=True)) + r")"
_UNIT = r"(seconds?|secs?|minutes?|mins?|hours?|hrs?)"


def _num(word: str) -> float:
    word = word.strip()
    return float(word) if re.fullmatch(r"\d+(?:\.\d+)?", word) else float(NUM_WORDS.get(word, 0))


_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_ONES = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}


def _compound_numbers(t: str) -> str:
    """'twenty five' / 'twenty-five' -> '25' (so it isn't read as 'five')."""
    return re.sub(r"\b(" + "|".join(_TENS) + r")[\s-]+(" + "|".join(_ONES) + r")\b",
                  lambda m: str(_TENS[m.group(1)] + _ONES[m.group(2)]), t)


def parse_duration(t: str):
    """'10 minutes', 'an hour and a half', '1 hour 20 minutes', 'half an hour' -> seconds."""
    t = _compound_numbers(t)
    total = 0.0
    if re.search(r"\bhalf an? hour\b", t):
        total += 1800
        t = re.sub(r"\bhalf an? hour\b", " ", t)
    for m in re.finditer(_NUM + r"(?:\s+and\s+a\s+half)?\s+" + _UNIT, t):
        n = _num(m.group(1))
        if "and a half" in m.group(0):
            n += 0.5
        unit = m.group(2)
        total += n * (3600 if unit.startswith(("h",)) else 60 if unit.startswith("m") else 1)
    if re.search(r"\band a half\b", t) and total and not re.search(r"and a half\s+" + _UNIT, t):
        total += 1800 if re.search(r"hour", t) else 30
    return int(total) if total > 0 else None


def parse_clock(t: str):
    """'at 7', 'at 7:30 pm', 'at noon', 'tomorrow at 9' -> datetime of the next such time."""
    now = _dt.datetime.now()
    tomorrow = "tomorrow" in t
    if re.search(r"\bat (?:12 )?noon\b", t):
        h, mnt, ampm = 12, 0, "pm"
    elif re.search(r"\bat midnight\b", t):
        h, mnt, ampm = 0, 0, "am"
    else:
        m = re.search(r"\bat (\d{1,2})(?:[:. ](\d{2}))?\s*(a\.?m\.?|p\.?m\.?|in the morning|in the evening|tonight)?", t)
        if not m:
            return None
        h, mnt = int(m.group(1)), int(m.group(2) or 0)
        ampm = (m.group(3) or "").replace(".", "")
        if "morning" in ampm:
            ampm = "am"
        elif "evening" in ampm or "tonight" in ampm:
            ampm = "pm"
        if h > 23 or mnt > 59:
            return None
    if ampm == "pm" and h < 12:
        h += 12
    if ampm == "am" and h == 12:
        h = 0
    when = now.replace(hour=h % 24, minute=mnt, second=0, microsecond=0)
    if tomorrow:
        when += _dt.timedelta(days=1)
    elif not ampm and h <= 12:
        # no am/pm: the next time the clock shows that
        while when <= now:
            when += _dt.timedelta(hours=12)
    while when <= now:
        when += _dt.timedelta(days=1)
    return when


def say_length(seconds: int, adjective: bool = False) -> str:
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    parts = []
    pl = (lambda n: "") if adjective else (lambda n: "s" if n != 1 else "")
    if h:
        parts.append(f"{h} hour" + pl(h))
    if m:
        parts.append(f"{m} minute" + pl(m))
    if s and not h:
        parts.append(f"{s} second" + pl(s))
    return " and ".join(parts) or "0 seconds"


def say_clock(when) -> str:
    day = "" if when.date() == _dt.date.today() else " tomorrow" if when.date() == _dt.date.today() + _dt.timedelta(days=1) else when.strftime(" on %A")
    return when.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ") + day


def _save_timers():
    try:
        with open(TIMERS_PATH, "w", encoding="utf-8") as f:
            json.dump(_timers, f, indent=1)
    except Exception as e:
        log.warning("Could not save timers: %s", e)


def add_timer(kind: str, due: float, label: str = "", length: int = 0) -> dict:
    item = {"id": f"{int(time.time()*1000)}", "due": due, "kind": kind, "label": label, "length": length}
    with _timers_lock:
        _timers.append(item)
        _timers.sort(key=lambda x: x["due"])
        _save_timers()
    log.info("Added %s: %s", kind, item)
    return item


def _announce(item: dict) -> None:
    if item["kind"] == "timer":
        name = f"{say_length(item['length'], adjective=True)} timer" if item.get("length") else "timer"
        if item.get("label"):
            name = f"{item['label']} timer"
        line = f"Sir, your {name} is done."
        speak(line)
        time.sleep(3)
        speak(line)
    else:
        speak(f"Sir, a reminder: {item['label']}." if item.get("label") else "Sir, you asked me to remind you.")


def _check_inbox() -> None:
    if not os.path.isdir(REMINDER_INBOX):
        os.makedirs(REMINDER_INBOX, exist_ok=True)
        return
    for name in os.listdir(REMINDER_INBOX):
        path = os.path.join(REMINDER_INBOX, name)
        try:
            age = time.time() - os.path.getmtime(path)
        except OSError:
            continue
        if age < 1.5:
            continue   # Claude may still be writing it
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            due = _dt.datetime.fromisoformat(str(data["due"])).timestamp()
            add_timer("timer" if data.get("kind") == "timer" else "reminder", due, str(data.get("message", "")),
                      int(data.get("length", 0)))
        except Exception as e:
            if age < 30:
                continue   # try again shortly
            log.warning("Bad reminder file %s: %s", name, e)
            speak("Sorry, sir, I couldn't read a reminder Claude set. Please ask me again.")
        try:
            os.remove(path)  # Jarvis's own inbox file, already copied into timers.json
        except OSError:
            pass


_timer_thread = None


def timer_loop() -> None:
    global _timers
    try:
        with open(TIMERS_PATH, encoding="utf-8") as f:
            _timers = json.load(f)
    except Exception:
        _timers = []
    missed = [t for t in _timers if t["due"] < time.time() - 60]
    tick = 0
    while True:
        if missed:
            for t in missed:
                speak(f"Sir, while I was offline I missed a {t['kind']}" + (f": {t['label']}." if t.get("label") else "."))
            with _timers_lock:
                _timers = [t for t in _timers if t not in missed]
                _save_timers()
            missed = []
        due_now = []
        with _timers_lock:
            for t in list(_timers):
                if t["due"] <= time.time():
                    due_now.append(t)
                    _timers.remove(t)
            if due_now:
                _save_timers()
        for t in due_now:
            try:
                _announce(t)
            except Exception as e:
                log.warning("Timer announce failed: %s", e)
        tick += 1
        if tick % 3 == 0:
            try:
                _check_inbox()
            except Exception as e:
                log.warning("Reminder inbox check failed: %s", e)
        time.sleep(1)


def timer_command(t: str):
    """Timers and reminders. Returns a spoken reply, or None if this isn't one."""
    # cancel
    m = re.search(r"\b(?:cancel|stop|delete|clear|remove|turn off)\b.*\b(timers?|reminders?|alarms?)\b", t)
    if m:
        kind = "reminder" if m.group(1).startswith("remind") else "timer"
        allof = re.search(r"\ball\b|\bs\b$|timers|reminders", t)
        with _timers_lock:
            mine = [x for x in _timers if x["kind"] == kind]
            if not mine:
                return f"You don't have any {kind}s set, sir."
            drop = mine if allof else [mine[-1]]
            for x in drop:
                _timers.remove(x)
            _save_timers()
        return f"Cancelled {'all your ' + kind + 's' if len(drop) > 1 else 'your ' + kind}."
    # how long left / what's set
    if re.search(r"\b(how (?:long|much time)|time left|time remaining|what timers|any timers|what reminders|any reminders)\b", t) \
            and re.search(r"\btimers?\b|\breminders?\b", t):
        want = "reminder" if "remind" in t else "timer" if "timer" in t else None
        with _timers_lock:
            items = [x for x in _timers if want is None or x["kind"] == want]
        if not items:
            return f"You don't have any {want + 's' if want else 'timers or reminders'} set, sir."
        lines = []
        for x in items[:4]:
            left = x["due"] - time.time()
            if x["kind"] == "timer":
                lines.append(f"{say_length(max(1, int(left)))} left on your {x.get('label') + ' ' if x.get('label') else ''}timer")
            else:
                lines.append(f"a reminder at {say_clock(_dt.datetime.fromtimestamp(x['due']))} to {x['label']}")
        return "You have " + ", and ".join(lines) + "."
    # set a timer
    if re.search(r"\btimer\b", t) and not re.search(r"\bremind", t):
        secs = parse_duration(t)
        if not secs:
            return None
        label = ""
        lab = (re.search(r"\b(?:a|an|the|my)\s+([a-z]+)\s+timer\b", t)
               or re.search(r"\bfor (?:the|my) ([a-z]+(?: [a-z]+)?)\s*$", t))
        if lab:
            cand = lab.group(1)
            if not re.fullmatch(_UNIT + "|" + _NUM + r"|new|quick|another|minute|hour|second", cand):
                label = cand
        add_timer("timer", time.time() + secs, label, secs)
        return f"{say_length(secs, adjective=True).capitalize()} timer started" + (f" for the {label}." if label else ".")
    # remind me
    if re.search(r"\bremind me\b", t):
        secs = None
        m = re.search(r"\bin\s+((?:" + _NUM + r"|half|and|a|an|\s)+\s*" + _UNIT + r"(?:\s+and\s+a\s+half)?(?:\s+(?:and\s+)?" + _NUM + r"\s+" + _UNIT + r")?)", t)
        when = None
        if m:
            secs = parse_duration(m.group(1))
        if secs:
            when = _dt.datetime.now() + _dt.timedelta(seconds=secs)
            rest = (t[:m.start()] + " " + t[m.end():])
        else:
            when = parse_clock(t)
            if not when:
                return None  # e.g. "tomorrow morning": let Claude work it out
            rest = re.sub(r"\b(?:tomorrow\s+)?at\s+(?:\d{1,2}(?:[:. ]\d{2})?(?:\s*(?:a\.?m\.?|p\.?m\.?|in the morning|in the evening|tonight))?|(?:12 )?noon|midnight)(?:\s+tomorrow)?", " ", t)
        msg = re.sub(r"^.*?\bremind me\b\s*", "", rest).strip()
        msg = re.sub(r"^(?:to|that|about)\s+", "", msg).strip(" ,.")
        msg = re.sub(r"\bmy\b", "your", msg)
        msg = re.sub(r"\bI\b|\bi\b", "you", msg)
        add_timer("reminder", when.timestamp(), msg)
        if secs:
            return f"I'll remind you in {say_length(secs)}" + (f" to {msg}." if msg else ".")
        return f"I'll remind you at {say_clock(when)}" + (f" to {msg}." if msg else ".")
    return None


# ---- quick commands: handled instantly, without Claude ------------------------
TV_WORDS = r"\b(tv|t\.v\.|television|telly)\b"
DESK_WORDS = r"\b(desk|desktop|computer|pc|monitor|speakers?|headphones?)\b"


def run_tool(script: str, *args: str) -> bool:
    return run_tool_code(script, *args) == 0


def run_tool_code(script: str, *args: str, timeout: float = 30) -> int:
    for flag in ("-Name", "-Device"):   # an output that isn't set up in config.json yet
        if flag in args and args.index(flag) + 1 < len(args) and not args[args.index(flag) + 1] and \
                script in ("set_audio.ps1", "app_audio.ps1", "volume.ps1"):
            log.warning("%s: that audio output isn't set up in config.json (audio_devices)", script)
            return 1
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
           "-File", os.path.join(HERE, "tools", script), *args]
    try:
        r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=timeout)
    except subprocess.TimeoutExpired:
        log.warning("Tool %s %s timed out after %ss", script, args, timeout)
        return 124
    except Exception as e:
        log.warning("Tool %s %s failed to run: %s", script, args, e)
        return 125
    log.info("Tool %s %s -> %s %s", script, args, r.returncode, (r.stdout or "").strip())
    return r.returncode


def route_app_audio_when_playing(app: str, dev: str, minutes: float = 30) -> None:
    """Windows only lets an app's sound be moved once it's actually playing something, so keep
    trying in the background (e.g. Stremio just opened, nothing started yet)."""
    def worker():
        deadline = time.time() + minutes * 60
        while time.time() < deadline:
            time.sleep(10)
            code = run_tool_code("app_audio.ps1", "-App", app, "-Device", dev)
            if code == 0:
                log.info("%s started playing: its sound now goes to %s", app, dev)
                return
            if code == 4 and time.time() > deadline - minutes * 60 + 120:
                log.info("%s isn't running: stopped waiting to move its sound", app)
                return   # never opened
            if code not in (2, 4):
                return
        log.info("Gave up waiting for %s to play something", app)
    threading.Thread(target=worker, daemon=True).start()


PRONOUNS = r"(?:it|that|this|them|those|these|that one|this one|the game|the app|everything|all|all of them|both)"


ROUTINES_PATH = os.path.join(HERE, "routines.json")


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9' ]+", " ", text.lower()).strip()


def load_routines() -> dict:
    try:
        with open(ROUTINES_PATH, encoding="utf-8-sig") as f:
            data = json.load(f)
        return {k: v for k, v in data.items() if not k.startswith("_") and isinstance(v, dict)}
    except Exception as e:
        log.warning("Could not read routines.json: %s", e)
        return {}


def _routine_forms(text: str):
    """The phrase as said, and with "it's / start / please / jarvis" trimmed off."""
    raw = re.sub(r"\s+", " ", norm(text)).strip()
    t = re.sub(r"^(?:hey jarvis |jarvis |ok |okay |alright )", "", raw)
    t = re.sub(r"^(?:it's |its |it is |start |run |do |begin |activate |initiate |engage |let's do |lets do |"
               r"go into |switch to |put me in |time for |can you start |please start |please )", "", t)
    t = re.sub(r" (?:please|now|jarvis|thanks|thank you)$", "", t).strip()
    return {raw, t} - {""}


def find_routine(text: str):
    """The routine whose phrase IS the request (give or take "it's", "start", "please"...).
    Never a phrase inside a longer sentence: "remind me to say good night to mum" isn't bedtime."""
    said = _routine_forms(text)
    for name, r in load_routines().items():
        if not isinstance(r, dict):
            continue
        for phrase in [name] + list(r.get("phrases", [])):
            raw = re.sub(r"\s+", " ", norm(phrase)).strip()
            forms = {f for f in _routine_forms(phrase) if f == raw or len(f.split()) >= 2}   # never a lone word
            if said & forms:
                return name, r
    return None


TV_MISSING = 3   # tools' exit code for "the TV (screen or speakers) isn't there"


def _tv_retry(tool_args, state, ok=(0,), extend=True):
    """Run a TV step; if the TV isn't there yet (just switched on, or not part of the desktop),
    extend the displays and keep trying for ~25 seconds. Any other failure is returned at once
    (it's not the TV's fault). Returns the tool's exit code."""
    code = run_tool_code(*tool_args)
    if code in ok or code != TV_MISSING:
        return code
    if not state.get("waiting"):
        state["waiting"] = True
        log.info("TV not found: waiting for it%s", " (extending the displays)" if extend else "")
        speak("Waiting for the TV, sir.")
    if extend and not state.get("extended"):   # only for moving windows: sound alone never changes your screens
        state["extended"] = True
        run_tool("set_display.ps1", "-Mode", "extend")
    deadline = time.time() + 25
    while time.time() < deadline:
        time.sleep(2.5)
        code = run_tool_code(*tool_args)
        if code in ok or code != TV_MISSING:
            return code
    state["failed"] = True
    return code


def wait_for_tv_audio(dev: str, seconds: float = 20) -> bool:
    """Right after switching the picture to the TV, its HDMI speakers take a few seconds to appear."""
    deadline = time.time() + seconds
    while True:
        code = run_tool_code("set_audio.ps1", "-Name", dev)
        if code == 0:
            return True
        if code != TV_MISSING or time.time() > deadline:
            return False
        time.sleep(2)


def run_routine(name: str, routine: dict, claude: str = None, speaker=None) -> str:
    log.info("Running routine '%s'", name)
    final = f"{name.capitalize()} is ready, sir."
    tv = {}
    for step in routine.get("steps", []):
        try:
            (kind, value), = step.items()
        except ValueError:
            continue
        v = str(value)
        if kind == "display":
            run_tool("set_display.ps1", "-Mode", {"desk": "pc", "duplicate": "both"}.get(v.lower(), v.lower()))
        elif kind == "audio":
            dev = {"tv": TV_AUDIO, "desk": DESK_AUDIO, "pc": DESK_AUDIO}.get(v.lower(), v)
            if dev == TV_AUDIO and not tv.get("failed"):
                _tv_retry(("set_audio.ps1", "-Name", dev), tv, extend=False)
            else:
                run_tool("set_audio.ps1", "-Name", dev)
        elif kind == "open":
            run_tool("open_app.ps1", "-Name", v)
        elif kind == "url":  # e.g. steam://open/bigpicture or a website
            os.startfile(v)
        elif kind == "close":
            run_tool("close_app.ps1", "-Name", v)
        elif kind in ("minimize", "maximize", "restore"):
            run_tool("window.ps1", "-Action", kind, "-Name", v)
        elif kind == "volume":
            run_tool("volume.ps1", "-Set", str(int(float(value))))
        elif kind in ("move_to_tv", "move_to_main"):
            args = ("move_to_screen.ps1", "-Name", v, "-Screen", "tv" if kind == "move_to_tv" else "main", "-Maximize")
            if kind == "move_to_tv" and not tv.get("failed"):
                if _tv_retry(args, tv) not in (0,) and not tv.get("failed"):
                    tv["note"] = f"I couldn't move {v} to the TV, sir."
            else:
                run_tool(*args)
        elif kind == "app_audio" and isinstance(value, dict):
            dev = str(value.get("device", ""))
            dev = {"tv": TV_AUDIO, "desk": DESK_AUDIO, "pc": DESK_AUDIO}.get(dev.lower(), dev)
            if not dev:
                tv["note"] = "That output isn't set up in config.json yet, sir."
            elif dev.lower() in ("default", "reset"):
                run_tool("app_audio.ps1", "-App", str(value.get("app", "")), "-Reset")
            else:
                app = str(value.get("app", ""))
                code = run_tool_code("app_audio.ps1", "-App", app, "-Device", dev)
                if code == TV_MISSING and dev == TV_AUDIO and not tv.get("failed"):   # TV speakers not there yet
                    code = _tv_retry(("app_audio.ps1", "-App", app, "-Device", dev), tv, ok=(0, 2, 4), extend=False)
                if code in (2, 4):   # not playing anything yet / still starting: move its sound once it does
                    route_app_audio_when_playing(app, dev)
        elif kind == "media":
            run_tool("media.ps1", "-Key", v.lower())
        elif kind == "power":
            if final:
                speak(final)
                final = ""
            run_tool("power.ps1", "-Action", v.lower())
        elif kind == "wait":
            time.sleep(min(float(value), 30))
        elif kind == "say":
            final = v
        elif kind == "claude" and claude:
            ask_claude(claude, v, speaker or Speaker())
        else:
            log.warning("Unknown routine step %s", step)
    if tv.get("failed"):
        return "I couldn't find the TV, sir. Is it switched on?"
    return tv.get("note") or final


NOT_AN_APP = r"(?:the|my|it|this|that|system|master|main|overall|computer|pc|everything|all|sound|audio|music|volume|tv|desk|monitor|speakers?)"


def _app_name(x: str) -> str:
    x = re.sub(r"^(?:the|my)\s+", "", x.strip())
    x = re.sub(r"(?:'s|s')$", "", x)
    x = re.sub(r"\s+(?:app|application|audio|sound|volume)$", "", x)
    return re.sub(r"\b(?:streamio|stremeo)\b", "stremio", x).strip()


def mixer_command(t: str):
    """Per-app volume and output: 'set spotify volume to 40', 'turn discord down',
    'mute discord', 'send spotify to the tv', 'what's playing sound'."""
    if re.fullmatch(r"(?:what(?:'s| is) (?:making|playing) (?:sound|audio|noise)|what apps are (?:making|playing) (?:sound|audio)|"
                    r"(?:show|open|read) (?:me )?(?:the )?(?:volume )?mixer|volume mixer)", t):
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(HERE, "tools", "app_volume.ps1"), "-List"],
                           cwd=HERE, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
        lines = [l.strip() for l in (r.stdout or "").splitlines() if l.strip()]
        return "; ".join(lines[:5]) + "." if lines else "Nothing's making sound, sir."
    # set <app> volume to N  /  <app> volume N  /  volume of <app> to N
    m = (re.fullmatch(r"(?:set |put |turn |make )?(?:the )?(.+?)(?:'s)? volume (?:to |at )?(\d{1,3})(?: percent|%)?", t)
         or re.fullmatch(r"(?:set |put |turn )?(?:the )?volume (?:of|for|on) (.+?) (?:to |at )(\d{1,3})(?: percent|%)?", t)
         or re.fullmatch(r"(?:set |put |turn )(.+?) (?:to |at )(\d{1,3})(?: percent|%)?(?: volume)?", t))
    if m and not re.fullmatch(NOT_AN_APP + r"(?: \w+)?", m.group(1).strip()):
        app = _app_name(m.group(1))
        ok = run_tool("app_volume.ps1", "-App", app, "-Set", m.group(2))
        return f"{app.capitalize()} at {m.group(2)}." if ok else None
    m = re.fullmatch(r"(?:turn |make )(?:the )?(.+?) (up|down|louder|quieter|softer)(?: a (?:bit|lot|little))?", t)
    if m and not re.fullmatch(NOT_AN_APP, m.group(1).strip()):
        app = _app_name(m.group(1))
        step = "25" if re.search(r"\ba lot\b", t) else "10"
        up = m.group(2) in ("up", "louder")
        ok = run_tool("app_volume.ps1", "-App", app, "-Up" if up else "-Down", step)
        return (f"{app.capitalize()} louder." if up else f"{app.capitalize()} quieter.") if ok else None
    m = re.fullmatch(r"(mute|unmute) (?:the )?(.+?)", t)
    if m and not re.fullmatch(NOT_AN_APP, m.group(2).strip()):
        app = _app_name(m.group(2))
        ok = run_tool("app_volume.ps1", "-App", app, "-" + m.group(1).capitalize())
        return f"{app.capitalize()} {m.group(1)}d." if ok else None
    # bring <app> to the front (wherever it is)
    m = re.fullmatch(r"(?:please |can you |could you )?(?:bring|put|move|pull|get) (?:the )?(.+?)(?:'s)?(?: window)? "
                     r"(?:to the (?:front|top)|forward|in front|on top|up front|to the foreground|on top of (?:everything|stremio|the (?:show|movie)))"
                     r"(?: on (?:the |my )?(?:tv|monitor|screen))?|(?:show me|focus(?: on)?) (?:the )?(.+?)(?: window)?(?: on (?:the |my )?(?:tv|monitor))?", t)
    if m:
        name = (m.group(1) or m.group(2) or "").strip()
        if name and not re.fullmatch(NOT_AN_APP + r"|everything|it|this|that|the time|the weather", name):
            app = _app_name(name)
            r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                os.path.join(HERE, "tools", "move_to_screen.ps1"), "-Name", app, "-FrontOnly"],
                               capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
            out = (r.stdout or "").strip().splitlines()
            log.info("Front window %s: %s", app, out[-1] if out else r.returncode)
            if r.returncode == 0:
                return " "
            if m.group(1):  # "bring X to the front" but X isn't open
                return out[-1] if out else None
            return None     # "show me X" that isn't a window (e.g. "show me the weather"): ask Claude

    # move <app>('s window) to the TV / my monitor  (like Win+Shift+Arrow)
    m = re.fullmatch(r"(?:please |can you |could you )?(?:move|put|drag|throw|shift|switch|bring) (?:the )?(.+?)(?:'s)?(?: window)? "
                     r"(?:over )?(?:to|onto|on) (?:the |my )?(tv|television|telly|monitor|main (?:screen|monitor)|computer monitor|"
                     r"desk(?:top)? (?:screen|monitor)|other (?:screen|monitor)|second (?:screen|monitor)|pc screen)(?: screen)?", t)
    if m and not re.search(r"\b(?:audio|sound|voice|speakers?|headphones?)\b", t) \
            and not re.fullmatch(NOT_AN_APP + r"|everything|it", m.group(1).strip()):
        app = _app_name(m.group(1))
        dest = m.group(2)
        screen = "tv" if re.match(r"tv|television|telly|other|second", dest) else "main"
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(HERE, "tools", "move_to_screen.ps1"), "-Name", app, "-Screen", screen],
                           capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        out = (r.stdout or "").strip().splitlines()
        log.info("Move window %s -> %s: %s", app, screen, out[-1] if out else r.returncode)
        if r.returncode == 0 and out and out[-1].startswith("Moved"):
            return f"Moved {app.title()} to " + ("the TV." if screen == "tv" else "your monitor.")
        return out[-1] if out else None

    # send <app> (audio) to <device>
    m = re.fullmatch(r"(?:send|move|put|switch|play|route|output) (?:the )?(.+?) (?:audio |sound )?(?:to|on|through|out of) (?:the |my )?(.+?)", t)
    if m and t.startswith("play ") and not re.search(r"\b(audio|sound)\b", t):
        m = None   # "play skyrim on the tv" launches the game; only "play X's sound on Y" is about sound
    if m and not re.fullmatch(NOT_AN_APP, m.group(1).strip()):
        dev_word = m.group(2).strip()
        dev = OUTPUT_ALIASES.get(dev_word) or OUTPUT_ALIASES.get(re.sub(r"\s+(?:speakers?|audio)$", "", dev_word))
        if dev_word in ("default", "normal", "the default", "default output"):
            dev = "default"
        if not dev:
            return None
        app = _app_name(m.group(1))
        if re.fullmatch(r"(?:everything|all|all sound|all audio|the sound|sound|audio)", app):
            return None
        if dev == "default":
            ok = run_tool("app_audio.ps1", "-App", app, "-Reset")
        else:
            ok = run_tool("app_audio.ps1", "-App", app, "-Device", dev)
        return f"{app.capitalize()} is now on the {dev_word}." if ok else f"Windows wouldn't let me move {app}'s sound, sir."
    return None


OUTPUT_WORDS = [(w, d) for w, d in [   # how you name your outputs -> part of the device name
    (r"(?:desktop |desk |computer |pc )?monitor|my screen", MONITOR_AUDIO),
    (r"tv|t\.v\.|television", TV_AUDIO),
    (r"desk speakers?|speakers", DESK_AUDIO),
] if d]


def output_volume_command(t: str):
    """One particular output's volume: "turn up my desktop monitor", "set the tv to 30%"."""
    for words, dev in OUTPUT_WORDS:
        if re.search(rf"\b(?:on |of |for |the |my )*(?:{words})\b", t) and (
                re.search(r"\b(volume|louder|quieter|softer|turn|up|down|raise|lower|increase|decrease|mute|unmute)\b", t)
                or re.search(r"\b\d{1,3}\s*(?:%|percent)", t)) \
                and not re.search(r"\b(move|send|switch|put|play|watch|open|launch|extend|duplicate|mirror)\b", t):
            n = re.search(r"\b(?:to|at)\s+(\d{1,3})\b", t)
            by = re.search(r"\b(\d{1,3})\s*(?:%|percent)", t) or re.search(r"\bby\s+(\d{1,3})\b", t)
            big = re.search(r"\b(a lot|way|much)\b", t)
            down = re.search(r"\b(down|quieter|softer|lower|decrease|reduce)\b", t)
            if n:
                args = ["-Set", n.group(1)]
            elif by:   # "increase it 50%" / "turn it down by 20"
                args = ["-Down" if down else "-Up", by.group(1)]
            elif re.search(r"\bunmute\b", t):
                args = ["-Unmute"]
            elif re.search(r"\bmute\b", t):
                args = ["-Mute"]
            elif re.search(r"\b(down|quieter|softer|lower|decrease|reduce)\b", t):
                args = ["-Down", "25" if big else "10"]
            elif re.search(r"\b(up|louder|raise|increase|boost)\b", t):
                args = ["-Up", "25" if big else "10"]
            else:
                break
            r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                os.path.join(HERE, "tools", "volume.ps1"), "-Device", dev, *args],
                               cwd=HERE, capture_output=True, text=True, timeout=30,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            msg = (r.stdout or "").strip().splitlines()[-1:] or [""]
            log.info("Tool volume.ps1 -Device %s %s -> %s %s", dev, args, r.returncode, msg[0])
            return msg[0] if r.returncode == 0 else (msg[0] or None)
    return None


def volume_command(t: str):
    m = re.search(r"\b(?:volume|sound)\b.*?\b(?:to|at)\s+(\d{1,3})\b|\bset (?:the )?volume (?:to )?(\d{1,3})\b", t)
    if m:
        n = m.group(1) or m.group(2)
        return f"Volume at {n}." if run_tool("volume.ps1", "-Set", n) else None
    if re.search(r"\b(unmute)\b", t):
        return "Unmuted." if run_tool("volume.ps1", "-Unmute") else None
    if re.search(r"\b(mute|silence)\b", t):
        return "Muted." if run_tool("volume.ps1", "-Mute") else None
    big = re.search(r"\b(a lot|way|much)\b", t)
    step = "25" if big else "10"
    if re.search(r"\b(volume up|louder|turn (?:it |the volume |the sound )?up|crank it|raise the volume)\b", t):
        return "Louder." if run_tool("volume.ps1", "-Up", step) else None
    if re.search(r"\b(volume down|quieter|softer|turn (?:it |the volume |the sound )?down|lower the volume)\b", t):
        return "Quieter." if run_tool("volume.ps1", "-Down", step) else None
    return None


def stremio_player(*args):
    """Direct Stremio player control. Returns (exit code, sentence). Code 2 = not connected."""
    py = os.path.join(os.path.dirname(sys.executable), "python.exe")
    try:
        r = subprocess.run([py if os.path.exists(py) else sys.executable, os.path.join(HERE, "tools", "stremio_player.py"), *args],
                           cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception as e:
        log.warning("Stremio player failed: %s", e)
        return 1, ""
    out = (r.stdout or "").strip().splitlines()
    msg = out[-1] if out else ""
    log.info("Stremio player %s -> %s %s", args, r.returncode, msg)
    if r.returncode != 0 and r.stderr:
        log.info("Stremio player error: %s", r.stderr.strip()[-300:])
    return r.returncode, msg


def stremio_player_command(t: str):
    """Exact control when Stremio is connected: go to a time, start over, status, subtitles."""
    t = re.sub(r"\b(?:streamio|stremeo)\b", "stremio", t)
    if re.search(r"\b(?:restart|reconnect|connect (?:to )?|fix) stremio\b", t):
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                os.path.join(HERE, "tools", "stremio_debug_start.ps1"), "-Force"],
                               capture_output=True, text=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired:
            return "Stremio's taking a while to restart, sir."
        return "Stremio's restarting, sir. I'm connected to it now." if "Started" in (r.stdout or "") else None
    m = re.fullmatch(r"(?:please )?(?:go|skip|jump|fast forward|rewind|take me|move) (?:back |ahead )?to "
                     r"(?:the )?(.+?)(?: mark)?(?: in the (?:show|movie|episode))?", t)
    if m:
        target = parse_duration(m.group(1))
        mm = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", m.group(1).strip())
        if mm:
            target = (int(mm.group(1)) * 3600 + int(mm.group(2)) * 60 + int(mm.group(3))) if mm.group(3) \
                else int(mm.group(1)) * 60 + int(mm.group(2))
        if target is not None:
            code, msg = stremio_player("goto", str(target))
            if code == 0:
                return msg or " "
            return "I can only jump to an exact time when I'm connected to Stremio, sir. Say restart Stremio." if code == 2 else None
    if re.fullmatch(r"(?:please )?(?:start|play) (?:it|this|the episode|this episode|the movie|this movie|the show) "
                    r"(?:over|from the (?:start|beginning))|restart (?:the|this) (?:episode|movie)|go back to the (?:start|beginning)", t):
        code, msg = stremio_player("restart")
        return msg if code == 0 else None
    if re.search(r"\b(?:what am i watching|what (?:episode|show|movie) is this|"
                 r"how (?:much|long) is left (?:in|on|of) (?:the|this) (?:episode|movie|show)|"
                 r"how far (?:in|into it) am i|where am i in (?:the|this) (?:episode|movie|show))\b", t):
        code, msg = stremio_player("status")
        return msg if code == 0 else None
    m = re.fullmatch(r"(?:please )?(?:turn |switch )?(?:the )?subtitles? (on|off)|(?:turn|switch) (on|off) (?:the )?subtitles?", t)
    if m:
        code, msg = stremio_player("subs", m.group(1) or m.group(2))
        return msg if code == 0 else None
    return None


_next_guard = {"t": 0.0}


def _where():
    code, msg = stremio_player("where")
    if code != 0:
        return None
    try:
        return json.loads(msg)
    except ValueError:
        return None


def _ep_label(video_id):
    m = re.search(r":(\d+):(\d+)$", video_id or "")
    return f"season {m.group(1)} episode {m.group(2)}" if m else "the next one"


def next_episode():
    """Click Stremio's Next Video, but not if Stremio has just auto-played the next episode
    itself (that's how "next" turned into two episodes)."""
    before = _where()
    if before and before.get("playing") and before.get("pos") is not None and before["pos"] < 30 \
            and time.time() - _next_guard["t"] > 20:
        _next_guard["t"] = time.time()
        log.info("Next episode held: %s only %.0fs in", before.get("video"), before["pos"])
        return f"This is {_ep_label(before.get('video'))}, sir, and it's only just started. Say next episode again to skip it."
    _next_guard["t"] = 0.0
    ok = run_tool("stremio_click.ps1", "-Button", "next") or run_tool("stremio_key.ps1", "-Action", "next")
    if not ok:
        return None
    time.sleep(2.0)
    after = _where()
    log.info("Next episode: %s -> %s", before and before.get("video"), after and after.get("video"))
    if after and after.get("video") and (not before or after["video"] != before.get("video")):
        return f"Next episode, {_ep_label(after['video'])}."
    return "Next episode."


def media_command(t: str):
    t = re.sub(r"\b(?:streamio|stream io|stremeo|stremio's|extremio|x stremio)\b", "stremio", t)
    m = re.fullmatch(
        r"(?:please |can you |could you |ok(?:ay)? )?(pause|resume|unpause|continue|play|stop|start|hold)"
        r"(?: playing| watching)?(?: (?:my|the|this|our))?"
        r"(?: (tv show|show|movie|film|episode|video|stremio|music|song|spotify|track|it|that))?"
        r"(?: (?:on|in) (?:the )?(stremio|spotify|tv))?(?: please)?", t)
    if m and not (m.group(1) in ("stop", "start", "play") and not m.group(2) and not m.group(3)) or t in ("play", "resume", "unpause", "continue"):
        if not m:
            m = re.fullmatch(r"(play|resume|unpause|continue)", t)
        verb, what, where = m.group(1), (m.group(2) or ""), (m.group(3) or "")
        action = "pause" if verb in ("pause", "stop", "hold") else "play"
        target = what if what not in ("it", "that") else ""
        if where in ("stremio", "spotify"):
            target = where
        if not target and " watching" in t:
            target = "show"
        if target in ("tv show", "show", "movie", "film", "episode", "video", "stremio") or where == "tv":
            code, msg = stremio_player(action)
            if code == 0:
                return msg
            if code == 3:   # Stremio's open but nothing's in its player
                if action == "play":
                    return stremio_command("pick up where i left off")   # carry on with the last show
                return "Nothing's playing in Stremio, sir."
            ok = run_tool("media_control.ps1", "-Action", action, "-App", "stremio")
            return ("Paused." if action == "pause" else "Resuming.") if ok else None
        if target in ("music", "song", "spotify", "track"):
            if os.path.exists(os.path.join(HERE, ".spotify_token")):
                return run_spotify("pause" if action == "pause" else "resume")[1]
            ok = run_tool("media_control.ps1", "-Action", action, "-App", "spotify")
            return ("Paused." if action == "pause" else "Resuming.") if ok else None
        code, msg = stremio_player(action, "if-needed")   # Stremio playing (or paused, for "play")? that's what you mean
        if code == 0:
            return msg
        ok = run_tool("media_control.ps1", "-Action", action)
        return " " if ok else None
    # Stremio: rewind / skip ahead by an amount ("rewind five minutes", "skip ahead 30 seconds")
    m = re.fullmatch(r"(?:please |can you |could you )?(rewind|go back|skip back|jump back|back up|"
                     r"skip ahead|skip forward|fast ?forward|jump ahead|go forward|jump forward|forward)"
                     r"(?: by| about)? (.+?)(?: in the (?:show|movie|episode))?", t)
    if m:
        secs = parse_duration(m.group(2))
        if secs:
            step = 10
            try:
                with open(os.path.join(HERE, "stremio_settings.json"), encoding="utf-8-sig") as f:
                    step = int(json.load(f).get("arrow_seek_seconds", 10)) or 10
            except Exception:
                pass
            back = m.group(1) in ("rewind", "go back", "skip back", "jump back", "back up")
            code, _ = stremio_player("seek", str(-secs if back else secs))
            if code == 0:
                return " "
            presses = max(1, round(secs / step))
            if run_tool("stremio_key.ps1", "-Action", "back" if back else "forward", "-Count", str(presses)):
                return " "
            return None

    # Stremio: next episode / skip ahead / go back / full screen
    if re.fullmatch(r"(?:please |can you |could you )?(?:play |go to |skip to |start |put on )?(?:the )?next (?:episode|ep)(?: please)?|skip (?:this |the )?episode", t):
        return next_episode()
    m = re.fullmatch(r"(?:please )?(?:skip ahead|skip forward|fast forward|go forward|jump ahead)(?: a bit| a little)?", t)
    if m:
        if stremio_player("seek", "10")[0] == 0:
            return " "
        return " " if run_tool("stremio_key.ps1", "-Action", "forward") else None
    if re.fullmatch(r"(?:please )?(?:rewind|go back|skip back|jump back)(?: a bit| a little| a few seconds)?(?: in the (?:show|movie|episode))?", t) and "song" not in t:
        if stremio_player("seek", "-10")[0] == 0:
            return " "
        return " " if run_tool("stremio_key.ps1", "-Action", "back") else None
    m = re.fullmatch(r"(?:please |can you |could you )?(?:(?:put|make|go|set|switch|watch|turn) )?(?:it |stremio |the (?:show|movie) |my (?:show|movie) )?"
                     r"(?:to |in |into |back to |back in )?(exit |leave |out of |get out of |no )?full ?screen"
                     r"(?: mode)?(?: (?:on |in )?(?:stremio|the (?:show|movie)|my (?:show|movie)))?(?: please)?|toggle full ?screen|"
                     r"(exit|leave|get out of) full ?screen(?: mode)?", t)
    if m:
        off = bool(m.group(1) or m.group(2))
        code, msg = stremio_player("fullscreen", "off" if off else "on")
        if code == 0:
            return " "
        if code != 2:
            return msg or None   # connected but it didn't change: don't press it again blindly
        return " " if run_tool("stremio_key.ps1", "-Action", "fullscreen") else None
    if re.fullmatch(r"(?:please )?(next|skip|next (?:song|track)|skip (?:this|it|this song|the song|track))", t):
        return "" if run_tool("media.ps1", "-Key", "next") else None
    if re.fullmatch(r"(?:please )?(previous|previous (?:song|track)|last (?:song|track))", t):
        return "" if run_tool("media.ps1", "-Key", "previous") else None
    return None


# Words for places music can play -> part of the Windows audio device name
OUTPUT_ALIASES = {k: v for k, v in {
    "tv": TV_AUDIO, "t.v.": TV_AUDIO, "television": TV_AUDIO, "telly": TV_AUDIO,
    "tv speakers": TV_AUDIO, "tv speaker": TV_AUDIO, "tv audio": TV_AUDIO, "tv sound": TV_AUDIO,
    "monitor speakers": MONITOR_AUDIO, "monitor speaker": MONITOR_AUDIO, "monitor": MONITOR_AUDIO,
    "screen": MONITOR_AUDIO, "computer monitor": MONITOR_AUDIO, "desktop monitor": MONITOR_AUDIO,
    "desk": DESK_AUDIO, "speakers": DESK_AUDIO, "desk speakers": DESK_AUDIO,
    "studio monitors": DESK_AUDIO, "computer": DESK_AUDIO, "pc": DESK_AUDIO,
    "headphones": HEADPHONES_AUDIO, "headset": HEADPHONES_AUDIO,
    **{k.lower(): v for k, v in CONFIG.get("audio_device_aliases", {}).items()},
}.items() if v}


def run_spotify(*args: str):
    """Run tools/spotify.py; returns (ok, sentence to say)."""
    py = os.path.join(os.path.dirname(sys.executable), "python.exe")
    if not os.path.exists(py):
        py = sys.executable
    try:
        r = subprocess.run([py, os.path.join(HERE, "tools", "spotify.py"), *args], cwd=HERE,
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=40)
    except Exception as e:
        log.warning("Spotify tool failed: %s", e)
        return False, "Spotify isn't responding, sir."
    out = (r.stdout or "").strip().splitlines()
    msg = out[-1] if out else "Spotify had a problem, sir."
    log.info("Spotify %s -> %s %s", args, r.returncode, msg)
    if r.returncode != 0 and r.stderr:
        log.info("Spotify error: %s", r.stderr.strip()[-500:])
    if r.returncode == 3:
        return None, msg  # asked-for Spotify device not found
    return r.returncode == 0, msg


def spotify_on(where: str, *args: str) -> str:
    """Play on a named place: a Spotify device (phone, TV app, speaker) if one matches,
    otherwise play on this PC and move ONLY Spotify's sound to that output."""
    ok, msg = run_spotify(*args, "--device", where)
    if ok is not None:
        return msg
    dev = OUTPUT_ALIASES.get(where)
    if not dev:
        return f"I couldn't find anything called {where} to play on, sir."
    ok, msg = run_spotify(*args)
    if not ok:
        return msg
    # Spotify has to be making sound before Windows lets us move it
    moved = False
    for _ in range(6):
        time.sleep(0.5)
        if run_tool("app_audio.ps1", "-App", "spotify", "-Device", dev):
            moved = True
            break
    if not moved:  # last resort: move all sound
        run_tool("set_audio.ps1", "-Name", dev)
    return msg.rstrip(".") + f" on the {where}."


def spotify_command(t: str):
    """Spotify voice commands. Returns a reply, or None if this isn't one."""
    on_sp = re.search(r"\s+(?:on|from|in|using) spotify\b", t)
    core = re.sub(r"\s+(?:on|from|in|using) spotify\b", "", t).strip()
    where = None
    wm = re.search(r"\s+(?:on|through|to|in|out of|from) (?:the |my )?([a-z0-9.' ]+?)\s*$", core)
    if wm and re.match(r"^(?:can you |could you |please )?(?:play|put on|throw on|start playing|shuffle)\b", core):
        cand = wm.group(1).strip()
        known = cand in OUTPUT_ALIASES or re.search(r"\b(phone|speaker|echo|chromecast|xbox|laptop|tablet|ipad)\b", cand)
        if known:
            where = cand
            core = core[:wm.start()].strip()
    if re.fullmatch(r"(?:what(?:'s| is) (?:this|playing|this song|the song|that song)(?: called)?|what song is (?:this|playing)|who(?:'s| is) (?:this|singing)|what am i listening to)", core):
        return run_spotify("now")[1]
    if re.search(r"\b(?:liked songs|my likes|liked music|my favorites|my favourites)\b", core) and re.search(r"\b(?:play|shuffle|put on|start)\b", core):
        args = ["liked", *(["--shuffle"] if "shuffle" in core else [])]
        return spotify_on(where, *args) if where else run_spotify(*args)[1]
    m = re.match(r"^(?:(?:can you |could you |please )?(?:queue(?: up)?|add)\s+(.+?)(?:\s+to (?:the|my) queue)?)$", core)
    if m and ("queue" in core):
        return run_spotify("queue", m.group(1))[1]
    if re.fullmatch(r"(?:turn )?shuffle (on|off)|(?:turn )?(on|off) shuffle", core):
        return run_spotify("shuffle", "off" if "off" in core else "on")[1]
    m = re.match(r"^(?:can you |could you |please )?(?:play|put on|throw on|start playing|queue up and play)\s+(?:me\s+)?(?:some\s+)?(.+)$", core)
    if not m:
        if on_sp and re.fullmatch(r"(?:pause|stop|resume|play|next|skip|previous)", core):
            cmd = {"stop": "pause", "play": "resume", "skip": "next"}.get(core, core)
            return run_spotify(cmd)[1]
        return None
    what = m.group(1).strip()
    kind = None
    km = re.match(r"^(?:the |my )?(song|track|album|playlist|artist)\s+(?:called\s+)?(.+)$", what)
    if km:
        kind, what = km.group(1).replace("song", "track"), km.group(2)
    elif re.match(r"^my\s+(.+?)\s+playlist$", what):
        kind, what = "playlist", re.match(r"^my\s+(.+?)\s+playlist$", what).group(1)
    elif re.search(r"\s+playlist$", what):
        kind, what = "playlist", re.sub(r"\s+playlist$", "", what)
    elif re.search(r"\s+album$", what):
        kind, what = "album", re.sub(r"^the\s+", "", re.sub(r"\s+album$", "", what))
    music_cue = on_sp or kind or re.search(r"\s+by\s+", what) or re.search(
        r"\b(?:play|put on|throw on)\s+(?:me\s+)?some\b|\bmusic\b|\bsongs?\b", core)
    if where and not music_cue and run_tool("open_app.ps1", "-Name", what, "-CheckOnly", "-Strict"):
        return None  # "play skyrim on the tv" is a game, not a song
    musicy = on_sp or where or kind or re.search(r"\s+by\s+", what) or re.search(r"\b(?:play|put on|throw on)\s+(?:me\s+)?some\b|\bmusic\b|\bsongs?\b", core)
    if not musicy:
        return None  # plain "play X": try it as an app/game first (see quick_command)
    what = re.sub(r"\s+(?:music|songs)$", "", what)
    if what in ("music", "something", "anything", "songs", "tunes", "a song", ""):
        args = ["liked", "--shuffle"]
    else:
        args = ["play", what] + (["--type", kind] if kind else [])
    return spotify_on(where, *args) if where else run_spotify(*args)[1]


def run_python_tool(script: str, *args: str):
    py = os.path.join(os.path.dirname(sys.executable), "python.exe")
    if not os.path.exists(py):
        py = sys.executable
    try:
        r = subprocess.run([py, os.path.join(HERE, "tools", script), *args], cwd=HERE, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=25,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception as e:
        log.warning("%s failed: %s", script, e)
        return None
    out = (r.stdout or "").strip()
    log.info("Tool %s %s -> %s %s", script, args, r.returncode, out[:300])
    return out if r.returncode == 0 and out else None  # None = let Claude try


def _num_word(x: str):
    x = x.strip().lower()
    if x.isdigit():
        return int(x)
    return int(NUM_WORDS[x]) if x in NUM_WORDS else None


def stremio_command(t: str):
    """'play the office season 3 episode 5', 'watch interstellar', 'open severance in stremio'."""
    t = re.sub(r"\b(?:streamio|stremeo|extremio)\b", "stremio", t)
    if re.search(r"\b(?:next|previous|last) (?:episode|ep)\b|\bfull ?screen\b", t):
        return None   # "watch the next episode" / "watch it in full screen": player commands, not titles
    on_tv = bool(re.search(r"\s+on (?:the |my )?(?:tv|television)\b", t))
    t2 = re.sub(r"\s+on (?:the |my )?(?:tv|television)\b", "", t).strip()
    in_stremio = bool(re.search(r"\s+(?:in|on|from) stremio$", t2))
    t2 = re.sub(r"\s+(?:in|on|from) stremio$", "", t2).strip()
    verb = r"^(?:can you |could you |please |let's |lets )?(?:play|watch|put on|start|open|pull up|stream|queue up)\s+"
    args = None
    if re.fullmatch(r"(?:pick|choose|play) (?:a|the|the best|a good) stream", t2):
        args = ["--pick"]
    if re.fullmatch(r"(?:can you |could you |please |let's |lets )?(?:pick up|carry on|continue|resume)(?: watching)?"
                    r" (?:from )?where (?:i|we) (?:left off|stopped|were)", t2):
        args = ["--resume", ""]   # whatever you watched last
    m = re.fullmatch(r"(?:can you |could you |please |let's |lets )?(?:resume|continue|carry on(?: with)?|pick up)"
                     r"(?: (?:playing|watching))? (?:the show |the series |the movie |my show |my series |watching )?(.+?)"
                     r"(?: (?:where|from where) (?:i|we) (?:left off|stopped|were))?", t2) or \
        re.fullmatch(r"(?:can you |could you |please |let's |lets )?(?:go back to|keep)(?: watching)? (.+?)", t2)
    if m and args is None and not re.fullmatch(
            r"(?:my |the |this |our )?(?:tv show|show|movie|film|episode|video|stremio|music|song|spotify|track|"
            r"it|that|this|playing|watching|please|tv|up|down|it down|it up|going|on|where .*)", m.group(1)):
        args = ["--resume", m.group(1)]
    m = re.match(verb + r"(?:the show |the series )?(.+?),?\s+(?:season|series)\s+(\w+),?\s+episode\s+(\w+)$", t2) \
        or re.match(verb + r"(?:the show |the series )?(.+?)\s+s(\d+)\s*e(\d+)$", t2)
    if m and args is None:
        se, ep = _num_word(m.group(2)), _num_word(m.group(3))
        if se is None or ep is None:
            return None
        args = [m.group(1), "--season", str(se), "--episode", str(ep)]
    m = re.match(verb + r"the (?:movie|film) (.+)$", t2)
    if m and args is None:
        args = [m.group(1), "--type", "movie"]
    if args is None and (in_stremio or re.match(r"^(?:can you |please |let's |lets )?watch\s+", t2)):
        m = re.match(verb + r"(.+)$", t2)
        if m and not re.fullmatch(r"(?:something|a movie|a show|tv|stremio|it|this|that)", m.group(1)):
            args = [m.group(1)]
    if args is None:
        return None
    py = os.path.join(os.path.dirname(sys.executable), "python.exe")
    try:
        r = subprocess.run([py if os.path.exists(py) else sys.executable, os.path.join(HERE, "tools", "stremio_play.py"), *args],
                           cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
        out = (r.stdout or "").strip().splitlines()
        msg = out[-1] if out else "Stremio didn't respond, sir."
        log.info("Stremio %s -> %s %s", args, r.returncode, msg)
        if args[:1] == ["--resume"] and r.returncode != 0 and "library" in msg:
            return None   # not a show you've watched: let Claude handle it
        if r.returncode != 0 and r.stderr:
            log.info("Stremio error: %s", r.stderr.strip()[-400:])
    except Exception as e:
        log.warning("Stremio play failed: %s", e)
        return "Stremio didn't respond, sir."
    if on_tv and r.returncode == 0:
        run_tool("move_to_screen.ps1", "-Name", "stremio", "-Screen", "tv", "-Maximize")
        run_tool("app_audio.ps1", "-App", "stremio", "-Device", TV_AUDIO)
        msg = msg.rstrip(".") + " on the TV."
    return msg


def measure_usage(seconds: int = 3):
    """(cpu_jarvis%, cpu_claude%, mem_jarvis_MB, mem_claude_MB, gpu%, vram_MB) or None."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(HERE, "tools", "jarvis_usage.ps1"), "-Root", str(os.getpid()),
                            "-Seconds", str(seconds)], capture_output=True, text=True, timeout=40,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        f = (r.stdout or "").strip().splitlines()[-1].replace(",", "").split("|")
        return tuple(float(x or 0) for x in f[:6])
    except Exception as e:
        log.warning("Usage check failed: %s", e)
        return None


def aec_reporter():
    """Every 5 minutes: how much of the TV's sound the echo canceller removed (only when the TV played)."""
    n = 0
    while True:
        time.sleep(60)
        n += 1
        try:
            if AEC is not None:
                AEC.report(log_it=(n % 5 == 0))
        except Exception as e:
            log.warning("Echo report failed: %s", e)


def usage_logger():
    time.sleep(120)
    while True:
        u = measure_usage(5)
        if u:
            log.info("Usage: Jarvis CPU %.1f%%, Claude CPU %.1f%%, memory %.0f MB + %.0f MB (Claude), "
                     "GPU %.1f%%, video memory %.0f MB", *u)
        time.sleep(900)


_quick_rest = None   # the part of a two-part request ("X and Y") that still needs Claude


def quick_command(text: str):
    """Return a spoken reply if handled locally, or None to ask Claude. Handles "X and Y" too:
    each part runs in order; if a part can't be done locally, it and the rest go to Claude."""
    global _quick_rest
    _quick_rest = None
    parts = [x.strip(" ,.") for x in re.split(r",? (?:and then|and also|and|then)\s+|, then |; ", text.strip(" .!?"), flags=re.I)]
    parts = [x for x in parts if x]
    # only split when every later part is a command of its own; otherwise "and" is part of a title
    # or a sentence ("watch Law and Order", "remind me to call mum and buy milk")
    cmd_start = (r"(?:please |can you |could you |also |then )?(?:resume|pause|play|unpause|stop|full ?screen|exit|leave|"
                 r"turn|set|mute|unmute|next|skip|rewind|go back|fast forward|open|close|launch|start|move|switch|send|"
                 r"make|put|lock|subtitles|subs|volume|louder|quieter|bring|show|minimi[sz]e|maximi[sz]e)\b")
    if len(parts) > 1 and not all(re.match(cmd_start, x, re.I) for x in parts[1:]):
        parts = parts[:1]
    if len(parts) < 2:
        return _quick_command_one(text)
    replies = []
    for i, part in enumerate(parts):
        r = _quick_command_one(part)
        if r is None or r.startswith("__"):
            if i == 0:
                return _quick_command_one(text)   # nothing done yet: treat it as one request
            _quick_rest = " and ".join(parts[i:])
            break
        replies.append(r)
    said = " ".join(r.strip() for r in replies if r.strip())
    return said or " "


def take_quick_rest():
    global _quick_rest
    rest, _quick_rest = _quick_rest, None
    return rest


def _quick_command_one(text: str):
    t = text.lower().strip(" .!?")
    t = re.sub(r"^(?:jarvis,? |hey jarvis,? |vis,? |arvis,? )", "", t)   # (the end of "Jarvis" can sneak in)
    t = re.sub(r"\b(?:streamio|stream io|stremeo|extremio|x stremio)\b", "stremio", t)
    t = re.sub(r"^((?:can you |could you |please )?)(?:place|plays|plate|blay)\b", r"\1play", t)
    t = re.sub(r"^((?:can you |could you |please )?)(?:paul ?is|paul's|pauls|paws|pause is|pours|pose|pulls|paul)\s+"
               r"(?=(?:my|the|this|it|that)\b|(?:show|movie|music|song|video|episode|stremio|spotify)\b)", r"\1pause ", t)

    # "stop" after interrupting him: just stay quiet
    if re.fullmatch(r"(?:ok(?:ay)? |no |jarvis )?(?:stop|stop talking|never ?mind|cancel|cancel that|quiet|be quiet|"
                    r"shut up|hush|enough|that'?s enough|that'?s fine|forget it|nothing|no thanks)(?: please| jarvis)?", t):
        return " "
    if re.fullmatch(r"(?:thanks|thank you|cheers|thanks jarvis|thank you jarvis|good job|nice work|well done)(?: jarvis)?", t):
        return vary(THANKS_REPLIES)

    # shutting down / restarting the PC (asks first)
    if re.search(r"\b(?:cancel|abort|stop) (?:the )?(?:shut ?down|restart|reboot)\b", t):
        return "Cancelled, sir." if run_tool("power.ps1", "-Action", "cancel") else None
    if re.fullmatch(r"(?:please |can you |could you )?(?:shut ?down|turn off|power off|power down) (?:the |my )?(?:computer|pc|system|machine)(?: please)?|shut it all down", t):
        return "__CONFIRM__shutdown"
    if re.fullmatch(r"(?:please |can you |could you )?(?:restart|reboot) (?:the |my )?(?:computer|pc|system|machine)(?: please)?", t):
        return "__CONFIRM__restart"

    if re.fullmatch(r"(?:who am i|who is this|who's this|who's speaking|who is speaking|do you know who i am|do you know who this is|do you recogni[sz]e my voice|do you recogni[sz]e me)", t):
        if STATE.speaker:
            return f"You're {STATE.speaker['name']}, {STATE.title}."
        return "I don't recognise your voice yet. Say learn my voice and I'll get to know you."

    if re.search(r"\b(?:learn|train on|recogni[sz]e|remember) (?:my|me|to my) voice\b|\bvoice training\b|\bretrain (?:the |your )?wake ?word\b", t):
        return "__ENROLL__"

    # where Jarvis's own voice comes out
    m = re.fullmatch(r"(?:please |can you |could you |jarvis )?(?:(?:use|switch|move|put|send|change|set) "
                     r"(?:your|jarvis's|jarvis'?) (?:voice|audio|sound|output|speaker)s?(?: output)? (?:to|on|onto|through|over to)|"
                     r"(?:talk|speak|answer|reply) (?:to me )?(?:through|on|from|out of|over) ) ?(?:the |my )?(.+?)(?: speakers?| audio)?", t)
    if m:
        place = m.group(1).strip()
        global JARVIS_OUTPUT
        if place in ("default", "normal", "default output", "the default", "whatever's default", "usual"):
            JARVIS_OUTPUT = ""
        else:
            dev = OUTPUT_ALIASES.get(place) or OUTPUT_ALIASES.get(place + " speakers")
            if not dev:
                return f"I don't know a speaker called {place}, sir."
            JARVIS_OUTPUT = dev.split(" (")[0]
        save_pref("jarvis_output", JARVIS_OUTPUT)
        _last_out["name"] = "?"  # log the switch
        return "Very good, sir. I'll speak from here now." if JARVIS_OUTPUT else "I'll use the default output, sir."
    m = re.fullmatch(r"(?:please |can you |could you )?(?:speak|talk|be) (louder|quieter|softer|up|down)(?: please)?|"
                     r"(?:turn|make) (?:your voice|yourself) (louder|quieter|softer|up|down)(?: please)?|"
                     r"(?:your voice|you're|you are|you) (?:is |are )?(?:way |much |a bit |a little |really |so )?too (quiet|loud|soft)|"
                     r"(?:i can't|i cannot|can't) hear you|(?:raise|increase|lower|decrease) your (?:voice|volume)", t)
    if m:
        global VOICE_GAIN
        word = next((g for g in m.groups() if g), "")
        up = word in ("louder", "up", "quiet", "soft") or bool(re.search(r"hear you|raise your|increase your", t))
        VOICE_GAIN = round(min(4.0, VOICE_GAIN * 1.4) if up else max(0.5, VOICE_GAIN / 1.4), 2)
        save_pref("voice_gain", VOICE_GAIN)
        return "Is this better, sir?" if up else "Very well, sir. Quieter."
    if re.search(r"\bwhere (?:are you|is your voice) (?:coming from|playing|speaking)\b|\bwhich speakers? are you (?:on|using)\b", t):
        spk = jarvis_speaker()
        return f"I'm speaking through {spk.name.split(' (')[0]}, sir." if spk else "I'm on the default output, sir."

    if re.search(r"\bhow much (?:cpu|processor|gpu|graphics|memory|ram|resources?|power)\b.*\b(?:you|jarvis)\b|"
                 r"\b(?:your|jarvis'?s?) (?:cpu|gpu|memory|resource) (?:usage|use)\b|\bhow heavy are you\b", t):
        u = measure_usage(3)
        if not u:
            return "I couldn't measure that just now, sir."
        cj, cc, mj, mc, g, v = u
        return (f"About {cj + cc:.0f} percent of your processor and {g:.0f} percent of your graphics card right now, "
                f"with {(mj + mc) / 1024:.1f} gigabytes of memory and {v / 1024:.1f} of video memory.")

    # control Jarvis himself
    if re.fullmatch(r"(?:please |can you |could you )?(?:restart|reboot|reload|reset)(?: yourself| jarvis| your ?self)?(?: please)?", t):
        return "__RESTART__"
    if re.fullmatch(r"(?:please |can you |could you )?(?:shut ?down|turn off|exit|quit|close|power down|switch off)(?: yourself| jarvis| your ?self)(?: please)?|go offline|that'?s all for (?:now|today)", t):
        return "__EXIT__"

    if re.search(r"\bsteam\b.*\bdownload|\bdownload\w*\b.*\bsteam\b|\b(?:is|has) (?:my |the )?(?:game|update|download) "
                 r"(?:done|finished)|\bhow(?:'s| is) (?:the|my) download\b|\bdownload (?:status|progress)\b|"
                 r"\b(?:time|long|much)\b.*\b(?:left|remaining)\b.*\bdownload|\bdownload\b.*\b(?:left|remaining|done|finished)\b", t):
        out = run_python_tool("steam_downloads.py")
        if out:
            return out
    for handler in (timer_command, stremio_player_command, stremio_command, output_volume_command,
                    spotify_command, mixer_command, volume_command, media_command):
        r = handler(t)
        if r is not None:
            return r or " "  # " " = handled silently
    if re.search(r"\block (?:the |my )?(?:computer|pc|screen)\b", t):
        return "Locked." if run_tool("power.ps1", "-Action", "lock") else None
    if re.search(r"\b(?:turn|switch) off (?:the |my )?(?:screens?|monitors?|displays?)\b", t):
        return " " if run_tool("power.ps1", "-Action", "screenoff") else None
    # "close it", "minimize that": needs conversation context, so let Claude handle it
    if re.match(r"^(?:please |now |ok |okay |and )*\w+(?:\s+\w+)?\s+" + PRONOUNS + r"(?:\s+(?:up|down|again|too|as well))?$", t) \
            and not re.search(TV_WORDS, t) and not re.search(r"\b(desk|desktop|computer|pc)\b", t):
        return None
    tv = re.search(TV_WORDS, t) is not None
    desk = re.search(DESK_WORDS, t) is not None or re.search(r"\bback to (my )?(desk|normal)\b", t)
    audio = re.search(r"\b(audio|sound|output|volume)\b", t) is not None
    display = re.search(r"\b(display|screen|monitor|picture|video)\b", t) is not None

    # "minimize / maximize / restore <app>"
    m = re.match(r"^(?:please |can you |could you )?(minimi[sz]e|maximi[sz]e|restore|unminimi[sz]e|hide)\s+(?:the |my )?(.+)$", t)
    if m:
        verb = m.group(1)
        action = ("minimize" if verb.startswith("minimi") or verb == "hide"
                  else "maximize" if verb.startswith("maximi") else "restore")
        name = re.split(r"\s+and\s+|,", m.group(2))[0].strip()
        name = re.sub(r"\s+(?:app|application|window|program)$", "", name)
        if name and run_tool("window.ps1", "-Action", action, "-Name", name):
            return {"minimize": "Minimized.", "maximize": "Maximized.", "restore": "Done."}[action]
        return None

    # "close/quit <app>"
    m = re.match(r"^(?:please |can you |could you )?(?:close|quit|exit|shut down|kill)\s+(?:the |my )?(.+)$", t)
    if m:
        name = re.split(r"\s+and\s+|,", m.group(1))[0].strip()
        name = re.sub(r"\s+(?:app|application|window|program)$", "", name)
        if re.fullmatch(r"(?:full ?screen(?: mode)?|gamer mode|big picture(?: mode)?|windows?|the computer|computer|pc|"
                        r"everything|all|it|that|this|out of (?:it|this))", name):
            return None   # not an app ("exit full screen", "shut down windows")
        if name and run_tool("close_app.ps1", "-Name", name):
            return f"Closed {name}."
        return None

    # "launch/play/open/start <app or game> [on the tv] [and ...]"
    m = re.match(r"^(?:please |can you |could you |hey )?(?:launch|play|open|start|run|boot up|fire up|bring up|pull up|switch to|go to|show me)\s+(.+)$", t)
    if m and not re.fullmatch(r"(?:the |my )?(?:tv|t\.v\.|television|desk|desktop|computer|pc)", m.group(1)):
        name = re.split(r"\s+(?:on|onto|to)\s+(?:the |my )?(?:tv|t\.v\.|television)|\s+and\s+|,", m.group(1))[0]
        name = re.sub(r"^(?:up |the game |game |the |my )", "", name).strip()
        name = re.sub(r"\s+(?:app|application|window|program)$", "", name)
        if not name:
            return None
        strict = ["-Strict"] if re.match(r"^(?:please |can you |could you |hey )?(?:play|put on)\b", t) else []
        if tv:
            if not run_tool("open_app.ps1", "-Name", name, "-CheckOnly", *strict):
                return None   # not an app or game: don't switch your screens for nothing
            run_tool("set_display.ps1", "-Mode", "tv")
            wait_for_tv_audio(TV_AUDIO)
        if run_tool("open_app.ps1", "-Name", name, *strict):
            return f"Opening {name}" + (" on the TV." if tv else ".")
        if not tv and re.match(r"^(?:please |can you |could you )?(?:play|put on)\b", t) and os.path.exists(os.path.join(HERE, ".spotify_token")):
            ok, msg = run_spotify("play", m.group(1))  # "play bohemian rhapsody"
            if ok:
                return msg
        return None  # not found: let Claude figure it out

    # extend / duplicate (no TV or desk needed)
    if re.search(r"\bextend(ed)?\b", t):
        return "Displays extended." if run_tool("set_display.ps1", "-Mode", "extend") else None
    if re.search(r"\b(duplicate|mirror|clone)\b", t):
        return "Displays mirrored." if run_tool("set_display.ps1", "-Mode", "both") else None

    if tv and desk:
        return None  # ambiguous, let Claude decide
    if tv or desk:
        target = "tv" if tv else "pc"
        dev = TV_AUDIO if tv else DESK_AUDIO
        where = "the TV" if tv else "your desk"
        if audio and not display:
            return f"Audio's on {where}." if run_tool("set_audio.ps1", "-Name", dev) else None
        if display and not audio:
            return f"Screen's on {where}." if run_tool("set_display.ps1", "-Mode", target) else None
        if re.search(r"\b(volume|louder|quieter|percent|mute|unmute)\b|\d", t):
            return None   # a volume request, never a screen switch
        if re.search(r"\b(mode|switch|swap|move|go|back|everything|change|use|put|set|send|cast)\b", t) or re.fullmatch(r"(my |the )?(tv|desk|desktop|computer|pc)", t):
            ok = run_tool("set_display.ps1", "-Mode", target) and (
                wait_for_tv_audio(dev) if tv else run_tool("set_audio.ps1", "-Name", dev))
            return f"Switched to {where}." if ok else None
    return None


# ---- Claude: follow-up memory + streamed speech -------------------------------
class Conversation:
    session_id = None
    last_time = 0.0
    recent_actions = []  # quick commands done since Claude last heard from us

    @classmethod
    def active(cls) -> bool:
        return cls.session_id is not None and time.time() - cls.last_time < FOLLOWUP_WINDOW

    @classmethod
    def note_action(cls, text: str, reply: str) -> None:
        if time.time() - cls.last_time > FOLLOWUP_WINDOW:
            cls.recent_actions = []
        cls.recent_actions.append(f'User said "{text}" and Jarvis did it: {reply}')
        cls.recent_actions = cls.recent_actions[-5:]
        cls.last_time = time.time()


class Speaker:
    """Speaks sentences as they arrive: one thread renders speech, another plays it,
    so the next sentence is ready while the current one is still playing."""

    current = None  # the Speaker that's talking right now (for interrupting)

    def __init__(self):
        self.text_q: "queue.Queue" = queue.Queue()
        self.play_q: "queue.Queue" = queue.Queue()
        self.spoke = False
        self.cancelled = threading.Event()
        Speaker.current = self
        threading.Thread(target=self._render, daemon=True).start()
        threading.Thread(target=self._play, daemon=True).start()

    def say(self, sentence: str) -> None:
        if self.cancelled.is_set():
            return
        sentence = address(clean_for_speech(sentence))
        if sentence:
            self.spoke = True
            self.text_q.put(sentence)

    def cancel(self) -> None:
        """Stop talking immediately and drop anything not yet said."""
        self.cancelled.set()
        for q in (self.text_q, self.play_q):
            while True:
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    break
                if isinstance(item, tuple) and item[0] == "file":
                    try:
                        os.remove(item[1])
                    except OSError:
                        pass
        self.text_q.put(None)
        stop_playback()

    def _render(self):
        while True:
            sentence = self.text_q.get()
            if sentence is None:
                self.play_q.put(None)
                return
            if self.cancelled.is_set():
                continue
            try:
                self.play_q.put(("file", synth_to_file(sentence)))
            except Exception as e:
                log.warning("Voice failed: %s", e)
                self.play_q.put(("text", sentence))

    def _play(self):
        while True:
            item = self.play_q.get()
            if item is None:
                return
            kind, value = item
            try:
                if self.cancelled.is_set():
                    pass
                elif kind == "file":
                    play_file(value)
                else:
                    _speak_windows(value)
            except Exception as e:
                log.warning("Playback failed: %s", e)
            finally:
                if kind == "file":
                    try:
                        os.remove(value)
                    except OSError:
                        pass

    def finish(self, timeout: float = 120) -> None:
        """Wait until everything queued has been spoken."""
        self.text_q.put(None)
        done = threading.Event()

        def waiter():
            while not (self.text_q.empty() and self.play_q.empty()) and not self.cancelled.is_set():
                time.sleep(0.05)
            done.set()
        threading.Thread(target=waiter, daemon=True).start()
        done.wait(timeout)
        time.sleep(0.2)


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"[`*_#>|]", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)  # markdown links
    return re.sub(r"\s+", " ", text).strip()


SENTENCE_END = re.compile(r"(.+?[.!?])(\s+|$)", re.S)


SCREEN_WORDS = re.compile(
    r"\b(screen|monitor|on here|look at|looking at|see this|see that|read (?:this|that|it|me)|"
    r"this (?:error|window|page|message|popup|pop-up|thing|tab|video|game|menu|setting)|"
    r"what(?:'s| is) (?:this|that)|what does (?:this|that|it) say|which (?:button|option)|"
    r"where do i click|how do i (?:fix|get past) this)\b", re.I)


def take_screenshot():
    """Save a screenshot of the screen with the active window; return its path."""
    from PIL import ImageGrab
    import ctypes
    from ctypes import wintypes
    folder = os.path.join(HERE, "cache", "screens")
    os.makedirs(folder, exist_ok=True)
    # Jarvis's own cache: keep only the last 5 screenshots
    old = sorted(f for f in os.listdir(folder) if f.endswith(".png"))
    for f in old[:-4]:
        try:
            os.remove(os.path.join(folder, f))
        except OSError:
            pass
    bbox = None
    try:  # just the monitor that has the active window
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        mon = user32.MonitorFromWindow(hwnd, 2)

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            r = mi.rcMonitor
            bbox = (r.left, r.top, r.right, r.bottom)
    except Exception:
        bbox = None
    img = ImageGrab.grab(bbox=bbox, all_screens=True)
    img.thumbnail((1920, 1920))
    path = os.path.join(folder, time.strftime("screen_%Y%m%d_%H%M%S.png"))
    img.save(path)
    return path


def user_setup_note() -> str:
    """This user's own details (from config.json), so CLAUDE.md itself stays general."""
    bits = []
    if OWNER_NAME:
        bits.append(f"The usual user is {OWNER_NAME}.")
    if LOCATION:
        bits.append(f"They are in {LOCATION}: use that for weather, 'nearby' and local questions "
                    "unless they name another place.")
    devs = [f"{label} = \"{d}\"" for label, d in (("TV", TV_AUDIO), ("desk speakers", DESK_AUDIO),
            ("desk monitor's speakers", MONITOR_AUDIO), ("headphones", HEADPHONES_AUDIO)) if d]
    if devs:
        bits.append("Audio device names for -Device/-Name: " + ", ".join(devs) + ".")
    if JARVIS_OUTPUT:
        bits.append(f"Jarvis's own voice plays on \"{JARVIS_OUTPUT}\".")
    extra = CONFIG.get("notes_for_claude", "")
    if extra:
        bits.append(str(extra))
    return ("\n\nAbout this user's setup: " + " ".join(bits)) if bits else ""


class ClaudeSession:
    """One Claude Code process kept running between requests, so there's no start-up
    wait and it remembers the conversation. Replaced with a fresh one after
    FOLLOWUP_WINDOW seconds of quiet (new topic, clean memory)."""

    isolate = True  # ignore the user's personal Claude Code settings (their hooks pop up notifications)

    def __init__(self, claude: str, model: str = None):
        self.claude = claude
        self.model = model or CLAUDE_MODEL
        self.proc = None
        self.events: "queue.Queue" = queue.Queue()
        self.lock = threading.Lock()
        self.last_used = 0.0
        self.has_context = False
        self.failures = 0
        threading.Thread(target=self._housekeeping, daemon=True).start()

    def _spawn(self):
        self._kill()
        self.events = queue.Queue()
        args = [self.claude, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                *(["--setting-sources", "project,local"] if ClaudeSession.isolate else []),
                "--verbose", "--include-partial-messages", "--model", self.model,
                "--append-system-prompt",
                "Your replies are spoken aloud. Reply in ONE short sentence (max ~15 words). "
                "Never explain what you checked, caveats, or offer further actions. "
                "If the request is a fragment that doesn't make sense on its own, do nothing "
                "and reply only: Sorry sir, I didn't catch that." + user_setup_note()]
        self.proc = subprocess.Popen(
            args, cwd=HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.has_context = False
        self.last_used = time.time()
        proc, events = self.proc, self.events

        def reader():
            for line in proc.stdout:
                line = line.strip()
                if line:
                    try:
                        events.put(json.loads(line))
                    except ValueError:
                        pass
            events.put({"type": "_eof"})

        def err_reader():
            for line in proc.stderr:
                if line.strip():
                    log.info("claude: %s", line.strip()[:300])
                    if "setting-sources" in line and ("unknown" in line.lower() or "error" in line.lower()):
                        log.warning("This Claude Code doesn't support --setting-sources; using all settings")
                        ClaudeSession.isolate = False

        threading.Thread(target=reader, daemon=True).start()
        threading.Thread(target=err_reader, daemon=True).start()
        log.info("Claude session started (%s, pid %s)", self.model, proc.pid)

    def _kill(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
            except Exception:
                pass
            try:
                self.proc.kill()
            except Exception:
                pass
        self.proc = None

    def warm(self):
        """Start a fresh process in the background so the next request is instant."""
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._spawn()

    def _housekeeping(self):
        while True:
            time.sleep(10)
            if self.lock.locked():
                continue
            idle = time.time() - self.last_used
            dead = self.proc is None or self.proc.poll() is not None
            if (self.has_context and idle > FOLLOWUP_WINDOW) or (dead and self.failures < 3):
                with self.lock:
                    log.info("Fresh Claude session (idle %.0fs)", idle)
                    Conversation.recent_actions = []
                    self._spawn()

    def ask(self, prompt: str, speaker: "Speaker") -> str:
        with self.lock:
            for attempt in (1, 2):
                if self.proc is None or self.proc.poll() is not None:
                    self._spawn()
                reply, ok = self._turn(prompt, speaker)
                if ok:
                    self.failures = 0
                    return reply
                self.failures += 1
                log.warning("Claude session failed (attempt %d), restarting it", attempt)
                self._kill()
                if speaker.spoke:
                    break
            return ""

    def _turn(self, prompt: str, speaker: "Speaker"):
        msg = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": prompt}]}}
        try:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()
        except Exception as e:
            log.warning("Could not send to Claude: %s", e)
            return "", False
        self.has_context = True
        deadline = time.time() + CLAUDE_TIMEOUT
        buffer, full, result_text = "", [], ""
        streamed = False

        def flush_sentences(final=False):
            nonlocal buffer
            while True:
                m = SENTENCE_END.match(buffer)
                if not m or (m.end() == len(buffer) and not final and not m.group(2)):
                    break
                speaker.say(m.group(1))
                buffer = buffer[m.end():]
            if final and buffer.strip():
                speaker.say(buffer)
                buffer = ""

        while True:
            if speaker.cancelled.is_set():
                # you cut him off: stop this answer for real, so your next question isn't stuck behind it
                log.info("Interrupted: dropping the rest of Claude's answer")
                self._kill()
                return "".join(full).strip(), True
            try:
                ev = self.events.get(timeout=min(0.3, max(0.05, deadline - time.time())))
            except queue.Empty:
                if time.time() < deadline:
                    continue
                log.error("Claude timed out")
                speaker.say("Sorry, sir, that's taking too long.")
                return "", False
            etype = ev.get("type")
            if etype == "_eof":
                flush_sentences(final=True)
                return "".join(full).strip(), bool(full)
            if etype == "stream_event":
                inner = ev.get("event", {})
                itype = inner.get("type")
                if itype == "content_block_delta" and inner.get("delta", {}).get("type") == "text_delta":
                    chunk = inner["delta"].get("text", "")
                    buffer += chunk
                    full.append(chunk)
                    streamed = True
                    flush_sentences()
                elif itype in ("content_block_stop", "message_stop"):
                    flush_sentences(final=True)
                elif itype == "message_start":
                    streamed = False
            elif etype == "assistant":
                for block in ev.get("message", {}).get("content", []):
                    if block.get("type") == "tool_use":
                        inp = block.get("input", {}) or {}
                        detail = inp.get("command") or inp.get("file_path") or inp.get("pattern") or json.dumps(inp)[:200]
                        log.info("Claude used %s: %s", block.get("name"), str(detail)[:300])
                if not streamed:
                    for block in ev.get("message", {}).get("content", []):
                        if block.get("type") == "text" and block.get("text"):
                            speaker.say(block["text"])
                            full.append(block["text"])
                streamed = False
            elif etype == "result":
                result_text = ev.get("result") or ""
                u = ev.get("usage") or {}
                log.info("Claude usage (%s): input %s, cached %s, cache-write %s, output %s, %.1fs%s",
                         self.model, u.get("input_tokens"), u.get("cache_read_input_tokens"),
                         u.get("cache_creation_input_tokens"), u.get("output_tokens"),
                         (ev.get("duration_ms") or 0) / 1000,
                         f", ~${ev['total_cost_usd']:.4f} API-equivalent" if ev.get("total_cost_usd") else "")
                flush_sentences(final=True)
                reply = "".join(full).strip() or result_text.strip()
                if not speaker.spoke and reply:
                    speaker.say(reply)
                if ev.get("is_error") and not reply:
                    speaker.say("Sorry, sir, something went wrong on my end.")
                return reply, True


SESSION = None        # fast model (set in main())
_last_exchange = {}   # {"model", "q", "a", "t"}: the last thing Claude was asked and answered
SMART_SESSION = None  # smarter model, for questions that need thinking
_last_smart = 0.0

SMART_WORDS = re.compile(
    r"\b(why|explain|how (?:does|do|did|can|could|should|would|much|many|long|far)|what(?:'s| is) the difference|"
    r"should i|would you|recommend|suggest|advice|advise|plan|help me|figure out|compare|versus|vs|"
    r"think (?:about|hard|it through)|research|look into|summari[sz]e|write|draft|calculate|"
    r"pros and cons|best way|what do you think|opinion|is it worth|worth it)\b", re.I)


def wants_smart(text: str) -> bool:
    if SMART_WORDS.search(text) or SCREEN_WORDS.search(text):
        return True
    if len(text.split()) > 18:
        return True
    # a follow-up to a recent "smart" conversation stays smart
    return time.time() - _last_smart < 120


def situation() -> str:
    """What's going on right now, so Claude understands 'this', 'it', 'the show'..."""
    lines = [time.strftime("Now: %A %B %d, %I:%M %p")]
    try:
        import ctypes
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(300)
        u.GetWindowTextW(h, buf, 300)
        if buf.value:
            lines.append(f"Active window: {buf.value}")
    except Exception:
        pass
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(HERE, "tools", "context.ps1")], cwd=HERE, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=6,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        lines += [l.strip() for l in (r.stdout or "").splitlines() if l.strip()]
    except Exception as e:
        log.info("Situation check failed: %s", e)
    return "\n".join(lines)


def start_situation():
    """Start gathering the situation in the background; returns (thread, box)."""
    box = {}
    if not SITUATION_AWARENESS:
        return None, box
    th = threading.Thread(target=lambda: box.setdefault("v", situation()), daemon=True)
    th.start()
    return th, box


def ask_claude(claude: str, text: str, speaker: "Speaker", ctx=None) -> str:
    """Send a request to the right Claude session, speaking as it answers."""
    global SESSION, SMART_SESSION, _last_smart
    ctx_thread, ctx_box = ctx if ctx else start_situation()
    prompt = text
    if SCREEN_WORDS.search(text):
        try:
            shot = take_screenshot()
            log.info("Screenshot for Claude: %s", shot)
            prompt = (f"(A screenshot of the user's screen right now is at {shot} - "
                      "open it with the Read tool to see what they mean.)\n\n" + prompt)
        except Exception as e:
            log.warning("Screenshot failed: %s", e)
    if Conversation.recent_actions:
        prompt = ("(Context, already done since we last spoke: "
                  + " | ".join(Conversation.recent_actions) + ")\n\n" + prompt)
        Conversation.recent_actions = []
    if ctx_thread is not None:
        ctx_thread.join(timeout=6)
        if ctx_box.get("v"):
            prompt = "(Current situation, for reference only:\n" + ctx_box["v"] + ")\n\n" + prompt
    who = STATE.speaker
    if who and not who.get("owner"):
        prompt = (f"(The person speaking now is {who['name']}, recognised by voice"
                  + (f", not {owner_name()}" if owner_name() else "")
                  + f". Address them as {STATE.title}.)\n\n" + prompt)
    elif not who and STATE.title != "sir":
        prompt = ("(The person speaking now sounds like a woman Jarvis doesn't know: "
                  "address her as ma'am, not sir.)\n\n" + prompt)
    smart = wants_smart(text)
    if smart:
        _last_smart = time.time()
        if SMART_SESSION is None:
            SMART_SESSION = ClaudeSession(claude, SMART_MODEL)
        session = SMART_SESSION
    else:
        if SESSION is None:
            SESSION = ClaudeSession(claude)
        session = SESSION
    # If the other model handled the last exchange, give this one a short hand-off so
    # follow-ups ("and how long would that take?") still make sense. ~30-60 tokens.
    le = _last_exchange
    if le and le.get("model") != session.model and time.time() - le.get("t", 0) < FOLLOWUP_WINDOW:
        q = le["q"][:200]
        a = (le.get("a") or "")[:250]
        prompt = f'(Just before this, the user asked: "{q}" and was told: "{a}")\n\n' + prompt
    log.info("Request (%s): %s", session.model, text)
    reply = session.ask(prompt, speaker)
    _last_exchange.clear()
    _last_exchange.update({"model": session.model, "q": text, "a": reply or "", "t": time.time()})
    if not reply and not speaker.spoke:
        speaker.say("Sorry, sir, something went wrong on my end.")
    Conversation.last_time = time.time()
    session.last_used = time.time()
    log.info("Reply: %s", reply)
    return reply


_mutex = None


def _download_whisper(name: str) -> None:
    try:
        from faster_whisper import download_model
        log.info("Downloading speech model %s in the background...", name)
        download_model(name)
        log.info("Speech model %s downloaded; it'll be used after the next restart", name)
    except Exception as e:
        log.warning("Couldn't download %s: %s", name, e)


def load_whisper():
    """Speech recognition: best model on the graphics card, then smaller backups. Loads
    from the local cache so startup never waits on the internet; a missing best model is
    downloaded in the background for next time."""
    attempts = []
    if WHISPER_DEVICE in ("auto", "cuda") and not LIGHT_MODE:
        attempts.append((WHISPER_MODEL_GPU, "cuda", "float16"))
        attempts.append((WHISPER_MODEL_GPU_BACKUP, "cuda", "float16"))
    attempts.append((WHISPER_MODEL, "cpu", "int8"))
    last = None
    for name, device, compute in attempts:
        for local_only in (True, False):
            if not local_only and name == WHISPER_MODEL_GPU:
                threading.Thread(target=_download_whisper, args=(name,), daemon=True).start()
                break  # don't block startup on the big download
            try:
                t = time.time()
                m = WhisperModel(name, device=device, compute_type=compute, local_files_only=local_only)
                if device == "cuda":  # make sure the GPU really works before trusting it
                    list(m.transcribe(np.zeros(RATE, dtype=np.float32), language="en")[0])
                log.info("Speech recognition: %s on %s (%.1fs)", name, device, time.time() - t)
                return m
            except Exception as e:
                last = e
                log.info("Whisper %s on %s (local_only=%s) unavailable: %s", name, device, local_only, e)
    raise RuntimeError(f"No speech recognition model could load: {last}")


# Names Jarvis should expect - nudges the recognizer toward "Stremio" over "Streamio".
# (Source: faster-whisper's hotwords are a soft prompt, so keep them to names.)
BASE_HOTWORDS = ["Jarvis", "Stremio", "Spotify", "Steam", "Discord", "Firefox"] + EXTRA_HOTWORDS
# Example phrasing, given as the "previous text" so short commands come out right.
INITIAL_PROMPT = ("Hey Jarvis, pause my show. Resume my show. Next episode. What's the weather like? "
                  "Set the volume to 30. Play Bohemian Rhapsody by Queen on the TV. Movie time.")

# Common commands, for correcting near-misses like "Paul is my show".
KNOWN_COMMANDS = [
    "pause my show", "resume my show", "pause the movie", "resume the movie", "next episode",
    "skip ahead", "rewind a bit", "full screen", "pause", "play", "resume", "next song", "previous song",
    "pause the music", "resume the music", "what's the weather like",
    "restart yourself", "learn my voice", "switch to my tv", "switch to my desktop", "turn it up",
    "turn it down", "mute", "unmute", "what's this song", "shuffle my liked songs", "play my liked songs",
    "lock the computer", "turn off the screens", "cancel my timer", "how long is left on my timer",
    "shut down the computer", "cancel shutdown", "never mind", "thank you",
]


def hotwords() -> str:
    words = list(BASE_HOTWORDS)
    try:
        with open(os.path.join(HERE, "app_overrides.json"), encoding="utf-8-sig") as f:
            words += [k for k in json.load(f) if not k.startswith("_")]
    except Exception:
        pass
    seen, out = set(), []
    for w in words:
        if w.lower() not in seen:
            seen.add(w.lower())
            out.append(w)
    return ", ".join(out)


def transcribe(whisper, audio: np.ndarray) -> str:
    segments, _ = whisper.transcribe(
        audio.astype(np.float32) / 32768.0, language="en", vad_filter=True,
        hotwords=hotwords(), initial_prompt=INITIAL_PROMPT, beam_size=5, temperature=0.0,
        condition_on_previous_text=False)
    kept = []
    for seg in segments:
        # Whisper's own confidence: drop segments it thinks are not speech / pure guesses
        # (this is what TV dialogue fragments usually look like)
        if seg.no_speech_prob > 0.6 and seg.avg_logprob < -0.5:
            log.info("Dropped as not speech: %r (no_speech %.2f, logprob %.2f)", seg.text, seg.no_speech_prob, seg.avg_logprob)
            continue
        if seg.avg_logprob < -1.0:
            log.info("Dropped as unsure: %r (logprob %.2f)", seg.text, seg.avg_logprob)
            continue
        kept.append(seg.text)
    text = " ".join(kept).strip()
    # Whisper sometimes echoes the example prompt back when it hears nothing
    if text and text.lower().strip(" .") in INITIAL_PROMPT.lower():
        if len(text.split()) > 4:
            return ""
    return text


COMMAND_WORDS = {
    "play", "pause", "resume", "stop", "start", "on", "off", "up", "down", "in", "out", "exit", "leave", "not", "no",
    "don't", "lock", "unlock", "mute", "unmute", "next", "previous", "last", "back", "forward", "tv", "pc", "desktop",
    "desk", "monitor", "screen", "screens", "show", "movie", "music", "song", "track", "episode", "one", "timer",
    "reminder", "cancel", "open", "close", "shut", "shutdown", "restart", "louder", "quieter", "full", "yes",
}


def correct_command(text: str) -> str:
    """Snap a short, slightly-misheard command to the command it almost certainly was."""
    import difflib
    t = re.sub(r"[^a-z' ]", "", text.lower()).strip()
    t = re.sub(r"^(?:hey jarvis|jarvis)\s*", "", t)
    if not t or len(t.split()) > 6:
        return text
    phrases = list(KNOWN_COMMANDS)
    try:
        for name, r in load_routines().items():
            phrases += [name] + list(r.get("phrases", []))
    except Exception:
        pass
    phrases = [p.lower() for p in phrases]
    if t in phrases:
        return text
    best = difflib.get_close_matches(t, phrases, n=1, cutoff=0.8)
    if best:
        # never swap a real command word you actually said ("play" -> "pause", "pc" -> "tv")
        lost = set(t.split()) - set(best[0].split())
        if lost & COMMAND_WORDS:
            log.info("Not correcting %r to %r (would change %s)", text, best[0], ", ".join(sorted(lost & COMMAND_WORDS)))
            return text
        log.info("Corrected %r -> %r", text, best[0])
        return best[0]
    return text


def single_instance(wait_seconds: float = 0) -> bool:
    """Return False if another Jarvis is already running."""
    import ctypes
    global _mutex
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    deadline = time.time() + wait_seconds
    while True:
        _mutex = k32.CreateMutexW(None, False, "Local\\JarvisVoiceAssistant")
        if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
            return True
        k32.CloseHandle(_mutex)
        _mutex = None
        if time.time() >= deadline:
            return False
        time.sleep(0.5)


def release_instance() -> None:
    import ctypes
    global _mutex
    if _mutex:
        ctypes.WinDLL("kernel32").CloseHandle(_mutex)
        _mutex = None


# ---- wake word verifier: learns your voice (and the TV's false alarms) -----------
import collections  # noqa: E402
import wave  # noqa: E402

WAKE_CLIPS = os.path.join(HERE, "cache", "wake_clips")
VERIFIER_PATH = os.path.join(HERE, "cache", "wake_verifier.pkl")
VERIFIER_THRESHOLD = 0.3     # base score that makes the verifier take a look (lower = more sensitive to you)
RETRAIN_EVERY = 10           # retrain after this many new clips
_clips_since_train = 0
_enrolling = False
_reload_wake = threading.Event()
_train_lock = threading.Lock()


def _hey_jarvis_onnx() -> str:
    import openwakeword
    folder = os.path.join(os.path.dirname(openwakeword.__file__), "resources", "models")
    for f in os.listdir(folder):
        if f.startswith("hey_jarvis") and f.endswith(".onnx"):
            return os.path.join(folder, f)
    raise FileNotFoundError("hey_jarvis model not found")


def make_wake_model():
    base = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
    if not os.path.exists(VERIFIER_PATH):
        return base
    try:
        key = list(base.models.keys())[0]
        m = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx",
                  custom_verifier_models={key: VERIFIER_PATH}, custom_verifier_threshold=VERIFIER_THRESHOLD)
        log.info("Wake word: using your voice verifier")
        return m
    except Exception as e:
        log.warning("Couldn't load wake verifier, using the plain model: %s", e)
        return base


def save_clip(kind: str, audio: np.ndarray, tag: str = "") -> None:
    """kind = 'pos' (you saying Hey Jarvis), 'neg' (TV / false alarms / other speech)."""
    global _clips_since_train
    folder = os.path.join(WAKE_CLIPS, kind)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, time.strftime("%Y%m%d_%H%M%S") + (f"_{tag}" if tag else "") + ".wav")
    try:
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(audio.astype(np.int16).tobytes())
        files = sorted(os.listdir(folder))
        for old in files[:-150]:  # keep the newest 150 of each kind (Jarvis's own cache)
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
        _clips_since_train += 1
        if _clips_since_train >= RETRAIN_EVERY and not _enrolling:
            threading.Thread(target=train_verifier, daemon=True).start()
    except Exception as e:
        log.warning("Couldn't save wake clip: %s", e)


def train_verifier(wait: bool = False) -> bool:
    """Train (or retrain) the verifier from saved clips. Returns True if a new one is ready.
    wait=True: if a background training is running, wait for it and then train again."""
    global _clips_since_train
    if not _train_lock.acquire(blocking=wait, timeout=120 if wait else -1):
        return False
    try:
        def wavs(kind):
            d = os.path.join(WAKE_CLIPS, kind)
            return sorted(os.path.join(d, f) for f in os.listdir(d) if f.endswith(".wav")) if os.path.isdir(d) else []
        pos, neg = wavs("pos"), wavs("neg")
        if len(pos) < 3 or len(neg) < 3:
            log.info("Wake verifier: not enough clips yet (%d of you, %d other)", len(pos), len(neg))
            return False
        import io
        import openwakeword
        tmp = VERIFIER_PATH + ".tmp"
        t = time.time()
        # Jarvis has no console window; give the trainer's progress bars somewhere to write
        if sys.stderr is None:
            sys.stderr = io.StringIO()
        if sys.stdout is None:
            sys.stdout = io.StringIO()
        openwakeword.train_custom_verifier(positive_reference_clips=pos, negative_reference_clips=neg,
                                           output_path=tmp, model_name=_hey_jarvis_onnx(),
                                           inference_framework="onnx")
        os.replace(tmp, VERIFIER_PATH)
        _clips_since_train = 0
        _reload_wake.set()
        log.info("Wake verifier trained on %d clips of you and %d others (%.1fs)", len(pos), len(neg), time.time() - t)
        return True
    except Exception as e:
        log.warning("Wake verifier training failed: %s", e)
        return False
    finally:
        _train_lock.release()


def clip_score(audio: np.ndarray) -> float:
    """Highest plain 'hey jarvis' score in a clip (to check enrollment recordings)."""
    m = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
    best = 0.0
    padded = np.concatenate([np.zeros(CHUNK * 5, dtype=np.int16), audio, np.zeros(CHUNK * 5, dtype=np.int16)])
    for i in range(0, len(padded) - CHUNK + 1, CHUNK):
        best = max(best, max(m.predict(padded[i:i + CHUNK]).values()))
    return best


def record_seconds(listener, seconds: float) -> np.ndarray:
    listener.flush()
    frames = [listener.read() for _ in range(int(seconds * RATE / CHUNK))]
    return np.concatenate(frames)


def enroll_voice(listener, whisper=None, noise_floor=300.0) -> None:
    """'Hey Jarvis, learn my voice': who are you, sir or ma'am, then the wake word and a few
    sentences, which teach both the wake word check and voice recognition."""
    global _enrolling
    _enrolling = True
    try:
        _enroll_voice(listener, whisper, noise_floor)
    finally:
        _enrolling = False


def _ask(listener, whisper, noise_floor, question):
    speak(question)
    listener.flush()
    audio = record_request(listener, noise_floor)
    if audio.size == 0 or whisper is None:
        return "", audio
    text = transcribe(whisper, audio) or ""
    log.info("Enrollment answer: %r", text)
    return text, audio


def _parse_name(text):
    t = re.sub(r"[^A-Za-z' -]", " ", text).strip()
    m = re.search(r"(?:my name is|my name's|name's|this is|i'm|i am|it's|it is|call me|it's me)\s+([A-Za-z'-]+)", t, re.I)
    words = [w for w in t.split() if w.lower() not in ("hey", "jarvis", "um", "uh", "hi", "hello", "oh")]
    name = m.group(1) if m else (words[0] if 0 < len(words) <= 2 else (words[-1] if words else ""))
    return name.strip("'-").capitalize()


def _enroll_voice(listener, whisper, noise_floor) -> None:
    people = load_voices()["people"]
    name, person = "", None
    for question in ("Of course. Who am I speaking with?", "Sorry, I didn't catch your name. Who is this?"):
        answer, _ = _ask(listener, whisper, noise_floor, question)
        name = _parse_name(answer)
        if name:
            break
    if not name:
        name = "Guest"
    import difflib
    person = next((p for p in people if p["name"].lower() == name.lower()), None) or next(
        (p for p in people if difflib.SequenceMatcher(None, p["name"].lower(), name.lower()).ratio() >= 0.6), None)
    if person:
        name = person["name"]   # (speech recognition often misspells names)
    if person:
        title = person.get("title", "sir")
    else:
        STATE.title = "sir"
        answer, audio = _ask(listener, whisper, noise_floor, f"Pleasure, {name}. Shall I call you sir, or ma'am?")
        a = answer.lower()
        if re.search(r"\b(?:ma'?am|mam|madam|mom|mum|miss|maim|mem)\b", a):
            title = "ma'am"
        elif re.search(r"\b(?:sir|sur|mister)\b", a):
            title = "sir"
        else:
            hz = voice_pitch(audio) if audio.size else 0
            title = "ma'am" if hz >= FEMALE_PITCH_HZ else "sir"
    STATE.title = title
    voice_clips = []
    speak(f"Very good, {name}. After each beep, say Hey Jarvis, just as you normally would. Six times.")
    got, tries = 0, 0
    while got < 6 and tries < 10:
        tries += 1
        time.sleep(0.3)
        winsound.Beep(880, 150)
        clip = record_seconds(listener, 2.2)
        sc = clip_score(clip)
        log.info("Enrollment take %d: score %.2f", tries, sc)
        if sc >= 0.3:
            save_clip("pos", clip, "enroll")
            voice_clips.append(clip)
            got += 1
        else:
            speak("Didn't quite get that one. Again, please.")
    speak("Thank you. Now say a sentence or two, the sort of thing you'd ask me, after the beep.")
    for _ in range(2):
        winsound.Beep(660, 150)
        clip = record_seconds(listener, 5)
        save_clip("neg", clip, "yourspeech")
        voice_clips.append(clip)
    speak("One moment while I learn your voice.")
    embs = [e for e in (voice_embedding(c) for c in voice_clips) if e is not None]
    if embs:
        with _voices_lock:
            new = [np.round(e, 4).tolist() for e in embs]
            if person:
                person["embeddings"] = (person["embeddings"] + new)[-40:]
                person["title"] = title
            else:
                person = {"name": name, "title": title, "owner": not people, "embeddings": new}
                people.append(person)
            save_voices()
        STATE.speaker = person
        log.info("Learned %s's voice (%d samples, %s)", name, len(embs), title)
    if train_verifier(wait=True):
        speak(f"Done, {name}. I know your voice now.")
    else:
        speak(f"I'll recognise your voice now, {name}, though the wake word training didn't work.")



def main():
    log.info("Starting Jarvis")
    set_status("Starting")
    claude = find_claude()
    wake = make_wake_model()
    whisper = load_whisper()
    if SPEAKER_ID and load_voices()["people"]:
        threading.Thread(target=lambda: voice_embedding(np.zeros(RATE * 2, dtype=np.float32)), daemon=True).start()
    if not os.path.exists(VERIFIER_PATH):
        threading.Thread(target=train_verifier, daemon=True).start()  # if enough clips were collected
    if TTS_ENGINE == "kokoro":
        try:
            get_kokoro()
        except Exception as e:
            log.warning("Kokoro unavailable, using backup voice: %s", e)
    wake_phrases = prepare_phrases(WAKE_REPLIES or ([WAKE_REPLY] if WAKE_REPLY else []), "wake reply")
    working_phrases = prepare_phrases(WORKING_REPLIES or ([WORKING_REPLY] if WORKING_REPLY else []), "working reply")
    global SESSION, _timer_thread
    if _timer_thread is None:
        _timer_thread = threading.Thread(target=timer_loop, daemon=True)
        _timer_thread.start()
    SESSION = ClaudeSession(claude)
    threading.Thread(target=SESSION.warm, daemon=True).start()  # ready before you need it
    global SMART_SESSION
    SMART_SESSION = ClaudeSession(claude, SMART_MODEL)
    threading.Thread(target=SMART_SESSION.warm, daemon=True).start()
    start_aec()
    global ECHO
    if ECHO_GUARD and ECHO is None:
        try:
            import soundcard  # noqa: F401
            ECHO = EchoGuard(echo_devices())
        except ImportError:
            log.info("Installing soundcard for the echo guard")
            subprocess.run([sys.executable, "-m", "pip", "install", "soundcard"], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                import soundcard  # noqa: F401
                ECHO = EchoGuard(echo_devices())
            except Exception as e:
                log.warning("Echo guard unavailable: %s", e)
    listener = Listener()
    listener.start()
    noise_floor = 200.0
    worker = None  # background thread answering through Claude
    wake_hist = []  # recent wake-word scores (one per 80 ms frame)
    recent_audio = collections.deque(maxlen=30)  # last ~2.4 s the wake model heard (for training clips)
    log.info("Mode: %s", "gaming (processor only, no video memory)" if LIGHT_MODE else "normal (graphics card)")
    if not QUIET_START:
        speak("Jarvis online.")
    listener.flush()
    wake.reset()
    for _ in range(15):
        wake.predict(np.zeros(CHUNK, dtype=np.int16))
    log.info("Listening for wake word")
    set_status("Listening")

    near_peak = 0.0   # highest wake score in the current burst of sound (for "almost woke" in the log)
    while True:
        if _reload_wake.is_set():
            _reload_wake.clear()
            wake = make_wake_model()
            wake_hist.clear()
        chunk = listener.read()
        recent_audio.append(chunk)
        if STATE.paused or STATE.in_call:
            want = "Paused" if STATE.paused else "In a call"
            if STATE.status != want:
                set_status(want)
            continue
        if STATE.status in ("Paused", "In a call"):
            wake.reset()
            set_status("Listening")
        level = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
        noise_floor = 0.98 * noise_floor + 0.02 * level
        score = max(wake.predict(chunk).values())
        wake_hist.append(score)
        if len(wake_hist) > WAKE_WINDOW:
            wake_hist.pop(0)
        hits = sum(1 for x in wake_hist if x >= WAKE_THRESHOLD)
        tv_on = listener.last_ref > 500
        strong = score >= (WAKE_STRONG_TV if tv_on else WAKE_STRONG)
        if score >= 0.15:
            near_peak = max(near_peak, score)
        if hits < WAKE_FRAMES and not strong:
            if near_peak and score < 0.05 and not any(x >= 0.15 for x in wake_hist):
                if near_peak >= 0.3:   # it sounded a bit like "Hey Jarvis" but not enough
                    log.info("Almost woke (peak %.2f%s)", near_peak, ", TV playing" if tv_on else "")
                near_peak = 0.0
            if score < WAKE_THRESHOLD and hits == 1 and wake_hist[0] >= WAKE_THRESHOLD and max(wake_hist) >= 0.9:
                log.info("Ignored a brief wake-like sound (peak %.2f)", max(wake_hist))
            continue
        scores = {"hey_jarvis": max(wake_hist)}
        near_peak = 0.0
        wake_hist.clear()
        wake_clip = np.concatenate(list(recent_audio))
        if ECHO is not None:
            time.sleep(0.25)  # let the loopback listener catch up
            if ECHO.recent():
                log.info("Ignored wake word (%.2f): it came from %s", scores["hey_jarvis"], ECHO.last_source)
                save_clip("neg", wake_clip, "tv")  # teach the verifier what the TV sounds like
                wake.reset()
                continue

        if scores["hey_jarvis"] < WAKE_STRONG and load_voices()["people"]:
            # a less-than-certain "Hey Jarvis" must at least sound like someone Jarvis knows
            # (yours scores ~0.5-0.8 on the wake word alone; TV and noise ~0.2-0.3)
            who, sim = identify_voice(wake_clip[-RATE * 3 // 2:])
            if sim < WAKE_VOICE_MIN:
                log.info("Ignored a wake-like sound (%.2f%s): not a voice I know (%.2f)",
                         scores["hey_jarvis"], ", TV playing" if tv_on else "", sim)
                wake.reset()
                continue

        log.info("Wake word detected (%.2f)", max(scores.values()))
        if worker is not None and worker.is_alive() and Speaker.current is not None:
            log.info("Interrupted Jarvis")
            Speaker.current.cancel()  # "Hey Jarvis" while he's talking cuts him off
        set_status("Hearing you")
        set_title_from_voice(wake_clip[-RATE * 3 // 2:], "wake word")
        lead = keeps_talking(listener) if NO_PAUSE_COMMANDS else None   # (also the natural pause before "Yes, sir?")
        if lead is not None:
            log.info("You carried straight on: no greeting")
            audio = record_request(listener, noise_floor, lead=lead)
        else:
            acknowledge(pick_phrase(wake_phrases))
            listener.flush()  # don't record Jarvis's own "Yes, sir?"
            audio = record_request(listener, noise_floor)
        if audio.size == 0:
            save_clip("neg", wake_clip, "nospeech")  # nobody spoke: most likely a false alarm
            winsound.Beep(440, 120)
            wake.reset()
            listener.flush()
            set_status("Listening")
            continue

        set_title_from_voice(np.concatenate([wake_clip[-RATE * 3 // 2:], audio]), "request")
        text = transcribe(whisper, audio)
        log.info("Heard: %r", text)
        if text:
            text = correct_command(text)
        if text:
            if STATE.speaker or not load_voices()["people"]:
                save_clip("pos", wake_clip, "you")      # a real "Hey Jarvis" from someone Jarvis knows
            if len(text.split()) >= 3:
                save_clip("neg", audio[: RATE * 6], "speech")  # your other speech (not the wake word)
        if not text:
            speak(vary(NOT_CAUGHT_REPLIES))
        else:
            set_status("Working")
            reply = None
            stranger = UNKNOWN_VOICES != "full" and STATE.speaker is None and bool(load_voices()["people"])
            routine = find_routine(text)
            if stranger and routine and any(("power" in st or "claude" in st) for st in routine[1].get("steps", [])):
                log.info("Unknown voice asked for routine %r: not allowed", routine[0])
                speak("I don't recognise your voice, so I can't do that. Say learn my voice first.")
                routine, text = None, ""
            if routine:
                try:
                    reply = run_routine(routine[0], routine[1], claude) or None
                    Conversation.note_action(text, f"ran the '{routine[0]}' routine")
                    if reply:
                        speak(reply)
                except Exception as e:
                    log.warning("Routine failed: %s", e)
                    speak("Sorry, sir, that routine hit a snag.")
                text = ""  # handled
            try:
                reply = quick_command(text) if text else None
            except Exception as e:
                log.warning("Quick command failed: %s", e)
            rest = take_quick_rest()
            if rest:   # first part done here, the rest needs Claude
                log.info("Did part locally (%s); asking Claude: %s", (reply or "").strip() or "silently", rest)
                if reply and reply.strip():
                    speak(reply)
                Conversation.note_action(text, reply or "done")
                text, reply = rest, None
            if stranger and text and (reply is None or reply.startswith("__CONFIRM__")):
                log.info("Unknown voice: %r needs Claude or power, not allowed", text)
                speak("I don't recognise your voice, so I can only do simple things. Say learn my voice first.")
                text = ""
            if not text:
                pass
            elif reply and reply.startswith("__CONFIRM__"):
                action = reply[len("__CONFIRM__"):]
                speak("Shut down the computer, sir?" if action == "shutdown" else "Restart the computer, sir?")
                listener.flush()
                answer_audio = record_request(listener, noise_floor)
                answer = ""
                if answer_audio.size:
                    answer = transcribe(whisper, answer_audio).lower()
                log.info("Confirmation answer: %r", answer)
                if re.search(r"\b(yes|yeah|yep|yup|sure|do it|go ahead|confirm|affirmative)\b", answer) and not re.search(
                        r"\b(no|not|don't|dont|do not|nope|nah|cancel|wait|hold|stop|later|never|negative)\b", answer):
                    run_tool("power.ps1", "-Action", action)
                    speak("Shutting down in 10 seconds. Goodbye, sir." if action == "shutdown" else "Restarting in 10 seconds, sir.")
                else:
                    speak("Very good, sir. Cancelled.")
            elif reply == "__ENROLL__":
                enroll_voice(listener, whisper, noise_floor)
                if _reload_wake.is_set():
                    _reload_wake.clear()
                    wake = make_wake_model()
                    wake_hist.clear()
            elif reply == "__RESTART__":
                speak("Restarting, sir. Back in a moment.")
                restart_jarvis(mode_args())
            elif reply == "__EXIT__":
                speak("Shutting down, sir. Use the Jarvis shortcut or restart the PC to bring me back.")
                exit_jarvis()
            elif reply:
                log.info("Quick reply: %s", reply)
                Conversation.note_action(text, reply)
                speak(reply)
            else:
                # Answer in the background so "Hey Jarvis" can interrupt him.
                def answer(request=text):
                    try:
                        speaker = Speaker()
                        ctx = start_situation()  # gathered while "Right away, sir" plays
                        if working_phrases:
                            acknowledge(pick_phrase(working_phrases))
                        ask_claude(claude, request, speaker, ctx)
                        speaker.finish()
                    except Exception as e:
                        log.exception("Claude request failed: %s", e)
                    finally:
                        STATE.busy = max(0, STATE.busy - 1)
                        if STATE.status == "Working":
                            set_status("Listening")
                STATE.busy += 1
                worker = threading.Thread(target=answer, daemon=True)
                worker.start()

        # drop anything the mic heard while Jarvis was talking
        listener.flush()
        wake.reset()
        for _ in range(15):  # ~1 s of silence for the wake model to settle
            wake.predict(np.zeros(CHUNK, dtype=np.int16))
        if worker is None or not worker.is_alive():
            set_status("Listening")


# ---- tray icon ---------------------------------------------------------------
COLORS = {
    "Starting": (150, 150, 150),
    "Listening": (40, 140, 255),
    "Hearing you": (255, 190, 0),
    "Working": (40, 200, 90),
    "Paused": (110, 110, 110),
    "In a call": (150, 80, 200),
    "Error": (230, 60, 60),
}


def make_icon_image(status: str):
    from PIL import Image, ImageDraw
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    color = COLORS.get(status, COLORS["Starting"])
    d.ellipse((4, 4, size - 4, size - 4), fill=color + (255,))
    d.ellipse((20, 20, size - 20, size - 20), fill=(255, 255, 255, 230))
    return img


def voice_thread():
    while True:
        try:
            main()
        except Exception as e:
            log.exception("Jarvis crashed, restarting in 5s: %s", e)
            set_status("Error")
            time.sleep(5)


def echo_devices():
    """Outputs whose sound Jarvis listens to (to ignore and cancel it): your configured ones, or at
    least the default output if config.json doesn't name any."""
    if ECHO_DEVICES:
        return ECHO_DEVICES
    try:
        import soundcard as sc
        return [sc.default_speaker().name]
    except Exception:
        return []


def ensure_shortcuts() -> None:
    """Desktop, Start menu and log-in shortcuts that open Jarvis.exe (so Jarvis can be
    found in Windows search, pinned to the taskbar, and starts with Windows)."""
    exe = os.path.join(HERE, "Jarvis.exe")
    if not os.path.exists(exe):
        return
    ps = r"""
$exe = '%s'; $dir = Split-Path $exe; $ico = Join-Path $dir 'jarvis.ico'
$sh = New-Object -ComObject WScript.Shell
$targets = @(
  (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Jarvis.lnk'),
  (Join-Path ([Environment]::GetFolderPath('Programs')) 'Jarvis.lnk'),
  (Join-Path ([Environment]::GetFolderPath('Startup')) 'Jarvis.lnk')
)
foreach ($t in $targets) {
  $l = $sh.CreateShortcut($t)
  if ($l.TargetPath -ne $exe) {
    $l.TargetPath = $exe; $l.WorkingDirectory = $dir; $l.Arguments = ''
    if (Test-Path $ico) { $l.IconLocation = "$ico,0" }
    $l.Description = 'Jarvis voice assistant'; $l.Save(); Write-Output "made $t"
  }
}
""" % exe.replace("'", "''")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        if r.stdout.strip():
            log.info("Shortcuts: %s", r.stdout.strip().replace("\n", "; "))
    except Exception as e:
        log.warning("Couldn't make shortcuts: %s", e)


def ensure_stremio_policy() -> None:
    """Every Stremio launch opens Jarvis's connection (per-app WebView2 setting; tools/stremio_policy.py --undo reverts)."""
    if not CONFIG.get("stremio_always_connect", False):
        return   # opt-in (config.json): it's a per-app registry setting
    out = run_python_tool("stremio_policy.py")
    if out:
        log.info("Stremio connection setting: %s", out)


def ensure_stremio_shortcuts() -> None:
    """Make the user's Stremio shortcuts start Stremio with Jarvis's player connection."""
    if not os.path.exists(os.path.join(HERE, "StremioJarvis.exe")):
        return
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(HERE, "tools", "stremio_shortcuts.ps1")],
                           capture_output=True, text=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        if (r.stdout or "").strip():
            log.info("Stremio shortcuts: %s", r.stdout.strip().replace("\n", "; "))
    except Exception as e:
        log.warning("Couldn't update Stremio shortcuts: %s", e)




def game_running():
    """Name of a running game, or None. Uses Steam's own 'running game' value, plus a list
    for games started outside Steam (e.g. Skyrim through SKSE)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            app = int(winreg.QueryValueEx(k, "RunningAppID")[0] or 0)
        if app and app not in NOT_GAMES:
            return f"Steam app {app}"
    except OSError:
        pass
    try:
        r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=10,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        running = {line.split('","')[0].strip('"').lower() for line in r.stdout.splitlines() if line}
        for g in GAME_PROCESSES:
            if g.lower() in running:
                return g
    except Exception:
        pass
    return None






def call_watch():
    """Stop listening while you're in a voice call, so talking about Jarvis doesn't wake him.
    A small helper (tools/mic_users.ps1) reports which programs are recording from a mic."""
    while True:
        try:
            proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 os.path.join(HERE, "tools", "mic_users.ps1"), "-ParentPid", str(os.getpid())],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                creationflags=subprocess.CREATE_NO_WINDOW)
            for line in proc.stdout:
                line = line.strip()
                if not line.startswith("users:"):
                    continue
                users = line[6:]
                log.info("Recording from the mic: %s", users or "nothing")
                names = [] if users.startswith("error") else users.split(",")
                app = next((a for a in CALL_APPS for n in names if a.lower() in n), None)
                if app != STATE.in_call:
                    if app:
                        log.info("%s is using the mic (voice call): not listening until the call ends", app.title())
                    else:
                        log.info("Call ended: listening again")
                    STATE.in_call = app
            proc.wait()
        except Exception as e:
            log.warning("Call check failed: %s", e)
        STATE.in_call = None
        time.sleep(10)   # helper stopped: start it again


def gpu_busy_programs(everything=False):
    """[(pid, name, percent)] of programs using the graphics card, busiest first (ignored ones left out)."""
    try:
        args = ["-Min", "0"] if everything else ["-Ignore", ",".join(GPU_IGNORE)]
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(HERE, "tools", "gpu_load.ps1"), *args],
                           capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        out = []
        for line in r.stdout.splitlines():
            f = line.strip().split("|")
            if len(f) == 3 and f[0].isdigit():
                out.append((int(f[0]), f[1], float(f[2] or 0)))
            elif len(f) == 3 and f[0] == "samples":
                log.info("Graphics card counters readable: %s engine readings", f[1])
        return out
    except Exception as e:
        log.warning("Graphics card check failed: %s", e)
        return []


def pid_alive(pid):
    try:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                           text=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        return f'"{pid}"' in r.stdout
    except Exception:
        return True


def game_watch():
    """Switch to processor-only while gaming; back to the graphics card a minute after.
    A game is: Steam's running game, a listed game program, or anything that keeps the graphics card
    busy (GPU_GAME_LOAD% for GPU_GAME_SECONDS)."""
    time.sleep(30)
    if GPU_GAME_DETECT:
        top = gpu_busy_programs(everything=True)[:5]
        log.info("Graphics card users right now: %s",
                 ", ".join(f"{n} {p:.0f}%" for _, n, p in top) or "nothing busy")
    quiet_since = None
    busy = {}            # pid -> (name, first seen busy)
    gpu_low_since = None
    while True:
        try:
            game = game_running()
            idle = STATE.status in ("Listening", "Paused", "In a call")
            gpu_pid = 0
            if GPU_GAME_DETECT and not LIGHT_MODE and not game:
                now = time.time()
                progs = [p for p in gpu_busy_programs() if p[2] >= GPU_GAME_LOAD]
                busy = {pid: busy.get(pid, (name, now)) for pid, name, _ in progs}
                for pid, (name, since) in busy.items():
                    if now - since >= GPU_GAME_SECONDS - 1:
                        game, gpu_pid = f"{name}.exe (graphics card busy)", pid
                        break
            if GAME_PID and LIGHT_MODE and not game:
                if pid_alive(GAME_PID):
                    load = next((p[2] for p in gpu_busy_programs() if p[0] == GAME_PID), 0)
                    gpu_low_since = None if load >= GPU_IDLE_LOAD else (gpu_low_since or time.time())
                    if not (gpu_low_since and time.time() - gpu_low_since > GPU_IDLE_MINUTES * 60):
                        game = f"program {GAME_PID}"
            idle = STATE.status in ("Listening", "Paused", "In a call") and not STATE.busy
            if game and not LIGHT_MODE and idle:
                log.info("Game running (%s): switching to processor-only to free the graphics card", game)
                restart_jarvis(["--light", "--quiet"] + (["--game-pid", str(gpu_pid)] if gpu_pid else []))
            if LIGHT_MODE:
                quiet_since = None if game else (quiet_since or time.time())
                if quiet_since and time.time() - quiet_since > 60 and idle:
                    log.info("No game running: switching back to the graphics card")
                    restart_jarvis(["--quiet"])
        except Exception as e:
            log.warning("Game check failed: %s", e)
        time.sleep(15)


def mode_args():
    """Arguments that keep the current mode across a restart (gaming mode and its game)."""
    if not LIGHT_MODE:
        return []
    return ["--light"] + (["--game-pid", str(GAME_PID)] if GAME_PID else [])


def restart_jarvis(extra=None):
    log.info("Restarting Jarvis")
    try:
        release_instance()
        subprocess.Popen([sys.executable, SCRIPT_PATH, "--restart", *(extra or [])],
                         cwd=HERE, creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception as e:
        log.exception("Restart failed, staying online: %s", e)
        speak("Sorry, sir, I couldn't restart. I'm still here.")
        return
    if STATE.icon is not None:
        try:
            STATE.icon.stop()
        except Exception:
            pass
    os._exit(0)


def exit_jarvis():
    log.info("Jarvis shutting down")
    if STATE.icon is not None:
        try:
            STATE.icon.stop()
        except Exception:
            pass
    os._exit(0)


def run_tray():
    import pystray

    def on_pause(icon, item):
        STATE.paused = not STATE.paused
        set_status("Paused" if STATE.paused else "Listening")

    def on_log(icon, item):
        os.startfile(LOG_PATH)

    def on_folder(icon, item):
        os.startfile(HERE)

    def on_restart(icon, item):
        log.info("Restart requested from tray")
        restart_jarvis(mode_args())

    def on_exit(icon, item):
        log.info("Exit requested from tray")
        exit_jarvis()

    menu = pystray.Menu(
        pystray.MenuItem(lambda item: f"Status: {STATE.status}", None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Pause listening", on_pause, checked=lambda item: STATE.paused),
        pystray.MenuItem("Restart", on_restart),
        pystray.MenuItem("Open log", on_log),
        pystray.MenuItem("Open Jarvis folder", on_folder),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Exit", on_exit),
    )
    icon = pystray.Icon("Jarvis", make_icon_image(STATE.status), f"Jarvis: {STATE.status}", menu)
    STATE.icon = icon
    threading.Thread(target=voice_thread, daemon=True).start()
    icon.run()


def ensure_tray_packages() -> bool:
    try:
        import pystray  # noqa: F401
        import PIL  # noqa: F401
        import edge_tts  # noqa: F401
        import kokoro_onnx  # noqa: F401
        return True
    except ImportError:
        log.info("Installing extra packages (pystray, pillow, edge-tts, kokoro-onnx)")
        r = subprocess.run([sys.executable, "-m", "pip", "install", "pystray", "pillow", "edge-tts", "kokoro-onnx"],
                           capture_output=True, text=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        if r.returncode != 0:
            log.error("Could not install tray packages: %s", r.stderr[-2000:])
            return False
        return True


if __name__ == "__main__":
    restarting = "--restart" in sys.argv
    if not single_instance(wait_seconds=10 if restarting else 0):
        log.info("Jarvis is already running; exiting this copy")
        sys.exit(0)
    if CONFIG.get("repair_shortcuts", False):   # opt-in: re-create Jarvis's shortcuts if they're missing
        threading.Thread(target=ensure_shortcuts, daemon=True).start()
    if CONFIG.get("stremio_always_connect", False):   # opt-in: point Stremio's shortcuts at the launcher
        threading.Thread(target=ensure_stremio_shortcuts, daemon=True).start()
    threading.Thread(target=ensure_stremio_policy, daemon=True).start()
    threading.Thread(target=usage_logger, daemon=True).start()
    threading.Thread(target=aec_reporter, daemon=True).start()
    if GAME_MODE_AUTO:
        threading.Thread(target=game_watch, daemon=True).start()
    if CALL_MUTE:
        threading.Thread(target=call_watch, daemon=True).start()
    if ensure_tray_packages():
        run_tray()
    else:
        voice_thread()  # no tray, but keep working
