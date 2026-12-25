# Jarvis

A hands-free voice assistant for Windows that runs your PC through Claude. Say
**"Hey Jarvis"** and talk normally: open apps and games, move windows and sound between
your TV and desk, control Stremio and Spotify, set timers, ask questions. It answers in a
calm British butler voice.

Wake word, speech recognition and the voice all run **on your PC**. Anything the built-in
commands don't cover goes to **Claude Code** on your own Claude account.

> **Read "Before you install" first.** Jarvis lets an AI run commands on your computer.

## What it can do

- **Hands-free wake word** ("Hey Jarvis"), trained on your own voice, with protection against
  the TV waking it: it ignores "Hey Jarvis" coming out of your own speakers and cancels the
  TV's sound from the mic.
- **Instant local commands** (no AI needed): volume, per-app volume, which speakers an app
  plays through, switching screens (TV / desk / extend), moving windows to the TV, opening and
  closing apps, media keys, timers and reminders, lock / sleep.
- **Everything else goes to Claude**: questions, live information (it searches the web),
  "what's on my screen?", fuzzy requests.
- **Stremio**: play a title, resume where you left off, pause/play, seek ("rewind five minutes"),
  next episode, subtitles, full screen. Picks streams under a size limit you set.
- **Spotify** (Premium): play songs/artists/playlists, on any of your speakers or devices.
- **Routines**: one phrase runs several steps ("movie time", "gamer mode", "good night").
- **Knows who's talking**: teach it voices with "learn my voice"; it addresses each person
  properly ("sir" / "ma'am").
- **Gaming mode**: frees the graphics card (about 1.8 GB of video memory) while a game runs.
- **Goes quiet during voice calls** (Discord by default).
- **Never deletes anything**: a safety guard blocks deleting, overwriting and similar commands
  before Claude can run them.

## Before you install

- **Windows 10/11.** An **NVIDIA graphics card** is strongly recommended. Without one it runs
  on the processor, which is slower to understand you.
- **A Claude account with Claude Code.** Jarvis drives *your* Claude Code install, signed in
  to *your* account, so requests count toward your plan's usage. Make sure your use fits
  [Anthropic's terms](https://www.anthropic.com/legal).
- **It gives an AI control of your PC.** Claude can run PowerShell commands when you ask it
  to do things. See [Security](#security) for what's in place. It's a strong set of guards,
  **not a guarantee**: treat Jarvis like giving someone access to your keyboard. Don't run it
  on a work machine or anywhere with data you can't afford to lose.
- **Microphone:** a decent mic near where you sit. If the TV is loud and far from you,
  the echo cancelling does a lot, but a closer mic helps most.

## Install

1. Download or clone this repo into a folder, e.g. `Documents\Jarvis`.
2. Right-click **setup.ps1** > *Run with PowerShell*. It installs Python 3.12, Git, Claude
   Code, the Python packages and the models (a few GB), then asks a few questions to create
   **config.json** (your name, town, and which sound outputs are your TV / desk speakers /
   monitor).
3. Open a terminal, run `claude` once and sign in, then type `/exit`.
4. Start Jarvis from the Desktop shortcut. It also starts when you log in. A tray icon shows
   its state (blue listening, yellow hearing you, green working, purple in a call).
5. Say **"Hey Jarvis, learn my voice"** and follow the prompts. Once anyone has taught it
   their voice, a half-heard "Hey Jarvis" from a voice it doesn't know is ignored (that's what
   stops TV dialogue waking it), so everyone in the house who uses it should do this once.

### Spotify (optional, Premium)
Create an app at [developer.spotify.com](https://developer.spotify.com/dashboard) with the
redirect URI `http://127.0.0.1:8888/callback`. Then create `spotify_config.json` containing
`{"client_id": "<your app's client ID>"}` and run **spotify_login.bat**.

## Things to say

- "Hey Jarvis, **movie time**" / "**gamer mode**" / "**good night**" (see `routines.json`)
- "Hey Jarvis, **pause my show**" (you don't have to wait for "Yes, sir?")
- "**Resume** The Office", "**rewind** five minutes", "**next episode**", "**full screen**"
- "Play Bohemian Rhapsody **on the TV**", "turn up my **desk speakers**", "send **Spotify** to the TV"
- "**Move Steam to the TV**", "**switch to my desk**", "**extend** my screens"
- "Set a **timer** for 10 minutes", "**remind me** tomorrow morning to call mum"
- "What's the **weather**?", "**what's on my screen**?"
- "Speak **louder**", "**restart yourself**", "**learn my voice**", "**who am I**?"

## Make it yours

| File | What it's for |
|---|---|
| `config.json` | Your name, town, sound outputs, desk monitor model, mic boost, voice, call apps, games Steam doesn't report |
| `routines.json` | Your own multi-step phrases |
| `app_overrides.json` | Name → exact program to start (e.g. a game that must launch through a mod loader) |
| `stremio_settings.json` | Stream size limits, preferred quality, subtitles |
| `pronunciations.json` | Names the voice says wrong → how to spell them so it says them right |
| `CLAUDE.md` | How Claude behaves as Jarvis (tone, tools). Your personal details come from `config.json`, not here |
| Top of `jarvis.py` | Every other setting, each commented |

Sound output names only need to be *part* of the Windows name. See them with
`powershell -File tools\set_audio.ps1 -List`.

### Stremio
Jarvis controls Stremio's player through a local debugging connection that only accepts
connections from your own PC. When Jarvis starts Stremio, he switches it on. To have it on
however Stremio is started, set `"stremio_always_connect": true` in config.json. That adds
one per-app WebView2 setting to your user registry (undo it with
`.venv\Scripts\python.exe tools\stremio_policy.py --undo`). Automatic stream picking
needs add-ons whose stream list shows each stream's file size; otherwise Jarvis opens the
title and leaves the choice to you.

### Optional launchers
`launcher/` has the C source for two tiny launchers: `Jarvis.exe` (starts Jarvis without a
console window) and `StremioJarvis.exe` (starts Stremio with the player connection). They're
optional; setup's shortcuts work without them. Build them with MinGW, e.g.
`x86_64-w64-mingw32-gcc -O2 -mwindows launcher/jarvis_launcher.c -o Jarvis.exe`.

## How it works

`jarvis.py` listens with openWakeWord, records until you stop talking (Silero VAD), and
transcribes with faster-whisper (large-v3-turbo on the GPU). Common commands are matched
locally and run PowerShell tools in `tools/`. Anything else goes to a persistent
`claude -p` session (Haiku for quick tasks, Sonnet for harder ones), which uses the same
tools by following `CLAUDE.md`. Replies are spoken with Kokoro. WebRTC echo cancellation
(via livekit) removes what your PC is playing from the mic.

Everything Jarvis learns about you stays in this folder (see [Security](#security));
`.gitignore` keeps all of it out of git.

## Security

The risks of a voice assistant that runs commands, and what Jarvis does about each:

- **Tricked by content (prompt injection).** A web page, search result or something on
  screen could contain instructions aimed at Claude. `CLAUDE.md` tells Claude to treat all of
  that as information only, and `tools/no_delete_hook.py` (a Claude Code hook that checks every
  action before it runs) limits what a tricked Claude could do anyway:
  - nothing that deletes, wipes or overwrites files;
  - no network from the shell (no downloading or uploading); web pages only through Claude's
    own fetch tool, and web addresses that look like they're carrying data out are refused;
  - no running anything except Jarvis's own tools: no scripts it wrote or downloaded, no
    encoded or built-up commands, no installers;
  - no scheduled tasks, startup entries, new users, firewall, antivirus or permission changes,
    no shutting down the PC and no stopping Jarvis;
  - it can only write new reminder files, and only read files inside the Jarvis folder.
  The hook is pattern-based, so treat it as a strong seatbelt, not a sandbox. If the hook
  itself fails to run, every action is blocked.
- **Someone else talking to it.** Once anyone has done "learn my voice", a voice Jarvis
  doesn't recognise only gets simple local commands (volume, pause, timers): nothing goes to
  Claude, and no sleep or shutdown (`"unknown_voices": "full"` in config.json turns this off).
  Shutting down or restarting always needs a spoken yes. A video saying "Hey Jarvis" is
  ignored when its sound comes from your own speakers.
- **Stremio's player connection** listens only on 127.0.0.1 and only accepts that origin, so
  websites can't use it, but any program already running on your PC could control Stremio
  through it.
- **What it stores.** Voiceprints (`voices.json`), wake-word recordings and up to 5 recent
  screenshots (`cache/`), your Spotify login token (`.spotify_token`), and a log of what you
  said (`jarvis.log`, capped at about 15 MB). It all stays in the Jarvis folder; only the text
  of requests that need Claude is sent to Anthropic.
- **Installing.** Python packages are pinned to tested versions and the downloaded models are
  checked against SHA-256 checksums. Claude Code comes from Anthropic's official installer.

Found a problem? Please open an issue rather than posting details publicly if it's serious.

## Credits and licences

Jarvis's own code is MIT-licensed (see `LICENSE`). It downloads and uses:

- [openWakeWord](https://github.com/dscripka/openWakeWord): code Apache 2.0. Its pre-trained
  models, including "hey jarvis", are **CC BY-NC-SA 4.0 (non-commercial)**.
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) and OpenAI Whisper models
- [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) via [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx)
- [WeSpeaker](https://github.com/wenet-e2e/wespeaker) ResNet34 voice-ID model, via [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)
- [LiveKit](https://github.com/livekit/python-sdks) (WebRTC audio processing), spotipy,
  soundcard, sounddevice, pystray

Check each project's licence before using Jarvis for anything commercial.

"Jarvis" is just a name for a voice assistant here. This project isn't affiliated with or
endorsed by Marvel, Anthropic, Stremio or Spotify.
