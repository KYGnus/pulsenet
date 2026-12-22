# app/main.py
# ============================================================
# Old Devices Music Server - Flask entry point
# ============================================================
from flask import (
    Flask, render_template, redirect, request, url_for,
    send_from_directory, flash, jsonify, abort
)
from flask_login import (
    LoginManager, UserMixin, login_user,
    login_required, logout_user, current_user
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

import os
import sys
import json
import mimetypes
import importlib.util

try:
    from mutagen import File as AudioFile
except ImportError:
    AudioFile = None


# ============================================================
# CONFIG LOADING
# ============================================================
# Rules:
#   * Installed (.deb): the service/launcher sets APP_CONFIG=/etc/<app>/config.py
#     so the installed app reads the system config.
#   * Development / manual run: no APP_CONFIG, so we use the config.py
#     sitting next to this file (./app/config.py).
#
# The app itself never invents a config or looks in /etc on its own;
# it just honors APP_CONFIG if present, otherwise uses the sibling file.

_HERE = os.path.dirname(os.path.abspath(__file__))

_env_cfg = os.environ.get("APP_CONFIG")
if _env_cfg:
    CONFIG_PATH = _env_cfg
else:
    # Development mode: config.py next to main.py
    CONFIG_PATH = os.path.join(_HERE, "config.py")

if not os.path.isfile(CONFIG_PATH):
    sys.exit(
        f"FATAL: config file not found: {CONFIG_PATH}\n"
        f"       In development, place config.py next to main.py.\n"
        f"       For an installed package, ensure APP_CONFIG points at\n"
        f"       /etc/pulsenet-old-devices/config.py (or reinstall the .deb)."
    )

_spec = importlib.util.spec_from_file_location("pulsenet_config", CONFIG_PATH)
if _spec is None or _spec.loader is None:
    sys.exit(f"FATAL: cannot load config module from {CONFIG_PATH}")

config = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(config)

# Required settings — fail loudly if the config is incomplete
_REQUIRED = (
    "AUDIO_FOLDER", "SECRET_KEY", "USERNAME", "PASSWORD",
    "SUPPORTED_FORMATS", "MAX_UPLOAD_MB", "HOST", "PORT",
)
for _name in _REQUIRED:
    if not hasattr(config, _name):
        sys.exit(f"FATAL: {CONFIG_PATH} is missing required setting: {_name}")

# UPLOAD_FOLDER is optional; default to /var/lib/<app>/uploads
if not getattr(config, "UPLOAD_FOLDER", None):
    config.UPLOAD_FOLDER = os.path.join(
        os.environ.get("APP_DATA_DIR", "/var/lib/pulsenet-old-devices"),
        "uploads",
    )


# ============================================================
# CONFIGURATION
# ============================================================
app = Flask(__name__)

app.secret_key = config.SECRET_KEY
app.config["MAX_CONTENT_LENGTH"] = config.MAX_UPLOAD_MB * 1024 * 1024

AUDIO_FOLDER  = config.AUDIO_FOLDER
UPLOAD_FOLDER = config.UPLOAD_FOLDER

for _dir, _label in ((AUDIO_FOLDER, "AUDIO_FOLDER"),
                     (UPLOAD_FOLDER, "UPLOAD_FOLDER")):
    try:
        os.makedirs(_dir, exist_ok=True)
    except PermissionError:
        sys.exit(
            f"FATAL: cannot create {_label}={_dir!r}: Permission denied.\n"
            f"       The service user cannot write there.\n"
            f"       Either change {_label} in {CONFIG_PATH} to a writable path,\n"
            f"       or reinstall with:\n"
            f"         PULSENET_SERVICE_USER=$(id -un) sudo apt install ./pulsenet-old-devices_*.deb"
        )
    except OSError as e:
        sys.exit(f"FATAL: cannot create {_label}={_dir!r}: {e}")

USERNAME      = config.USERNAME
PASSWORD_HASH = generate_password_hash(config.PASSWORD)

SUPPORTED_EXTENSIONS = {
    ext.lower() for ext in config.SUPPORTED_FORMATS
}

PLAYLIST_FILE = os.path.join(UPLOAD_FOLDER, "playlist.json")

METADATA_CACHE = {}

MUSIC_DIRS = (UPLOAD_FOLDER, AUDIO_FOLDER)


def _wants_json():
    """True for fetch/XHR calls from the web UI (upload progress, etc.)."""
    return request.headers.get("X-Requested-With") == "XMLHttpRequest"


# ============================================================
# AUTHENTICATION
# ============================================================
login_manager = LoginManager()
login_manager.init_app(app)


@login_manager.unauthorized_handler
def _unauthorized():
    if _wants_json():
        return jsonify({"error": "Session expired — sign in again"}), 401
    return redirect(url_for("login", next=request.path))


class User(UserMixin):
    def __init__(self, user_id):
        self.id = user_id


users = {
    USERNAME: {
        "password_hash": PASSWORD_HASH,
    }
}


@login_manager.user_loader
def load_user(user_id):
    if user_id not in users:
        return None
    return User(user_id)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")

        account = users.get(username)

        if account and check_password_hash(account["password_hash"], password):
            login_user(User(username))
            return redirect(url_for("index"))

        flash("Invalid username or password", "error")

    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("login"))


@app.errorhandler(413)
def _too_large(_e):
    msg = f"File too large (limit {config.MAX_UPLOAD_MB} MB)"
    if _wants_json():
        return jsonify({"error": msg}), 413
    flash(msg, "error")
    return redirect(url_for("upload"))


# ============================================================
# SYSTEM STATUS
# ============================================================
def process_running(process_names):
    """Check process names using /proc. No psutil needed."""
    proc_dir = "/proc"
    try:
        for pid in os.listdir(proc_dir):
            if not pid.isdigit():
                continue
            comm_path = os.path.join(proc_dir, pid, "comm")
            try:
                with open(comm_path, "r") as f:
                    process_name = f.read().strip()
                if process_name in process_names:
                    return True
            except (OSError, PermissionError):
                continue
    except OSError:
        pass
    return False


def get_system_status():
    dlna = process_running({"minidlnad", "minidlna"})
    airplay = process_running({"shairport-sync"})
    return {
        "dlna_status":    "Running" if dlna else "Offline",
        "airplay_status": "Running" if airplay else "Offline",
    }


# ============================================================
# MUSIC LIBRARY
# ============================================================
def supported_file(filename):
    return os.path.splitext(filename)[1].lower() in SUPPORTED_EXTENSIONS


def _locate(filename):
    """Return the on-disk path for a supported filename, or None."""
    if not filename or os.path.basename(filename) != filename:
        return None
    for base in MUSIC_DIRS:
        path = os.path.join(base, filename)
        if os.path.isfile(path):
            return path
    return None


def _default_metadata(filename):
    return {
        "filename": filename,
        "title":    os.path.splitext(filename)[0],
        "artist":   "Unknown Artist",
        "album":    "Unknown Album",
        "duration": 0,
    }


def get_metadata(filename):
    path = _locate(filename)
    if path is None:
        return _default_metadata(filename)

    try:
        stat = os.stat(path)
        cached = METADATA_CACHE.get(filename)
        if cached and cached["mtime"] == stat.st_mtime and cached["size"] == stat.st_size:
            return cached["data"]

        data = _default_metadata(filename)

        if AudioFile:
            try:
                audio = AudioFile(path, easy=True)
            except Exception:
                audio = None
            if audio:
                data["title"]  = audio.get("title",  [data["title"]])[0]  or data["title"]
                data["artist"] = audio.get("artist", ["Unknown Artist"])[0] or "Unknown Artist"
                data["album"]  = audio.get("album",  ["Unknown Album"])[0]  or "Unknown Album"
                if getattr(audio, "info", None):
                    data["duration"] = round(audio.info.length)

        METADATA_CACHE[filename] = {
            "mtime": stat.st_mtime,
            "size":  stat.st_size,
            "data":  data,
        }
        return data

    except Exception:
        return _default_metadata(filename)


def get_music_library():
    files = []
    seen  = set()
    for base in MUSIC_DIRS:
        try:
            entries = os.listdir(base)
        except OSError:
            continue
        for filename in entries:
            if filename in seen:
                continue
            if not supported_file(filename):
                continue
            path = os.path.join(base, filename)
            if not os.path.isfile(path):
                continue
            seen.add(filename)
            files.append(get_metadata(filename))

    files.sort(key=lambda item: (item["artist"].lower(), item["title"].lower()))
    return files


@app.route("/")
@login_required
def index():
    files  = get_music_library()
    status = get_system_status()
    return render_template(
        "index.html",
        files=files,
        username=current_user.id,
        dlna_status=status["dlna_status"],
        airplay_status=status["airplay_status"],
    )


# ============================================================
# MUSIC UPLOAD
# ============================================================
@app.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    if request.method == "POST":
        results = []

        for file in request.files.getlist("files"):
            if not file or not file.filename:
                continue

            filename = secure_filename(file.filename)

            if not filename or not supported_file(filename):
                results.append({"name": file.filename, "status": "skipped",
                                "reason": "Unsupported format"})
                continue

            if _locate(filename):
                results.append({"name": filename, "status": "skipped",
                                "reason": "Already in your library"})
                continue

            try:
                file.save(os.path.join(UPLOAD_FOLDER, filename))
                results.append({"name": filename, "status": "uploaded"})
            except OSError:
                results.append({"name": filename, "status": "skipped",
                                "reason": "Could not write file"})

        uploaded = sum(r["status"] == "uploaded" for r in results)
        skipped  = len(results) - uploaded

        if _wants_json():
            return jsonify({"uploaded": uploaded, "skipped": skipped,
                            "results": results})

        if not results:
            flash("No files selected", "error")
            return redirect(url_for("upload"))
        if uploaded:
            flash(f"{uploaded} music file(s) uploaded", "success")
        if skipped:
            flash(f"{skipped} file(s) skipped", "warning")
        return redirect(url_for("index"))

    return render_template(
        "upload.html",
        formats=sorted(SUPPORTED_EXTENSIONS),
        max_mb=config.MAX_UPLOAD_MB,
    )


# ============================================================
# MUSIC STREAMING
# ============================================================
@app.route("/music/<path:filename>")
@login_required
def stream_audio(filename):
    if not supported_file(filename):
        abort(404)

    file_path = _locate(filename)
    if file_path is None:
        abort(404)

    response = send_from_directory(
        os.path.dirname(file_path),
        filename,
        mimetype=(mimetypes.guess_type(filename)[0]
                  or "application/octet-stream"),
        conditional=True,
    )
    response.headers["Accept-Ranges"] = "bytes"
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response


# ============================================================
# PLAYLIST MANAGEMENT
# ============================================================
def read_playlist():
    try:
        with open(PLAYLIST_FILE, "r") as f:
            playlist = json.load(f)
        if not isinstance(playlist, list):
            return []
        return [
            fn for fn in playlist
            if isinstance(fn, str)
            and supported_file(fn)
            and _locate(fn) is not None
        ]
    except (OSError, ValueError):
        return []


def save_playlist(selected_files):
    selected_files = [
        fn for fn in selected_files
        if isinstance(fn, str)
        and supported_file(fn)
        and _locate(fn) is not None
    ]
    temporary_file = PLAYLIST_FILE + ".tmp"
    with open(temporary_file, "w") as f:
        json.dump(selected_files, f)
    os.replace(temporary_file, PLAYLIST_FILE)


@app.route("/playlist", methods=["GET", "POST"])
@login_required
def playlist():
    if request.method == "POST":
        selected_files = request.form.getlist("selected_files")
        save_playlist(selected_files)
        flash("Playlist saved", "success")
        return redirect(url_for("index"))

    return jsonify({"playlist": read_playlist()})


@app.route("/play_single", methods=["POST"])
@login_required
def play_single():
    filename = request.form.get("filename", "")
    if (not filename or not supported_file(filename)
            or _locate(filename) is None):
        return jsonify({"success": False, "message": "Music file not found"}), 404

    save_playlist([filename])
    return jsonify({"success": True, "message": "Now playing", "filename": filename})


# ============================================================
# MUSIC DELETE
# ============================================================
@app.route("/delete", methods=["POST"])
@login_required
def delete():
    filename = request.form.get("filename", "")
    if not filename or not supported_file(filename):
        return jsonify({"success": False, "message": "Invalid filename"}), 400

    file_path = _locate(filename)
    if file_path is None:
        return jsonify({"success": False, "message": "File not found"}), 404

    try:
        os.remove(file_path)
        METADATA_CACHE.pop(filename, None)

        playlist_files = read_playlist()
        if filename in playlist_files:
            playlist_files.remove(filename)
            save_playlist(playlist_files)

        return jsonify({"success": True, "message": f"Deleted {filename}"})
    except OSError as e:
        return jsonify({"success": False, "message": str(e)}), 500


# ============================================================
# API
# ============================================================
@app.route("/api/library")
@login_required
def api_library():
    return jsonify(get_music_library())


@app.route("/api/status")
@login_required
def api_status():
    return jsonify(get_system_status())


@app.route("/api/playlist")
@login_required
def api_playlist():
    return jsonify(read_playlist())


# ============================================================
# START SERVER
# ============================================================
if __name__ == "__main__":
    app.run(
        host=config.HOST,
        port=config.PORT,
        debug=False,
        threaded=True,
    )