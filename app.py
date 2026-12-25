import os
import logging
from pathlib import Path
from datetime import datetime, timedelta, timezone
import hashlib, hmac, re, secrets, sqlite3, threading, uuid, time
import numpy as np
import soundfile as sf
import torch
from flask import Flask, jsonify, request, send_from_directory, abort, g
from flask_cors import CORS

ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)
os.environ.setdefault("HF_HOME", r"D:\Tjim1-HFCache")
AUDIO_DIR = ROOT / "generated"
AUDIO_DIR.mkdir(exist_ok=True)
DB_PATH = ROOT / "tjim1_accounts.sqlite3"
APP_VERSION = "1.1"
MODEL_ID = "facebook/musicgen-small"
DEVICE = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
DEVICE_NAME = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU"
ALLOWED_SECONDS = (15, 30, 45, 60)
SESSION_HOURS = 24

app = Flask(__name__)
server_log = logging.FileHandler(LOG_DIR / "server.log", encoding="utf-8")
server_log.setLevel(logging.INFO)
server_log.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
app.logger.addHandler(server_log)
app.logger.setLevel(logging.INFO)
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
        columns = {row["name"] for row in con.execute("PRAGMA table_info(tracks)")}
        if "title" not in columns:
            con.execute("ALTER TABLE tracks ADD COLUMN title TEXT")
        con.execute("""CREATE TABLE IF NOT EXISTS title_words (
            category TEXT NOT NULL, word TEXT NOT NULL,
            PRIMARY KEY(category, word)
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS title_patterns (
            id INTEGER PRIMARY KEY AUTOINCREMENT, pattern TEXT NOT NULL UNIQUE
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS title_history (
            user_id INTEGER NOT NULL REFERENCES users(id),
            title TEXT NOT NULL COLLATE NOCASE,
            created_at TEXT NOT NULL,
            PRIMARY KEY(user_id, title)
        )""")
        word_bank = {
            "adjective": "Neon|Velvet|Midnight|Golden|Electric|Silent|Crystal|Lunar|Solar|Fading|Endless|Hidden|Distant|Lucid|Infinite|Frozen|Hollow|Gentle|Wild|Ethereal|Radiant|Dreaming|Fallen|Shimmering|Weightless|Restless|Blue|Silver|Amber|Scarlet|Violet|Crimson|Soft|Bright|Lost|Ancient|Cosmic|Digital|Fractured|Blooming|Burning|Quiet|Floating|Dancing|Echoing|Mystic|Parallel|Afterglow|Starlit|Oceanic",
            "noun": "Dreams|Echoes|Horizons|Memories|Signals|Skies|Shadows|Mirrors|Lights|Waves|Hearts|Secrets|Stories|Worlds|Motion|Silence|Colors|Clouds|Promises|Fragments|Frequency|Gravity|Reflections|Illusions|Comets|Oceans|Forests|Citylights|Daybreak|Afterglow|Nightfall|Stardust|Rivers|Mountains|Windows|Footsteps|Fireflies|Paradise|Distance|Wonder|Rainfall|Sunrise|Moonlight|Heartbeat|Runaways|Mirage|Sanctuary|Passages|Constellations|Tides",
            "place": "Tokyo|The Blue Room|Another World|The Skyline|Dreamland|The Coast|Elsewhere|The Last Station|New Atlantis|The Night City|Parallel Lines|The Quiet Shore|The Observatory|The Underground|A Faraway Place|The Open Road|The Outer Ring|The Glass Garden|The Deep Space|The Rooftops|The Lost Arcade|The Hidden Valley|The Empty Theatre|The Floating Island",
            "time": "Tonight|At Dawn|After Hours|Before Sunrise|Past Midnight|One More Time|Until Morning|Forever Ago|The Long Way Home|Between Seconds|After the Rain|When We Were Young|Beyond Tomorrow|At the Edge of Time",
            "music": "Melody|Rhythm|Frequency|Harmony|Reverb|Daydream|Overture|Interlude|Nocturne|Serenade|Soundscape|Symphony|Remix|Pulse|Crescendo|Lullaby|Sonata|Aria|Cadence|Resonance|Tempo|Undertone",
            "motion": "Drifting|Falling|Rising|Running|Floating|Wandering|Chasing|Glowing|Turning|Fading|Awakening|Unfolding|Breaking Through|Coming Home|Letting Go|Taking Flight|Coming Alive",
            "element": "Rain|Fire|Ice|Starlight|Thunder|Ocean|Wind|Sunlight|Snow|Smoke|Glass|Paper|Static|Electricity|Moonlight|Dust|Embers|Water|Light|Shadow|Air|Stone",
            "emotion": "Wonder|Hope|Nostalgia|Freedom|Courage|Peace|Longing|Joy|Solitude|Euphoria|Calm|Anticipation|Serenity|Adventure|Melancholy|Optimism|Curiosity|Awe"
        }
        for category, values in word_bank.items():
            con.executemany("INSERT OR IGNORE INTO title_words(category,word) VALUES(?,?)",
                            [(category, word) for word in values.split("|")])
        patterns = [
            "{adjective} {noun}", "{noun} {time}", "{motion} Through {place}",
"{element} & {noun}", "{adjective} {music}",
            "{noun} in {place}", "{time} {noun}", "{adjective} {element}",
            "{motion} {noun}", "{emotion} in {place}", "{noun} of {element}",
            "{place}: {noun}", "{adjective} {noun} {time}", "{music} for {emotion}",
            "{element} Dreams", "{noun} Without Borders", "The {adjective} {noun}",
            "{time} in {place}", "{motion} Into {noun}", "{emotion} & {element}",
            "{adjective} {place}", "{noun} Above the {element}", "A {adjective} {noun}",
            "{music} of the {noun}", "{motion} Beneath {place}", "{noun} After {time}",
            "{element} Memories", "{adjective} Horizons", "{place} at {time}",
            "{emotion} Frequency", "The Sound of {noun}", "{noun} in Motion",
            "{adjective} Afterglow", "{motion} Through the {noun}", "{music} of {element}"
        ]
        con.executemany("INSERT OR IGNORE INTO title_patterns(pattern) VALUES(?)",
                        [(pattern,) for pattern in patterns])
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

audio_tickets = {}
audio_tickets_lock = threading.Lock()

@app.before_request
def authenticate():
    g.user_id = None
    if request.method == "OPTIONS":
        return None
    if request.path in ("/api/register", "/api/login", "/api/health") or not request.path.startswith(("/api/", "/audio/")):
        return None
    if request.path.startswith("/audio/"):
        ticket = request.args.get("ticket", "")
        now = time.time()
        with audio_tickets_lock:
            entry = audio_tickets.get(ticket)
            if entry and entry[1] > now:
                g.user_id = entry[0]
                return None
            if ticket:
                audio_tickets.pop(ticket, None)
        return jsonify({"error": "Playback link expired. Refresh your library and try again."}), 401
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
                    "version": APP_VERSION, "engine": "Tjim 1.1", "device": DEVICE_NAME, "gpu": gpu_info,
                    "model_parameters": model_parameters, "model_weight_mib": round(model_weight_bytes / 1024**2, 1),
                    "loaded": model is not None, "loading": loading,
                    "busy": generation_lock.locked(), "error": load_error,
                    "mode": "instrumental", "max_seconds": 60})


@app.get("/api/profile")
def profile():
    with db() as con:
        user = con.execute(
            "SELECT username,created_at FROM users WHERE id=?", (g.user_id,)
        ).fetchone()
        stats = con.execute(
            """SELECT COUNT(*) AS tracks, COALESCE(SUM(seconds),0) AS seconds,
                      COALESCE(SUM(bytes),0) AS bytes
               FROM tracks WHERE user_id=?""", (g.user_id,)
        ).fetchone()
    if user is None:
        return jsonify({"error": "Account not found."}), 404
    return jsonify({
        "username": user["username"],
        "created_at": user["created_at"],
        "tracks": stats["tracks"],
        "seconds_generated": round(stats["seconds"], 1),
        "storage_bytes": stats["bytes"],
        "version": APP_VERSION,
        "engine": "Tjim 1.1",
        "device": DEVICE_NAME
    })

@app.get("/api/tracks")
def tracks():
    with db() as con:
        rows = con.execute("SELECT filename,title,created_at,bytes,seconds FROM tracks WHERE user_id=? ORDER BY created_at DESC LIMIT 20",
                           (g.user_id,)).fetchall()
    now = time.time()
    result = []
    with audio_tickets_lock:
        expired = [key for key, value in audio_tickets.items() if value[1] <= now]
        for key in expired:
            audio_tickets.pop(key, None)
        for r in rows:
            ticket = secrets.token_urlsafe(32)
            audio_tickets[ticket] = (g.user_id, now + 1800)
            result.append({"name": r["title"] or r["filename"], "filename": r["filename"],
                           "url": f"/audio/{r['filename']}?ticket={ticket}", "created": r["created_at"],
                           "bytes": r["bytes"], "seconds": r["seconds"]})
    return jsonify(result)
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


generation_jobs = {}
generation_jobs_lock = threading.Lock()

def generate_track_title(prompt, user_id):
    """Create a varied, prompt-aware title from the local SQLite title database."""
    import random
    prompt_lower = prompt.lower()
    genre_hints = {
        "electronic": ["Neon", "Electric", "Digital", "Frequency", "Pulse"],
        "ambient": ["Silent", "Floating", "Weightless", "Drifting", "Atmosphere"],
        "piano": ["Velvet", "Gentle", "Melody", "Nocturne", "Serenade"],
        "lofi": ["Midnight", "Rain", "After Hours", "Quiet", "Nostalgia"],
        "rock": ["Wild", "Burning", "Thunder", "Running", "Scarlet"],
        "cinematic": ["Golden", "Endless", "Horizons", "Overture", "Beyond"],
        "jazz": ["Blue", "Velvet", "Midnight", "Harmony", "After Hours"],
        "orchestral": ["Crystal", "Radiant", "Symphony", "Crescendo", "Starlit"],
        "sad": ["Fading", "Hollow", "Melancholy", "Fallen", "Memories"],
        "happy": ["Bright", "Dancing", "Joy", "Sunrise", "Blooming"],
        "dream": ["Dreams", "Lucid", "Ethereal", "Dreamland", "Stardust"],
        "space": ["Cosmic", "Lunar", "Solar", "Comets", "Deep Space"],
        "ocean": ["Oceanic", "Tides", "Waves", "Coast", "Rainfall"],
        "synth": ["Neon", "Electric", "Violet", "Digital", "Pulse"],
        "relax": ["Calm", "Gentle", "Serenity", "Quiet", "Floating"]
    }
    preferred = []
    for key, words in genre_hints.items():
        if key in prompt_lower:
            preferred.extend(words)
    with db() as con:
        patterns = [row["pattern"] for row in con.execute("SELECT pattern FROM title_patterns")]
        words = {}
        for row in con.execute("SELECT category,word FROM title_words"):
            words.setdefault(row["category"], []).append(row["word"])
        used = {row["title"].casefold() for row in con.execute(
            "SELECT title FROM title_history WHERE user_id=?", (user_id,))}
    if not patterns or not words:
        return "Untitled Tjim1 Track"
    categories = list(words)
    candidates = []
    for _ in range(160):
        pattern = random.choice(patterns)
        title = pattern
        for category in categories:
            if "{" + category + "}" in title:
                pool = words[category]
                if preferred and category in ("adjective", "noun"):
                    matching = [word for word in pool if word.casefold() in
                                {item.casefold() for item in preferred}]
                    if matching and random.random() < 0.7:
                        pool = matching
                title = title.replace("{" + category + "}", random.choice(pool))
        title = re.sub(r"\s+", " ", title).strip()
        title = title[:72]
        if title.casefold() not in used and title not in candidates:
            candidates.append(title)
    if not candidates:
        title = f"{random.choice(words['adjective'])} {random.choice(words['noun'])} {uuid.uuid4().hex[:4]}"
    else:
        title = random.choice(candidates[:24])
    with db() as con:
        con.execute("INSERT OR IGNORE INTO title_history(user_id,title,created_at) VALUES(?,?,?)",
                    (user_id, title, datetime.now(timezone.utc).isoformat()))
    return title


def update_generation_job(job_id, **changes):
    with generation_jobs_lock:
        job = generation_jobs.get(job_id)
        if job is not None:
            job.update(changes)

@app.get("/api/generation/<job_id>")
def generation_status(job_id):
    with generation_jobs_lock:
        job = generation_jobs.get(job_id)
        if job is None or job["user_id"] != g.user_id:
            return jsonify({"error": "Generation job not found."}), 404
        visible = {key: value for key, value in job.items() if key != "user_id"}
    return jsonify(visible)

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
        "version": APP_VERSION,
        "engine": "Tjim 1.1",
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
                torch_dtype=torch.float16,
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

def generate_segment(prompt, seconds, progress_callback=None):
    inputs = processor(text=[prompt + ", instrumental music, no vocals, no singing, no speech"],
                       padding=True, return_tensors="pt")
    inputs = inputs.to(DEVICE)
    target_tokens = seconds * 50
    with torch.inference_mode():
        if progress_callback is None:
            output = model.generate(**inputs, do_sample=True, guidance_scale=3,
                                    max_new_tokens=target_tokens)
        else:
            from transformers import StoppingCriteria, StoppingCriteriaList

            decoder_start_length = 1

            class TokenProgress(StoppingCriteria):
                def __call__(self, input_ids, scores, **kwargs):
                    generated = max(0, input_ids.shape[-1] - decoder_start_length)
                    progress_callback(min(1.0, generated / target_tokens))
                    return False

            output = model.generate(
                **inputs,
                do_sample=True,
                guidance_scale=3,
                max_new_tokens=target_tokens,
                stopping_criteria=StoppingCriteriaList([TokenProgress()])
            )
    if progress_callback:
        progress_callback(1.0)
    return output[0].detach().cpu().numpy().T


def run_generation_job(job_id, user_id, prompt, seconds):
    try:
        update_generation_job(job_id, status="loading", progress=3,
                              message="Preparing the MusicGen model…")
        load_model()
        sample_rate = int(processor.feature_extractor.sampling_rate)
        segments = []
        remaining = seconds
        index = 0
        total_segments = (seconds + 29) // 30

        while remaining > 0:
            length = min(30, remaining)
            segment_number = index + 1
            segment_prompt = prompt if index == 0 else (
                prompt + ", same musical style and instrumentation, a natural continuation"
            )
            base_progress = 8 + (index / total_segments) * 82
            segment_span = 82 / total_segments
            update_generation_job(
                job_id, status="generating", progress=round(base_progress, 1),
                segment=segment_number, segments_total=total_segments,
                segment_progress=0,
                message=f"Generating segment {segment_number} of {total_segments}…"
            )

            def report_segment_progress(fraction):
                progress = base_progress + fraction * segment_span
                update_generation_job(
                    job_id, status="generating", progress=round(progress, 1),
                    segment=segment_number, segments_total=total_segments,
                    segment_progress=round(fraction * 100, 1),
                    message=f"Generating segment {segment_number} of {total_segments}…"
                )

            app.logger.info("Generating segment %s (%s seconds)", segment_number, length)
            segments.append(generate_segment(segment_prompt, length, report_segment_progress))
            remaining -= length
            index += 1

        update_generation_job(job_id, status="saving", progress=94,
                              message="Finishing and saving the audio file…")
        waveform = np.concatenate(segments, axis=0) if len(segments) > 1 else segments[0]
        waveform = np.asarray(waveform, dtype=np.float32)
        if len(segments) > 1:
            fade = max(1, int(sample_rate * 0.18))
            midpoint = segments[0].shape[0]
            left, right = max(0, midpoint - fade), min(waveform.shape[0], midpoint + fade)
            count = right - left
            if count > 1:
                ramp = np.linspace(1.0, 0.0, count, dtype=np.float32)
                waveform[left:right, :] *= (0.65 + 0.35 * np.abs(2 * ramp - 1))[:, None]

        title = generate_track_title(prompt, user_id)
        filename = f"tjim1_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.wav"
        output_path = AUDIO_DIR / filename
        sf.write(output_path, waveform, sample_rate, subtype="PCM_16")
        actual = waveform.shape[0] / sample_rate
        created = datetime.now(timezone.utc).isoformat(timespec="minutes")
        with db() as con:
            con.execute(
                "INSERT INTO tracks(filename,user_id,created_at,seconds,bytes,title) VALUES(?,?,?,?,?,?)",
                (filename, user_id, created, round(actual, 2), output_path.stat().st_size, title)
            )

        update_generation_job(
            job_id, status="completed", progress=100, message=f"Your track is ready: {title}",
            track={
                "name": title, "filename": filename, "url": f"/audio/{filename}",
                "sample_rate": sample_rate, "seconds": round(actual, 2)
            }
        )
    except Exception as exc:
        app.logger.exception("Music generation failed")
        update_generation_job(
            job_id, status="error", progress=0,
            message="Music generation failed. Check the host PC console for details.",
            error_type=type(exc).__name__
        )
    finally:
        generation_lock.release()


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

    job_id = uuid.uuid4().hex
    with generation_jobs_lock:
        generation_jobs[job_id] = {
            "user_id": g.user_id, "status": "queued", "progress": 0,
            "message": "Your request is queued on the host PC.",
            "segment": 0, "segments_total": (seconds + 29) // 30,
            "segment_progress": 0, "created_at": datetime.now(timezone.utc).isoformat()
        }
    try:
        worker = threading.Thread(
            target=run_generation_job,
            args=(job_id, g.user_id, prompt, seconds),
            name=f"Tjim1-generation-{job_id[:8]}",
            daemon=True
        )
        worker.start()
    except Exception:
        generation_lock.release()
        with generation_jobs_lock:
            generation_jobs.pop(job_id, None)
        app.logger.exception("Could not start generation worker")
        return jsonify({"error": "Could not start the generation task."}), 500

    return jsonify({"ok": True, "job_id": job_id}), 202


if __name__ == "__main__":
    print("Tjim1 instrumental engine: http://127.0.0.1:8765/")
    print(f"Compute device: {DEVICE_NAME}")
    if torch.cuda.is_available():
        print(f"GPU VRAM: {torch.cuda.get_device_properties(0).total_memory / 1024**3:.2f} GiB")
    print("Account login is enabled. Passwords are hashed locally; sessions expire after 24 hours.")
    app.logger.setLevel("INFO")
    load_model()
    app.run(host="127.0.0.1", port=8765, threaded=True)
