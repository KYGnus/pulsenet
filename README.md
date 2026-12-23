# pulseNET

A lightweight, self-hosted music streaming and media server built with Flask.  
Stream your local audio library over the network with a glassmorphism-style web player featuring a live waveform, real-time equalizer, and full volume control.

Designed to be **minimal** — no database, no build tools, no heavy dependencies. Just Python, Flask, and your music folder.

> **Part of the KYGnus Circular Engineering Platform** — a suite of tools built to convert old, unused systems into usable, modern platforms. Give your aging hardware a second life.

---

## 📥 Download

You can download the app from **[kygnus.de](https://kygnus.de)**.

---

## 📸 Screenshots

<p align="center">
  <img src="./images/pulsenet-desktop.png" alt="pulseNET Desktop UI" width="65%" />
  <img src="./images/pulsenet-mobile.jpg" alt="pulseNET Mobile UI" width="25%" />
</p>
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

```bash
pip install -r requirements.txt
```

---

## 🧑‍💻 Developer Information

| | |
|---|---|
| **Developer** | KYGnus |
| **Email** | [kygnus.co@proton.me](mailto:kygnus.co@proton.me) |
| **Website** | [kygnus.de](https://kygnus.de) |

---

## About the KYGnus Circular Engineering Platform

pulseNET is part of the **KYGnus Circular Engineering Platform** — an initiative focused on repurposing old and unused systems into functional, usable platforms. Rather than discarding aging hardware, these tools help turn it into modern, self-hosted services like the pulseNET media server.

---

## License

*Add your license information here.*