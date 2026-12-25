from pathlib import Path
from datetime import datetime, timedelta, timezone
import hashlib, hmac, re, secrets, sqlite3, threading, uuid, time
import numpy as np
import soundfile as sf
import torch
from flask import Flask, jsonify, request, send_from_directory, abort, g
from flask_cors import CORS

ROOT = Path(__file__).resolve().parent
AUDIO_DIR = ROOT / "generated"
AUDIO_DIR.mkdir(exist_ok=True)
DB_PATH = ROOT / "tjim1_accounts.sqlite3"
MODEL_ID = "facebook/musicgen-small"
DEVICE = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
DEVICE_NAME = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU"
ALLOWED_SECONDS = (15, 30, 45, 60)
SESSION_HOURS = 24

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
CORS(app, resources={
    r"/api/*": {"origins": ["https://mykogameryt.github.io", "http://127.0.0.1:8765", "http://localhost:8765"],
                "allow_headers": ["Content-Type", "Authorization"], "methods": ["GET", "POST", "OPTIONS"]},
    r"/audio/*": {"origins": ["https://mykogameryt.github.io", "http://127.0.0.1:8765", "http://localhost:8765"],
                  "allow_headers": ["Authorization"], "methods": ["GET", "OPTIONS"]}
})

def db():
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            salt BLOB NOT NULL,
            password_hash BLOB NOT NULL,
            created_at TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            expires_at TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS tracks (
            filename TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            created_at TEXT NOT NULL,
            seconds REAL NOT NULL,
            bytes INTEGER NOT NULL
        )""")
init_db()

# Simple per-IP throttling. Data is intentionally kept only in server memory.
attempts = {}
attempt_lock = threading.Lock()
def allow_attempt(bucket, limit, window):
    now = time.time()
    ip = request.headers.get("CF-Connecting-IP") or request.remote_addr or "unknown"
    key = (bucket, ip)
    with attempt_lock:
        values = [stamp for stamp in attempts.get(key, []) if now - stamp < window]
        if len(values) >= limit:
            attempts[key] = values
            return False
        values.append(now)
        attempts[key] = values
        return True

def password_digest(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)

def issue_session(user_id):
    token = secrets.token_urlsafe(48)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    expiry = datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS)
    with db() as con:
        con.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
                    (token_hash, user_id, expiry.isoformat()))
    return token

@app.before_request
def authenticate():
    g.user_id = None
    if request.method == "OPTIONS":
        return None
    if request.path in ("/api/register", "/api/login", "/api/health") or not request.path.startswith(("/api/", "/audio/")):
        return None
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return jsonify({"error": "Please log in to continue."}), 401
    token = auth[7:].strip()
    if len(token) < 40:
        return jsonify({"error": "Your session is invalid. Please log in again."}), 401
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    with db() as con:
        row = con.execute("""SELECT user_id FROM sessions
            WHERE token_hash=? AND expires_at>?""", (token_hash, now)).fetchone()
    if row is None:
        return jsonify({"error": "Your session expired. Please log in again."}), 401
    g.user_id = row["user_id"]

@app.get("/")
def home():
    return send_from_directory(ROOT, "index.html")

@app.post("/api/register")
def register():
    if not allow_attempt("register", 4, 3600):
        return jsonify({"error": "Too many sign-up attempts. Try again later."}), 429
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    if not re.fullmatch(r"[A-Za-z0-9_]{3,24}", username):
        return jsonify({"error": "Username must be 3-24 characters: letters, numbers or underscores."}), 400
    if len(password) < 10 or len(password) > 128:
        return jsonify({"error": "Password must be between 10 and 128 characters."}), 400
    salt = secrets.token_bytes(16)
    digest = password_digest(password, salt)
    try:
        with db() as con:
            cur = con.execute("INSERT INTO users(username,salt,password_hash,created_at) VALUES(?,?,?,?)",
                              (username, salt, digest, datetime.now(timezone.utc).isoformat()))
            user_id = cur.lastrowid
    except sqlite3.IntegrityError:
        return jsonify({"error": "That username is already taken. Choose another."}), 409
    return jsonify({"ok": True, "username": username, "token": issue_session(user_id), "expires_in": SESSION_HOURS * 3600})

@app.post("/api/login")
def login():
    if not allow_attempt("login", 8, 600):
        return jsonify({"error": "Too many login attempts. Wait a little and try again."}), 429
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    with db() as con:
        row = con.execute("SELECT id,salt,password_hash,username FROM users WHERE username=?",
                          (username,)).fetchone()
    # Perform a hash even for unknown usernames to reduce username timing leaks.
    salt = row["salt"] if row else b"\x00" * 16
    expected = row["password_hash"] if row else b"\x00" * 32
    actual = password_digest(password[:128], salt)
    if row is None or not hmac.compare_digest(actual, expected):
        return jsonify({"error": "Incorrect username or password."}), 401
    return jsonify({"ok": True, "username": row["username"], "token": issue_session(row["id"]), "expires_in": SESSION_HOURS * 3600})

@app.route("/api/login", methods=["OPTIONS"])
@app.route("/api/register", methods=["OPTIONS"])
def auth_preflight():
    return "", 204

@app.post("/api/logout")
def logout():
    token = request.headers.get("Authorization", "")[7:].strip()
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with db() as con:
        con.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
    return jsonify({"ok": True})

@app.get("/api/status")
def status():
    with db() as con:
        user = con.execute("SELECT username FROM users WHERE id=?", (g.user_id,)).fetchone()
    gpu_info = None
    if torch.cuda.is_available():
        props = torch.cuda.get_device_properties(0)
        gpu_info = {"name": props.name, "total_memory_mb": round(props.total_memory / 1024**2),
                    "allocated_memory_mb": round(torch.cuda.memory_allocated(0) / 1024**2),
                    "reserved_memory_mb": round(torch.cuda.memory_reserved(0) / 1024**2)}
    return jsonify({"ok": True, "username": user["username"] if user else "user",
                    "engine": "MusicGen Small", "device": DEVICE_NAME, "gpu": gpu_info,
                    "model_parameters": model_parameters, "model_weight_mib": round(model_weight_bytes / 1024**2, 1),
                    "loaded": model is not None, "loading": loading,
                    "busy": generation_lock.locked(), "error": load_error,
                    "mode": "instrumental", "max_seconds": 60})

@app.get("/api/tracks")
def tracks():
    with db() as con:
        rows = con.execute("SELECT filename,created_at,bytes,seconds FROM tracks WHERE user_id=? ORDER BY created_at DESC LIMIT 20",
                           (g.user_id,)).fetchall()
    return jsonify([{"name": r["filename"], "url": f"/audio/{r['filename']}",
                     "created": r["created_at"], "bytes": r["bytes"], "seconds": r["seconds"]} for r in rows])

@app.get("/audio/<path:filename>")
def audio(filename):
    if Path(filename).name != filename or not filename.endswith(".wav"):
        abort(404)
    with db() as con:
        row = con.execute("SELECT 1 FROM tracks WHERE filename=? AND user_id=?", (filename, g.user_id)).fetchone()
    if row is None:
        abort(404)
    return send_from_directory(AUDIO_DIR, filename, as_attachment=False)

model = None
processor = None
model_parameters = 0
model_weight_bytes = 0
model_lock = threading.Lock()
generation_lock = threading.Lock()
loading = False
load_error = None

@app.get("/api/health")
def health():
    gpu_info = None
    if torch.cuda.is_available():
        props = torch.cuda.get_device_properties(0)
        gpu_info = {
            "name": props.name,
            "total_memory_mb": round(props.total_memory / 1024**2),
            "allocated_memory_mb": round(torch.cuda.memory_allocated(0) / 1024**2),
            "reserved_memory_mb": round(torch.cuda.memory_reserved(0) / 1024**2)
        }
    return jsonify({
        "ok": True,
        "engine": "MusicGen Small",
        "device": DEVICE_NAME,
        "gpu": gpu_info,
        "loaded": model is not None,
        "loading": loading,
        "model_parameters": model_parameters,
        "model_weight_mib": round(model_weight_bytes / 1024**2, 1)
    })

def load_model():
    global model, processor, loading, load_error, model_parameters, model_weight_bytes
    if model is not None:
        return
    with model_lock:
        if model is not None:
            return
        loading = True
        load_error = None
        try:
            torch.set_num_threads(4)
            from transformers import AutoProcessor, MusicgenForConditionalGeneration
            processor = AutoProcessor.from_pretrained(MODEL_ID)
            model = MusicgenForConditionalGeneration.from_pretrained(
                MODEL_ID,
                torch_dtype=torch.float32,
                low_cpu_mem_usage=True,
                attn_implementation="eager",
            )
            app.logger.info("Loading MusicGen on %s", DEVICE_NAME)
            model.to(DEVICE)
            model.eval()
            model_parameters = sum(p.numel() for p in model.parameters())
            model_weight_bytes = sum(p.numel() * p.element_size() for p in model.parameters())
            vram = torch.cuda.memory_allocated(0) / 1024**2 if torch.cuda.is_available() else 0
            app.logger.info("MusicGen loaded on %s | parameters=%s | weights=%.2f GiB | VRAM allocated=%.0f MiB",
                            DEVICE_NAME, f"{model_parameters:,}", model_weight_bytes / 1024**3, vram)
        except Exception as exc:
            load_error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            loading = False

def generate_segment(prompt, seconds):
    inputs = processor(text=[prompt + ", instrumental music, no vocals, no singing, no speech"],
                       padding=True, return_tensors="pt")
    inputs = inputs.to(DEVICE)
    with torch.inference_mode():
        output = model.generate(**inputs, do_sample=True, guidance_scale=3, max_new_tokens=seconds * 50)
    return output[0].detach().cpu().numpy().T

@app.post("/api/generate")
def generate():
    data = request.get_json(silent=True) or {}
    prompt = str(data.get("prompt", "")).strip()
    try:
        seconds = int(data.get("seconds", 15))
    except (TypeError, ValueError):
        seconds = 15
    if not prompt:
        return jsonify({"error": "Write a music prompt first."}), 400
    if len(prompt) > 500:
        return jsonify({"error": "Keep the prompt under 500 characters."}), 400
    if seconds not in ALLOWED_SECONDS:
        return jsonify({"error": "Choose 15, 30, 45 or 60 seconds."}), 400
    if not generation_lock.acquire(blocking=False):
        return jsonify({"error": "Tjim1 is busy making another track. Please wait."}), 409
    try:
        load_model()
        sample_rate = int(processor.feature_extractor.sampling_rate)
        segments = []
        remaining = seconds
        index = 0
        while remaining > 0:
            length = min(30, remaining)
            segment_prompt = prompt if index == 0 else prompt + ", same musical style and instrumentation, a natural continuation"
            app.logger.info("Generating segment %s (%s seconds)", index + 1, length)
            segments.append(generate_segment(segment_prompt, length))
            remaining -= length
            index += 1
        waveform = np.concatenate(segments, axis=0) if len(segments) > 1 else segments[0]
        if len(segments) > 1:
            fade = max(1, int(sample_rate * 0.18))
            midpoint = segments[0].shape[0]
            left, right = max(0, midpoint - fade), min(waveform.shape[0], midpoint + fade)
            count = right - left
            if count > 1:
                ramp = np.linspace(1.0, 0.0, count, dtype=np.float32)
                waveform[left:right, :] *= (0.65 + 0.35 * np.abs(2 * ramp - 1))[:, None]
        filename = f"tjim1_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.wav"
        output_path = AUDIO_DIR / filename
        sf.write(output_path, waveform, sample_rate, subtype="PCM_16")
        actual = waveform.shape[0] / sample_rate
        created = datetime.now(timezone.utc).isoformat(timespec="minutes")
        with db() as con:
            con.execute("INSERT INTO tracks(filename,user_id,created_at,seconds,bytes) VALUES(?,?,?,?,?)",
                        (filename, g.user_id, created, round(actual, 2), output_path.stat().st_size))
        return jsonify({"ok": True, "name": filename, "url": f"/audio/{filename}",
                        "sample_rate": sample_rate, "seconds_requested": seconds,
                        "seconds_actual": round(actual, 2), "segments": len(segments)})
    except Exception:
        app.logger.exception("Music generation failed")
        return jsonify({"error": "Music generation failed. Check the host PC console for details."}), 500
    finally:
        generation_lock.release()

if __name__ == "__main__":
    print("Tjim1 instrumental engine: http://127.0.0.1:8765/")
    print(f"Compute device: {DEVICE_NAME}")
    if torch.cuda.is_available():
        print(f"GPU VRAM: {torch.cuda.get_device_properties(0).total_memory / 1024**3:.2f} GiB")
    print("Account login is enabled. Passwords are hashed locally; sessions expire after 24 hours.")
    app.logger.setLevel("INFO")
    load_model()
    app.run(host="127.0.0.1", port=8765, threaded=True)
