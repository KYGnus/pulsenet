# pulseNET

A lightweight, self-hosted music streaming and media server built with Flask.  
Stream your local audio library over the network with a glassmorphism-style web player featuring a live waveform, real-time equalizer, and full volume control.

Designed to be **minimal** — no database, no build tools, no heavy dependencies. Just Python, Flask, and your music folder.

---

## Features

- 🔐 **Simple authentication** — single username/password login (hashed with Werkzeug).
- 🎵 **Local music library** — supports MP3, FLAC, M4A, AAC, WAV, OGG, and Opus.
- 📡 **HTTP range streaming** — seek anywhere in a track, browser-friendly.
- 🎨 **Modern glassmorphism UI** — Apple Vision Pro-inspired player bar.
- 📊 **Live waveform** — powered by WaveSurfer.js.
- 🎚️ **Real-time equalizer** — canvas-based frequency visualizer driven by the Web Audio API.
- 🔊 **Volume control** — always visible, works on desktop and mobile (portrait & landscape).
- ⬆️ **File upload** — drag-and-drop or browse to add tracks.
- 🗑️ **Track deletion** — remove files directly from the player.
- 💾 **Playlist tracking** — remembers the currently playing track (`playlist.json`).
- 🖥️ **System status** — reports whether MiniDLNA and AirPlay (Shairport-Sync) are running, by scanning `/proc` (no `psutil` needed).
- 📱 **Fully responsive** — optimized for phones, tablets, and desktops.
- 🧩 **Metadata caching** — avoids re-reading tags on every request; invalidated by mtime/size.

---

## Requirements

- **Python 3.8+**
- A Linux-based OS (uses `/proc` for process detection; works on most distros)
- Optional (for status indicators): `minidlna`, `shairport-sync`

### Python packages

See `requirements.txt`:
