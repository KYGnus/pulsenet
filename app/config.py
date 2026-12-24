import os

# ============================================================
# Legacy paths — used ONCE for migration on first run
# After migration these are ignored. Do NOT rely on them.
# ============================================================
AUDIO_FOLDER  = "/home/koosha/Music/koosha"
UPLOAD_FOLDER = "/home/koosha/Music/koosha"

SUPPORTED_FORMATS = (".mp3", ".flac", ".wav", ".aac", ".aiff",
                     ".dsd", ".ogg", ".alac", ".m4a", ".opus")

# ============================================================
# Admin bootstrap (only used to create the first admin account)
# ============================================================
ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "admin"

SECRET_KEY     = "PulseNET-Linux-Powered"
MAX_UPLOAD_MB  = 100
HOST           = "0.0.0.0"
PORT           = 5005

# ============================================================
# Storage
# ============================================================
APP_DATA_DIR     = os.environ.get("APP_DATA_DIR", "./pulsenet-data")

USERS_DB         = os.path.join(APP_DATA_DIR, "users.json")
MUSIC_DIR        = os.path.join(APP_DATA_DIR, "music")          # per-user subfolders
LIBRARY_DB       = os.path.join(APP_DATA_DIR, "library.json")
USER_SHARES_FILE = os.path.join(APP_DATA_DIR, "user_shares.json")
SHARES_FILE      = os.path.join(APP_DATA_DIR, "public_shares.json")

# Public URL used when generating share links.
PUBLIC_URL = "http://192.168.1.100:5005"
