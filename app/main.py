# app/main.py
# ============================================================
# Old Devices Music Server - Flask entry point (per-user libraries)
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
import time
import uuid
import shutil
import mimetypes
import importlib.util

try:
    from mutagen import File as AudioFile
except ImportError:
    AudioFile = None


# ============================================================
# CONFIG LOADING
# ============================================================
_HERE = os.path.dirname(os.path.abspath(__file__))

_env_cfg = os.environ.get("APP_CONFIG")
CONFIG_PATH = _env_cfg if _env_cfg else os.path.join(_HERE, "config.py")

if not os.path.isfile(CONFIG_PATH):
    sys.exit(f"FATAL: config file not found: {CONFIG_PATH}")

_spec = importlib.util.spec_from_file_location("pulsenet_config", CONFIG_PATH)
if _spec is None or _spec.loader is None:
    sys.exit(f"FATAL: cannot load config module from {CONFIG_PATH}")

config = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(config)

_REQUIRED = ("SECRET_KEY", "SUPPORTED_FORMATS", "MAX_UPLOAD_MB", "HOST", "PORT")
for _name in _REQUIRED:
    if not hasattr(config, _name):
        sys.exit(f"FATAL: {CONFIG_PATH} is missing required setting: {_name}")

_ADMIN_USERNAME = getattr(config, "ADMIN_USERNAME", None) or getattr(config, "USERNAME", "admin")
_ADMIN_PASSWORD = getattr(config, "ADMIN_PASSWORD", None) or getattr(config, "PASSWORD", "admin")

APP_DATA_DIR     = getattr(config, "APP_DATA_DIR", os.environ.get("APP_DATA_DIR", "/var/lib/pulsenet-old-devices"))
USERS_DB         = getattr(config, "USERS_DB",         os.path.join(APP_DATA_DIR, "users.json"))
MUSIC_DIR        = getattr(config, "MUSIC_DIR",        os.path.join(APP_DATA_DIR, "music"))
LIBRARY_DB       = getattr(config, "LIBRARY_DB",       os.path.join(APP_DATA_DIR, "library.json"))
USER_SHARES_FILE = getattr(config, "USER_SHARES_FILE", os.path.join(APP_DATA_DIR, "user_shares.json"))
SHARES_FILE      = getattr(config, "SHARES_FILE",      os.path.join(APP_DATA_DIR, "public_shares.json"))
PUBLIC_URL       = getattr(config, "PUBLIC_URL", f"http://{config.HOST}:{config.PORT}")

LEGACY_AUDIO_FOLDER  = getattr(config, "AUDIO_FOLDER", None)
LEGACY_UPLOAD_FOLDER = getattr(config, "UPLOAD_FOLDER", None)


# ============================================================
# APP
# ============================================================
app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.config["MAX_CONTENT_LENGTH"] = config.MAX_UPLOAD_MB * 1024 * 1024

SUPPORTED_EXTENSIONS = {ext.lower() for ext in config.SUPPORTED_FORMATS}
METADATA_CACHE = {}

for _dir, _label in ((APP_DATA_DIR, "APP_DATA_DIR"), (MUSIC_DIR, "MUSIC_DIR")):
    try:
        os.makedirs(_dir, exist_ok=True)
    except OSError as e:
        sys.exit(f"FATAL: cannot create {_label}={_dir!r}: {e}")


def _wants_json():
    return request.headers.get("X-Requested-With") == "XMLHttpRequest"


def _safe_username(username):
    """Filesystem-safe version of a username."""
    return "".join(c for c in username if c.isalnum() or c in "-_.") or "user"


def _user_dir(username):
    """Path to this user's private music folder."""
    return os.path.join(MUSIC_DIR, _safe_username(username))


def _ensure_user_dir(username):
    d = _user_dir(username)
    os.makedirs(d, exist_ok=True)
    return d


def _user_file_path(owner, filename):
    """Absolute path for a file owned by `owner`."""
    if not filename or os.path.basename(filename) != filename:
        return None
    if not supported_file(filename):
        return None
    return os.path.join(_user_dir(owner), filename)


# ============================================================
# LOW-LEVEL HELPERS
# ============================================================
def supported_file(filename):
    return os.path.splitext(filename)[1].lower() in SUPPORTED_EXTENSIONS


def _locate(owner, filename):
    """Return the on-disk path for a file owned by `owner`, or None."""
    path = _user_file_path(owner, filename)
    if path and os.path.isfile(path):
        return path
    return None


def _find_anywhere(filename):
    """Locate a file owned by anyone. Returns (owner, path) or (None, None)."""
    if not filename or os.path.basename(filename) != filename:
        return None, None
    lib = _load_library()
    owner = lib.get(filename, {}).get("owner")
    if owner:
        p = _locate(owner, filename)
        if p:
            return owner, p
    # fallback: scan user folders
    try:
        for uname in os.listdir(MUSIC_DIR):
            p = _locate(uname, filename)
            if p:
                return uname, p
    except OSError:
        pass
    return None, None


# ============================================================
# USER STORE
# ============================================================
def _load_users():
    if not os.path.isfile(USERS_DB):
        admin = {
            "username": _ADMIN_USERNAME,
            "password_hash": generate_password_hash(_ADMIN_PASSWORD),
            "created": time.time(),
            "is_admin": True,
            "playlist": [],
        }
        data = {_ADMIN_USERNAME: admin}
        _save_users(data)
        return data
    try:
        with open(USERS_DB, "r") as f:
            data = json.load(f)
        # backfill playlist field for old records
        for u in data.values():
            u.setdefault("playlist", [])
        return data
    except (OSError, ValueError):
        return {}


def _save_users(data):
    tmp = USERS_DB + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, USERS_DB)


def _load_user_playlist(username):
    users = _load_users()
    pl = users.get(username, {}).get("playlist", [])
    return [fn for fn in pl if isinstance(fn, str) and _locate(username, fn)]


def _save_user_playlist(username, files):
    files = [fn for fn in files if isinstance(fn, str) and _locate(username, fn)]
    users = _load_users()
    if username in users:
        users[username]["playlist"] = files
        _save_users(users)


# ============================================================
# PUBLIC SHARES (share via link)
# ============================================================
def _load_shares():
    try:
        with open(SHARES_FILE, "r") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_shares(data):
    tmp = SHARES_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, SHARES_FILE)


# ============================================================
# LIBRARY OWNERSHIP
# ============================================================
def _load_library():
    try:
        with open(LIBRARY_DB, "r") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_library(data):
    tmp = LIBRARY_DB + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, LIBRARY_DB)


def _register_file(filename, owner):
    lib = _load_library()
    lib[filename] = {"owner": owner, "created": time.time()}
    _save_library(lib)


def _unregister_file(filename):
    lib = _load_library()
    lib.pop(filename, None)
    _save_library(lib)


def _file_owner(filename):
    return _load_library().get(filename, {}).get("owner")


# ============================================================
# USER-TO-USER SHARES
# ============================================================
def _load_user_shares():
    try:
        with open(USER_SHARES_FILE, "r") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_user_shares(data):
    tmp = USER_SHARES_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, USER_SHARES_FILE)


def _share_key(filename, owner):
    return f"{owner}::{filename}"


def _user_can_access(username, filename):
    """True if `username` may play/see `filename`."""
    owner, path = _find_anywhere(filename)
    if path is None:
        return False
    if owner == username:
        return True
    ushares = _load_user_shares()
    for entry in ushares.values():
        if entry.get("filename") == filename and username in entry.get("shared_with", []):
            return True
    return False


def _library_for(username):
    """Return list of filenames owned by `username` OR shared with them."""
    result = []
    seen = set()

    # Own files
    udir = _user_dir(username)
    if os.path.isdir(udir):
        for fn in os.listdir(udir):
            if supported_file(fn) and os.path.isfile(os.path.join(udir, fn)):
                if fn not in seen:
                    seen.add(fn)
                    result.append(fn)

    # Shared with me
    ushares = _load_user_shares()
    for entry in ushares.values():
        if username in entry.get("shared_with", []):
            fn = entry["filename"]
            if fn not in seen:
                owner = entry.get("owner")
                if owner and _locate(owner, fn):
                    seen.add(fn)
                    result.append(fn)

    return result


# ============================================================
# MIGRATION: move legacy files into admin's folder on first run
# ============================================================
def migrate_legacy_files():
    """Move files from legacy AUDIO_FOLDER/UPLOAD_FOLDER to music/admin/."""
    admin = _ADMIN_USERNAME
    admin_dir = _ensure_user_dir(admin)
    lib = _load_library()
    moved = 0

    legacy_dirs = []
    for d in (LEGACY_AUDIO_FOLDER, LEGACY_UPLOAD_FOLDER):
        if d and os.path.isdir(d):
            legacy_dirs.append(d)

    for src_dir in legacy_dirs:
        try:
            entries = os.listdir(src_dir)
        except OSError:
            continue
        for fn in entries:
            if not supported_file(fn):
                continue
            src = os.path.join(src_dir, fn)
            if not os.path.isfile(src):
                continue
            # Skip if already owned or already migrated
            if fn in lib and _locate(lib[fn]["owner"], fn):
                continue
            dst = os.path.join(admin_dir, fn)
            if os.path.isfile(dst):
                continue
            try:
                shutil.move(src, dst)
                lib[fn] = {"owner": admin, "created": time.time()}
                moved += 1
            except OSError:
                continue

    if moved:
        _save_library(lib)
        print(f"[migration] moved {moved} legacy file(s) into {admin_dir}")


# ============================================================
# AUTH
# ============================================================
login_manager = LoginManager()
login_manager.init_app(app)


class User(UserMixin):
    def __init__(self, user_id):
        self.id = user_id


@login_manager.unauthorized_handler
def _unauthorized():
    if _wants_json():
        return jsonify({"error": "Session expired — sign in again"}), 401
    return redirect(url_for("login", next=request.path))


@login_manager.user_loader
def load_user(user_id):
    users = _load_users()
    if user_id not in users:
        return None
    return User(user_id)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        users = _load_users()
        account = users.get(username)
        if account and check_password_hash(account["password_hash"], password):
            login_user(User(username))
            next_url = request.args.get("next")
            if next_url and next_url.startswith("/") and not next_url.startswith("//"):
                return redirect(next_url)
            return redirect(url_for("index"))
        flash("Invalid username or password", "error")
    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("index"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm  = request.form.get("confirm", "")

        if not username or not password:
            flash("Username and password are required", "error")
        elif len(username) < 3 or len(username) > 32:
            flash("Username must be 3–32 characters", "error")
        elif not all(c.isalnum() or c in "-_." for c in username):
            flash("Username may only contain letters, numbers, -, _, .", "error")
        elif len(password) < 4:
            flash("Password must be at least 4 characters", "error")
        elif password != confirm:
            flash("Passwords do not match", "error")
        else:
            users = _load_users()
            if username in users:
                flash("That username is already taken", "error")
            else:
                users[username] = {
                    "password_hash": generate_password_hash(password),
                    "created": time.time(),
                    "is_admin": False,
                    "playlist": [],
                }
                _save_users(users)
                _ensure_user_dir(username)
                login_user(User(username))
                flash("Welcome! Your account was created.", "success")
                return redirect(url_for("index"))
    return render_template("register.html")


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
    proc_dir = "/proc"
    try:
        for pid in os.listdir(proc_dir):
            if not pid.isdigit():
                continue
            comm_path = os.path.join(proc_dir, pid, "comm")
            try:
                with open(comm_path, "r") as f:
                    if f.read().strip() in process_names:
                        return True
            except (OSError, PermissionError):
                continue
    except OSError:
        pass
    return False


def get_system_status():
    return {
        "dlna_status":    "Running" if process_running({"minidlnad", "minidlna"}) else "Offline",
        "airplay_status": "Running" if process_running({"shairport-sync"}) else "Offline",
    }


# ============================================================
# METADATA
# ============================================================
def _default_metadata(filename):
    return {
        "filename": filename,
        "title":    os.path.splitext(filename)[0],
        "artist":   "Unknown Artist",
        "album":    "Unknown Album",
        "duration": 0,
    }


def get_metadata(owner, filename):
    path = _locate(owner, filename)
    if path is None:
        return _default_metadata(filename)
    try:
        stat = os.stat(path)
        key = (owner, filename)
        cached = METADATA_CACHE.get(key)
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

        METADATA_CACHE[key] = {"mtime": stat.st_mtime, "size": stat.st_size, "data": data}
        return data
    except Exception:
        return _default_metadata(filename)


def get_music_library(username):
    files = []
    for filename in _library_for(username):
        owner = _file_owner(filename) or username
        meta = get_metadata(owner, filename)
        meta["owner"] = owner
        meta["is_mine"] = (owner == username)
        files.append(meta)
    files.sort(key=lambda item: (item["artist"].lower(), item["title"].lower()))
    return files


# ============================================================
# ROUTES
# ============================================================
@app.route("/")
@login_required
def index():
    files  = get_music_library(current_user.id)
    status = get_system_status()
    return render_template(
        "index.html",
        files=files,
        username=current_user.id,
        dlna_status=status["dlna_status"],
        airplay_status=status["airplay_status"],
        playlist=_load_user_playlist(current_user.id),
        public_url=PUBLIC_URL.rstrip("/"),
    )


# ============================================================
# UPLOAD
# ============================================================
@app.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    if request.method == "POST":
        results = []
        _ensure_user_dir(current_user.id)

        for file in request.files.getlist("files"):
            if not file or not file.filename:
                continue
            filename = secure_filename(file.filename)
            if not filename or not supported_file(filename):
                results.append({"name": file.filename, "status": "skipped",
                                "reason": "Unsupported format"})
                continue
            if _locate(current_user.id, filename):
                results.append({"name": filename, "status": "skipped",
                                "reason": "You already uploaded this file"})
                continue
            try:
                dst = os.path.join(_user_dir(current_user.id), filename)
                file.save(dst)
                _register_file(filename, current_user.id)
                results.append({"name": filename, "status": "uploaded"})
            except OSError:
                results.append({"name": filename, "status": "skipped",
                                "reason": "Could not write file"})

        uploaded = sum(r["status"] == "uploaded" for r in results)
        skipped  = len(results) - uploaded

        if _wants_json():
            return jsonify({"uploaded": uploaded, "skipped": skipped, "results": results})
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
# STREAMING
# ============================================================
@app.route("/music/<path:filename>")
@login_required
def stream_audio(filename):
    if not supported_file(filename):
        abort(404)
    if not _user_can_access(current_user.id, filename):
        abort(403)
    owner, path = _find_anywhere(filename)
    if path is None:
        abort(404)
    response = send_from_directory(
        os.path.dirname(path),
        filename,
        mimetype=(mimetypes.guess_type(filename)[0] or "application/octet-stream"),
        conditional=True,
    )
    response.headers["Accept-Ranges"] = "bytes"
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response


@app.route("/download/<path:filename>")
@login_required
def download_audio(filename):
    if not supported_file(filename):
        abort(404)
    if not _user_can_access(current_user.id, filename):
        abort(403)
    owner, path = _find_anywhere(filename)
    if path is None:
        abort(404)
    return send_from_directory(
        os.path.dirname(path),
        filename,
        as_attachment=True,
        download_name=filename,
        mimetype=mimetypes.guess_type(filename)[0] or "application/octet-stream",
    )


# ============================================================
# PLAYLIST
# ============================================================
@app.route("/playlist", methods=["GET", "POST"])
@login_required
def playlist():
    if request.method == "POST":
        selected = request.form.getlist("selected_files")
        selected = [fn for fn in selected if _user_can_access(current_user.id, fn)]
        _save_user_playlist(current_user.id, selected)
        flash("Playlist saved", "success")
        return redirect(url_for("index"))
    return jsonify({"playlist": _load_user_playlist(current_user.id)})


@app.route("/play_single", methods=["POST"])
@login_required
def play_single():
    filename = request.form.get("filename", "")
    if not filename or not supported_file(filename) or not _user_can_access(current_user.id, filename):
        return jsonify({"success": False, "message": "Music file not found"}), 404
    _save_user_playlist(current_user.id, [filename])
    return jsonify({"success": True, "message": "Now playing", "filename": filename})


# ============================================================
# DELETE
# ============================================================
@app.route("/delete", methods=["POST"])
@login_required
def delete():
    filename = request.form.get("filename", "")
    if not filename or not supported_file(filename):
        return jsonify({"success": False, "message": "Invalid filename"}), 400

    owner = _file_owner(filename)
    users = _load_users()
    is_admin = users.get(current_user.id, {}).get("is_admin", False)
    if owner is None:
        owner, _ = _find_anywhere(filename)
    if owner != current_user.id and not is_admin:
        return jsonify({"success": False, "message": "Only the owner can delete this"}), 403

    owner_guess = owner or current_user.id
    path = _locate(owner_guess, filename)
    if path is None:
        owner, path = _find_anywhere(filename)
    if path is None:
        return jsonify({"success": False, "message": "File not found"}), 404

    try:
        os.remove(path)
        _unregister_file(filename)
        METADATA_CACHE.pop((owner_guess, filename), None)

        # Remove from all users' playlists
        users = _load_users()
        changed = False
        for u in users.values():
            if filename in u.get("playlist", []):
                u["playlist"].remove(filename)
                changed = True
        if changed:
            _save_users(users)

        # Revoke public shares
        shares = _load_shares()
        changed = False
        for tok, info in list(shares.items()):
            if info.get("filename") == filename:
                del shares[tok]
                changed = True
        if changed:
            _save_shares(shares)

        # Revoke user-to-user shares
        ushares = _load_user_shares()
        changed = False
        for key, info in list(ushares.items()):
            if info.get("filename") == filename:
                del ushares[key]
                changed = True
        if changed:
            _save_user_shares(ushares)

        return jsonify({"success": True, "message": f"Deleted {filename}"})
    except OSError as e:
        return jsonify({"success": False, "message": str(e)}), 500


# ============================================================
# PUBLIC SHARE LINKS
# ============================================================
@app.route("/share/<path:filename>", methods=["POST"])
@login_required
def create_share(filename):
    if not supported_file(filename) or not _user_can_access(current_user.id, filename):
        return jsonify({"success": False, "message": "File not found"}), 404

    token = uuid.uuid4().hex[:12]
    shares = _load_shares()
    shares[token] = {"filename": filename, "owner": current_user.id, "created": time.time()}
    _save_shares(shares)
    return jsonify({"success": True, "url": f"{PUBLIC_URL.rstrip('/')}/s/{token}", "token": token})


def _shared_file_path(filename):
    owner, path = _find_anywhere(filename)
    return owner, path


@app.route("/s/<token>")
def shared_page(token):
    info = _load_shares().get(token)
    if not info:
        abort(404)
    filename = info["filename"]
    owner, path = _shared_file_path(filename)
    if path is None:
        abort(404)
    meta = get_metadata(owner, filename)
    return render_template("share.html", token=token, meta=meta,
                           filename=filename, public_url=PUBLIC_URL.rstrip("/"))


@app.route("/s/<token>/stream")
def shared_stream(token):
    info = _load_shares().get(token)
    if not info:
        abort(404)
    filename = info["filename"]
    owner, path = _shared_file_path(filename)
    if path is None:
        abort(404)
    response = send_from_directory(
        os.path.dirname(path), filename,
        mimetype=mimetypes.guess_type(filename)[0] or "application/octet-stream",
        conditional=True,
    )
    response.headers["Accept-Ranges"] = "bytes"
    return response


@app.route("/s/<token>/download")
def shared_download(token):
    info = _load_shares().get(token)
    if not info:
        abort(404)
    filename = info["filename"]
    owner, path = _shared_file_path(filename)
    if path is None:
        abort(404)
    return send_from_directory(
        os.path.dirname(path), filename,
        as_attachment=True, download_name=filename,
        mimetype=mimetypes.guess_type(filename)[0] or "application/octet-stream",
    )


@app.route("/api/shares")
@login_required
def api_shares():
    shares = _load_shares()
    mine = []
    for token, info in shares.items():
        if info.get("owner") == current_user.id and _find_anywhere(info["filename"])[1]:
            mine.append({
                "token": token,
                "filename": info["filename"],
                "url": f"{PUBLIC_URL.rstrip('/')}/s/{token}",
                "created": info.get("created"),
            })
    return jsonify(mine)


@app.route("/api/shares/<token>", methods=["DELETE"])
@login_required
def revoke_share(token):
    shares = _load_shares()
    info = shares.get(token)
    if not info:
        return jsonify({"success": False, "message": "Not found"}), 404
    users = _load_users()
    is_admin = users.get(current_user.id, {}).get("is_admin", False)
    if info.get("owner") != current_user.id and not is_admin:
        return jsonify({"success": False, "message": "Not your share"}), 403
    del shares[token]
    _save_shares(shares)
    return jsonify({"success": True})


# ============================================================
# USER-TO-USER SHARES
# ============================================================
@app.route("/share_to_user/<path:filename>", methods=["POST"])
@login_required
def share_to_user(filename):
    if not supported_file(filename) or not _user_can_access(current_user.id, filename):
        return jsonify({"success": False, "message": "File not found"}), 404

    data = request.get_json(silent=True) or {}
    targets = data.get("usernames", [])
    if not isinstance(targets, list):
        return jsonify({"success": False, "message": "Invalid target list"}), 400

    users = _load_users()
    valid = [u for u in targets if isinstance(u, str) and u in users and u != current_user.id]
    if not valid:
        return jsonify({"success": False, "message": "No valid users selected"}), 400

    ushares = _load_user_shares()
    key = _share_key(filename, current_user.id)
    entry = ushares.setdefault(key, {
        "filename": filename, "owner": current_user.id,
        "shared_with": [], "created": time.time(),
    })
    for u in valid:
        if u not in entry["shared_with"]:
            entry["shared_with"].append(u)
    _save_user_shares(ushares)
    return jsonify({"success": True, "shared_with": entry["shared_with"]})


@app.route("/api/shares_to_users/<path:filename>", methods=["GET"])
@login_required
def api_shares_to_users(filename):
    ushares = _load_user_shares()
    key = _share_key(filename, current_user.id)
    entry = ushares.get(key)
    return jsonify({
        "shared_with": entry.get("shared_with", []) if entry else [],
        "can_manage": _file_owner(filename) == current_user.id,
    })


@app.route("/api/shares_to_users/<path:filename>/<username>", methods=["DELETE"])
@login_required
def unshare_from_user(filename, username):
    ushares = _load_user_shares()
    key = _share_key(filename, current_user.id)
    entry = ushares.get(key)
    if not entry:
        return jsonify({"success": False, "message": "No share found"}), 404
    if username in entry["shared_with"]:
        entry["shared_with"].remove(username)
        if not entry["shared_with"]:
            del ushares[key]
        _save_user_shares(ushares)
    return jsonify({"success": True})


@app.route("/api/shares_incoming")
@login_required
def api_shares_incoming():
    ushares = _load_user_shares()
    me = current_user.id
    result = []
    for entry in ushares.values():
        if me in entry.get("shared_with", []):
            fn = entry["filename"]
            if _locate(entry.get("owner"), fn):
                meta = get_metadata(entry["owner"], fn)
                meta["owner"] = entry["owner"]
                result.append(meta)
    result.sort(key=lambda x: (x["artist"].lower(), x["title"].lower()))
    return jsonify(result)


# ============================================================
# ACCOUNT
# ============================================================
@app.route("/account")
@login_required
def account():
    return render_template("account.html", username=current_user.id,
                           public_url=PUBLIC_URL.rstrip("/"))


@app.route("/account/delete", methods=["POST"])
@login_required
def delete_account():
    username = current_user.id
    users = _load_users()
    me = users.get(username, {})
    if me.get("is_admin"):
        admin_count = sum(1 for u in users.values() if u.get("is_admin"))
        if admin_count <= 1:
            flash("Cannot delete the only admin account", "error")
            return redirect(url_for("account"))

    # Delete user's own files
    udir = _user_dir(username)
    lib = _load_library()
    if os.path.isdir(udir):
        for fn in os.listdir(udir):
            lib.pop(fn, None)
        try:
            shutil.rmtree(udir)
        except OSError:
            pass
    _save_library(lib)

    # Revoke public shares
    shares = _load_shares()
    changed = False
    for tok, info in list(shares.items()):
        if info.get("owner") == username:
            del shares[tok]
            changed = True
    if changed:
        _save_shares(shares)

    # Revoke user-to-user shares
    ushares = _load_user_shares()
    changed = False
    for key, entry in list(ushares.items()):
        if entry.get("owner") == username:
            del ushares[key]
            changed = True
        elif username in entry.get("shared_with", []):
            entry["shared_with"].remove(username)
            if not entry["shared_with"]:
                del ushares[key]
            changed = True
    if changed:
        _save_user_shares(ushares)

    users.pop(username, None)
    _save_users(users)
    logout_user()
    flash("Your account has been deleted", "success")
    return redirect(url_for("login"))


@app.route("/api/users")
@login_required
def api_users():
    users = _load_users()
    return jsonify([
        {"username": u, "is_admin": bool(info.get("is_admin")), "is_self": u == current_user.id}
        for u, info in users.items()
    ])


# ============================================================
# API
# ============================================================
@app.route("/api/library")
@login_required
def api_library():
    return jsonify(get_music_library(current_user.id))


@app.route("/api/status")
@login_required
def api_status():
    return jsonify(get_system_status())


@app.route("/api/playlist")
@login_required
def api_playlist():
    return jsonify(_load_user_playlist(current_user.id))


# ============================================================
# STARTUP
# ============================================================
migrate_legacy_files()

if __name__ == "__main__":
    app.run(host=config.HOST, port=config.PORT, debug=False, threaded=True)
