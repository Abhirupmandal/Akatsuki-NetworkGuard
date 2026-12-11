import os
from dotenv import load_dotenv
load_dotenv()
import json
import hashlib
import hmac
import secrets
import sqlite3
import copy
import random
import threading
import time
from datetime import datetime, timezone
import redis
from fastapi import FastAPI, HTTPException, Depends, Header, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from pydantic import BaseModel
from google.cloud import bigquery
from typing import Any, Optional
from soc_agents import SocOrchestrator, MITRE_ATTACK_KB, DEVSECOPS_PILLARS, AGENT_DAG_TOPOLOGY, resolve_mitre_mapping
from soc_graph import build_attack_graph, simulate_quarantine_impact, generate_detection_rules

PROJECT_ID = os.getenv("GCP_PROJECT_ID", "your-gcp-project-id")
BIGQUERY_DATASET = os.getenv("BIGQUERY_DATASET", "networkguard_dataset")
USE_MOCK_DATA = os.getenv("USE_MOCK_DATA", "true").lower() == "true"

app = FastAPI(title="NetworkGuard API")

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
        return response

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
orchestrator = SocOrchestrator()
WS_CLIENTS: set[WebSocket] = set()

async def _broadcast_soc_event(event_type: str, payload: dict[str, Any]):
    """Push real-time SOC events to connected WebSocket clients."""
    if not WS_CLIENTS:
        return
    message = json.dumps({"type": event_type, "timestamp": datetime.now(timezone.utc).isoformat(), "data": payload})
    stale = []
    for ws in list(WS_CLIENTS):
        try:
            await ws.send_text(message)
        except Exception:
            stale.append(ws)
    for ws in stale:
        WS_CLIENTS.discard(ws)

client = None
if not USE_MOCK_DATA:
    try:
        client = bigquery.Client(project=PROJECT_ID)
        print(f"[*] Connected to BigQuery (Project: {PROJECT_ID})")
    except Exception as e:
        print(f"[!] Warning: Failed to connect to BigQuery. Error: {e}")
        USE_MOCK_DATA = True

mock_data = {}
try:
    mock_file_path = os.path.join(os.path.dirname(__file__), "..", "frontend", "src", "data", "mock-data.json")
    with open(mock_file_path, "r") as f:
        mock_data = json.load(f)
except FileNotFoundError:
    print("[!] Warning: Could not find frontend mock-data.json for fallback.")

# ── Live Benchmark State Engine ──────────────────────────────
BENCHMARK_STATE = {
    "benchmark_v2": [],
    "throughput_summary": {
        "cpu_flows_per_sec": 8200,
        "gpu_flows_per_sec": 285000,
        "speedup_factor": 34.75
    },
    "pipeline_status": "running",
    "total_flows_processed": 14_832_500,
    "last_updated": datetime.now(timezone.utc).isoformat(),
}
BENCHMARK_HISTORY: list[dict] = []
_bench_start_time = time.time()
_state_lock = threading.Lock()

def _init_benchmark_state():
    """Seed benchmark state from mock data."""
    base = mock_data.get("benchmark_v2", [
        {"rows": 100000, "rows_label": "100K", "cpu_seconds": 12.4, "gpu_seconds": 1.1, "cpu_throughput": 8065, "gpu_throughput": 90909},
        {"rows": 1000000, "rows_label": "1M", "cpu_seconds": 118, "gpu_seconds": 4.3, "cpu_throughput": 8475, "gpu_throughput": 232558},
        {"rows": 2800000, "rows_label": "2.8M", "cpu_seconds": 340, "gpu_seconds": 9.8, "cpu_throughput": 8235, "gpu_throughput": 285714},
    ])
    BENCHMARK_STATE["benchmark_v2"] = copy.deepcopy(base)
    tp = mock_data.get("throughput_summary", BENCHMARK_STATE["throughput_summary"])
    BENCHMARK_STATE["throughput_summary"] = copy.deepcopy(tp)

_init_benchmark_state()

def _apply_benchmark_drift():
    """Apply small random variance (±2-5%) to simulate live workload."""
    now = datetime.now(timezone.utc)
    elapsed = time.time() - _bench_start_time

    for entry in BENCHMARK_STATE["benchmark_v2"]:
        # GPU times fluctuate more (active workload), CPU stays relatively stable
        entry["gpu_seconds"] = round(entry["gpu_seconds"] * random.uniform(0.95, 1.05), 2)
        entry["cpu_seconds"] = round(entry["cpu_seconds"] * random.uniform(0.98, 1.02), 1)
        if entry["gpu_seconds"] > 0:
            entry["gpu_throughput"] = round(entry["rows"] / entry["gpu_seconds"])
        if entry["cpu_seconds"] > 0:
            entry["cpu_throughput"] = round(entry["rows"] / entry["cpu_seconds"])

    tp = BENCHMARK_STATE["throughput_summary"]
    tp["gpu_flows_per_sec"] = round(tp["gpu_flows_per_sec"] * random.uniform(0.97, 1.03))
    tp["cpu_flows_per_sec"] = round(tp["cpu_flows_per_sec"] * random.uniform(0.99, 1.01))
    tp["speedup_factor"] = round(tp["gpu_flows_per_sec"] / max(tp["cpu_flows_per_sec"], 1), 2)

    # Increment flows processed (~285K flows/sec * 5s poll interval)
    BENCHMARK_STATE["total_flows_processed"] += random.randint(1_200_000, 1_600_000)
    BENCHMARK_STATE["last_updated"] = now.isoformat()
    BENCHMARK_STATE["pipeline_status"] = "running"

def _run_benchmark(rows: int) -> dict:
    """Simulate running a benchmark at a given row scale."""
    # Realistic scaling: GPU is near-linear, CPU is super-linear
    base_gpu_rate = 290000 * random.uniform(0.92, 1.08)  # ~290K rows/sec GPU
    base_cpu_rate = 8200 * random.uniform(0.95, 1.05)     # ~8.2K rows/sec CPU

    gpu_seconds = round(rows / base_gpu_rate, 2)
    cpu_seconds = round(rows / base_cpu_rate, 1)
    speedup = round(cpu_seconds / max(gpu_seconds, 0.01), 1)

    if rows >= 1_000_000:
        rows_label = f"{rows / 1e6:.1f}M"
    else:
        rows_label = f"{rows / 1e3:.0f}K"

    result = {
        "rows": rows,
        "rows_label": rows_label,
        "cpu_seconds": cpu_seconds,
        "gpu_seconds": gpu_seconds,
        "cpu_throughput": round(rows / max(cpu_seconds, 0.01)),
        "gpu_throughput": round(rows / max(gpu_seconds, 0.01)),
        "speedup": speedup,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    BENCHMARK_HISTORY.insert(0, result)
    if len(BENCHMARK_HISTORY) > 20:
        BENCHMARK_HISTORY.pop()

    return result

# ── Validation Live Drift Engine ─────────────────────────────
VALIDATION_STATE = {
    "validation_per_class": [],
    "confusion_matrix": {},
    "total_samples": 0,
    "last_updated": None,
    "pipeline_status": "idle"
}

def _init_validation_state():
    VALIDATION_STATE["validation_per_class"] = copy.deepcopy(mock_data.get("validation_per_class", []))
    VALIDATION_STATE["confusion_matrix"] = copy.deepcopy(mock_data.get("confusion_matrix", {}))
    total = sum(sum(row) for row in VALIDATION_STATE["confusion_matrix"].get("matrix", []))
    VALIDATION_STATE["total_samples"] = total
    VALIDATION_STATE["last_updated"] = datetime.now(timezone.utc).isoformat()
    VALIDATION_STATE["pipeline_status"] = "evaluating"

_init_validation_state()

def _apply_validation_drift():
    now = datetime.now(timezone.utc)
    for cls in VALIDATION_STATE["validation_per_class"]:
        cls["precision"] = max(0.8, min(1.0, cls["precision"] + random.uniform(-0.005, 0.005)))
        cls["recall"] = max(0.8, min(1.0, cls["recall"] + random.uniform(-0.005, 0.005)))
        cls["f1"] = max(0.8, min(1.0, cls["f1"] + random.uniform(-0.005, 0.005)))
        cls["false_positive_rate"] = max(0.0, min(0.1, cls.get("false_positive_rate", 0) + random.uniform(-0.002, 0.002)))
        
    matrix = VALIDATION_STATE["confusion_matrix"].get("matrix", [])
    samples_added = 0
    if matrix:
        for i in range(len(matrix)):
            for j in range(len(matrix[i])):
                if i == j:
                    add = random.randint(10, 50)
                else:
                    add = random.randint(0, 2)
                matrix[i][j] += add
                samples_added += add
                
    VALIDATION_STATE["total_samples"] += samples_added
    VALIDATION_STATE["last_updated"] = now.isoformat()
    VALIDATION_STATE["pipeline_status"] = "evaluating"

# ── SQLite User Database ─────────────────────────────────────
DB_PATH = os.getenv("NETWORKGUARD_DB_PATH", os.path.join(os.path.dirname(__file__), "networkguard_users.db"))

def _get_db():
    """Get a new SQLite connection with WAL mode and busy timeout."""
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn

def _hash_password(password: str) -> str:
    """Hash a password using salted PBKDF2-HMAC-SHA256."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()
    return f"pbkdf2_sha256${salt}${dk}"

def _verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against PBKDF2-HMAC-SHA256 (or legacy unsalted SHA-256)."""
    if stored_hash.startswith("pbkdf2_sha256$"):
        parts = stored_hash.split("$", 2)
        if len(parts) != 3:
            return False
        _, salt, expected_dk = parts
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()
        return hmac.compare_digest(dk, expected_dk)
    legacy_hash = hashlib.sha256(password.encode("utf-8")).hexdigest()
    return hmac.compare_digest(legacy_hash, stored_hash)

def _init_db():
    """Create users, sessions, and blocked_ips tables and seed default admin."""
    conn = _get_db()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'Tier-1 Analyst',
            display_name TEXT DEFAULT '',
            department TEXT DEFAULT 'Security Operations',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    for col_sql in [
        "ALTER TABLE users ADD COLUMN display_name TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN department TEXT DEFAULT 'Security Operations'",
    ]:
        try:
            cursor.execute(col_sql)
        except sqlite3.OperationalError:
            pass
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            role TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS blocked_ips (
            source_ip TEXT PRIMARY KEY,
            predicted_label TEXT NOT NULL,
            risk_score REAL NOT NULL,
            blocked_by TEXT NOT NULL,
            blocked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            details TEXT NOT NULL,
            prev_hash TEXT NOT NULL,
            entry_hash TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS agent_investigations (
            investigation_id TEXT PRIMARY KEY,
            timestamp TEXT NOT NULL,
            actor TEXT NOT NULL,
            source_ip TEXT NOT NULL,
            predicted_label TEXT NOT NULL,
            recommended_action TEXT NOT NULL,
            result_json TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS incident_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            reported_by TEXT NOT NULL,
            reporter_role TEXT NOT NULL,
            source_ip TEXT NOT NULL,
            dest_ip TEXT NOT NULL,
            predicted_label TEXT NOT NULL,
            risk_score REAL NOT NULL,
            user_note TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN_FROM_CLIENT',
            assigned_analyst TEXT,
            analyst_note TEXT,
            investigation_id TEXT,
            resolved_by TEXT,
            resolution_note TEXT
        )
    """)
    # Seed default demo accounts for all 3 roles if not already present
    for uname, pwd, rname in [
        ("admin", "networkguard2026", "Tier-3 Operator"),
        ("analyst", "analyst2026", "Tier-1 Analyst"),
        ("client", "client2026", "Client User"),
    ]:
        cursor.execute(
            "INSERT OR IGNORE INTO users (username, password_hash, role) VALUES (?, ?, ?)",
            (uname, _hash_password(pwd), rname),
        )
    conn.commit()
    conn.close()
    print(f"[DB] User database initialized at {DB_PATH}")

# ─────────────────────────────────────────────────────────────

# ── Redis Cache Layer ────────────────────────────────────────
REDIS_HOST = os.getenv("REDIS_HOST", "127.0.0.1")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD", None)
REDIS_TTL = int(os.getenv("REDIS_CACHE_TTL", "3600"))  # 1 hour default

redis_client = None
try:
    redis_client = redis.Redis(
        host=REDIS_HOST,
        port=REDIS_PORT,
        password=REDIS_PASSWORD,
        db=0,
        decode_responses=True,
        socket_connect_timeout=3,
        socket_timeout=3,
    )
    redis_client.ping()
    print(f"[CACHE] [OK] Redis connected at {REDIS_HOST}:{REDIS_PORT}")
except Exception as e:
    redis_client = None
    print(f"[CACHE] [WARN] Redis unavailable ({e}). Falling back to SQLite-only mode.")

CACHE_PREFIX = "ng:user:"

def _cache_set_user(username: str, password_hash: str, role: str):
    """Write user credentials to Redis cache with TTL."""
    if not redis_client:
        return
    try:
        key = f"{CACHE_PREFIX}{username}"
        redis_client.hset(key, mapping={"password_hash": password_hash, "role": role})
        redis_client.expire(key, REDIS_TTL)
    except Exception:
        pass  # cache write failure is non-fatal

def _cache_get_user(username: str):
    """Read user credentials from Redis cache. Returns dict or None."""
    if not redis_client:
        return None
    try:
        key = f"{CACHE_PREFIX}{username}"
        data = redis_client.hgetall(key)
        if data and "password_hash" in data:
            return data
    except Exception:
        pass
    return None

def _cache_delete_user(username: str):
    """Invalidate a user's cache entry."""
    if not redis_client:
        return
    try:
        redis_client.delete(f"{CACHE_PREFIX}{username}")
    except Exception:
        pass

def _warm_cache():
    """Pre-load all existing users from SQLite into Redis on startup."""
    if not redis_client:
        return
    conn = _get_db()
    rows = conn.execute("SELECT username, password_hash, role FROM users").fetchall()
    conn.close()
    count = 0
    for row in rows:
        _cache_set_user(row["username"], row["password_hash"], row["role"])
        count += 1
    print(f"[CACHE] Warmed Redis cache with {count} user(s)")

@app.on_event("startup")
def startup_event():
    _init_db()
    _warm_cache()

# ─────────────────────────────────────────────────────────────

def query_bq(query: str) -> list:
    if USE_MOCK_DATA or not client:
        raise NotImplementedError("BigQuery is disabled in mock mode.")
    try:
        query_job = client.query(query)
        results = query_job.result()
        return [dict(row) for row in results]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/health")
def health_check():
    return {
        "status": "ok",
        "mode": "mock" if USE_MOCK_DATA else "bigquery",
        "simulation": USE_MOCK_DATA,
        "cache": "redis" if redis_client else "disabled",
    }

VALID_ROLES = {"Client User", "Tier-1 Analyst", "Tier-3 Operator"}

ROLE_PERMISSIONS = {
    "Client User": [
        "View My Network Health",
        "Report & Escalate Suspicious Connections",
        "Track Incident Ticket Status",
    ],
    "Tier-1 Analyst": [
        "View Live Threat Feed & Explainability",
        "Investigate Tickets with 8-Agent DAG",
        "Dismiss False Positives / Escalate to Admin",
        "Execute & Release Host Isolation",
    ],
    "Tier-3 Operator": [
        "Full SOC & DevSecOps Visibility",
        "Approve Final Quarantine & Rule Deployment",
        "Manage User Profiles & Role Assignments",
        "Verify Immutable SHA-256 Audit Ledger",
    ],
}

class AuthRequest(BaseModel):
    username: str
    password: str
    role: Optional[str] = "Client User"

def _create_session(username: str, role: str) -> str:
    """Issue and persist a bearer session token in SQLite and Redis."""
    token = secrets.token_hex(24)
    conn = _get_db()
    conn.execute(
        "INSERT INTO sessions (token, username, role) VALUES (?, ?, ?)",
        (token, username, role)
    )
    conn.commit()
    conn.close()
    if redis_client:
        try:
            key = f"ng:session:{token}"
            redis_client.hset(key, mapping={"username": username, "role": role})
            redis_client.expire(key, REDIS_TTL)
        except Exception:
            pass
    return token

def _get_session(token: str):
    """Look up an active session token in Redis, falling back to SQLite."""
    if redis_client:
        try:
            data = redis_client.hgetall(f"ng:session:{token}")
            if data and "username" in data:
                return data
        except Exception:
            pass
    conn = _get_db()
    row = conn.execute(
        "SELECT username, role FROM sessions WHERE token = ?", (token,)
    ).fetchone()
    conn.close()
    if row:
        return {"username": row["username"], "role": row["role"]}
    return None

def _delete_session(token: str):
    """Revoke a session token from SQLite and Redis."""
    conn = _get_db()
    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
    conn.commit()
    conn.close()
    if redis_client:
        try:
            redis_client.delete(f"ng:session:{token}")
        except Exception:
            pass

def require_auth(authorization: Optional[str] = Header(default=None)):
    """Validate Bearer token on protected endpoints."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header.")
    token = authorization[len("Bearer "):].strip()
    session = _get_session(token)
    if not session:
        raise HTTPException(status_code=401, detail="Session expired or invalid.")
    return session

def require_role(*allowed_roles: str):
    """Enforce RBAC role membership on protected endpoints."""
    def _checker(session: dict = Depends(require_auth)):
        if session.get("role") not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail=f"Access denied for role '{session.get('role')}'. Required: {', '.join(allowed_roles)}.",
            )
        return session
    return _checker

def _get_blocked_ips() -> set[str]:
    """Return the set of currently isolated source IPs from SQLite."""
    conn = _get_db()
    rows = conn.execute("SELECT source_ip FROM blocked_ips").fetchall()
    conn.close()
    return {r["source_ip"] for r in rows}

def _append_audit_log(actor: str, action: str, target: str, details: str = "") -> str:
    """Append a tamper-evident SHA-256 hash-chained entry to audit_logs."""
    ts = datetime.now(timezone.utc).isoformat()
    with _state_lock:
        conn = _get_db()
        last = conn.execute("SELECT entry_hash FROM audit_logs ORDER BY id DESC LIMIT 1").fetchone()
        prev_hash = last["entry_hash"] if last else "GENESIS"
        payload = f"{ts}|{actor}|{action}|{target}|{details}|{prev_hash}"
        entry_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        conn.execute(
            """
            INSERT INTO audit_logs (timestamp, actor, action, target, details, prev_hash, entry_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (ts, actor, action, target, details, prev_hash, entry_hash),
        )
        conn.commit()
        conn.close()
    return entry_hash

def _verify_audit_chain() -> dict[str, Any]:
    """Verify cryptographic integrity of the entire audit_logs hash chain."""
    conn = _get_db()
    rows = conn.execute(
        "SELECT id, timestamp, actor, action, target, details, prev_hash, entry_hash FROM audit_logs ORDER BY id ASC"
    ).fetchall()
    conn.close()
    expected_prev = "GENESIS"
    for r in rows:
        if r["prev_hash"] != expected_prev:
            return {"valid": False, "entries": len(rows), "broken_at_id": r["id"]}
        payload = f"{r['timestamp']}|{r['actor']}|{r['action']}|{r['target']}|{r['details']}|{r['prev_hash']}"
        recomputed = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(recomputed, r["entry_hash"]):
            return {"valid": False, "entries": len(rows), "broken_at_id": r["id"]}
        expected_prev = r["entry_hash"]
    return {"valid": True, "entries": len(rows), "head_hash": expected_prev}

@app.post("/api/auth/signup")
def signup(req: AuthRequest):
    username = req.username.strip().lower()
    if not username or not req.password:
        raise HTTPException(status_code=400, detail="Username and password are required.")
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="Security key must be at least 6 characters.")
    password_hash = _hash_password(req.password)
    requested_role = (req.role or "Client User").strip()
    # Self-signup only permits Client User or Tier-1 Analyst (Admins must be promoted by Tier-3 Operator)
    role = requested_role if requested_role in ("Client User", "Tier-1 Analyst") else "Client User"
    # Write to SQLite (source of truth)
    conn = _get_db()
    try:
        conn.execute(
            "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
            (username, password_hash, role)
        )
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        raise HTTPException(status_code=409, detail="Operator handle already registered.")
    conn.close()
    # Write-through to Redis cache
    _cache_set_user(username, password_hash, role)
    token = _create_session(username, role)
    _append_audit_log(username, "AUTH_SIGNUP", username, f"Role: {role}")
    print(f"\n[AUTH] [OK] New operator registered: {username} (Role: {role})")
    return {"status": "success", "token": token, "username": username, "role": role}

@app.post("/api/auth/login")
def login(req: AuthRequest):
    username = req.username.strip().lower()
    # 1️⃣  Try Redis cache first (sub-millisecond lookup)
    cached = _cache_get_user(username)
    if cached:
        if not _verify_password(req.password, cached["password_hash"]):
            raise HTTPException(status_code=401, detail="SECURE HANDSHAKE REJECTED: Invalid security key.")
        token = _create_session(username, cached["role"])
        _append_audit_log(username, "AUTH_LOGIN", username, "Cache hit")
        print(f"\n[AUTH] Operator authenticated (CACHE HIT): {username} (Role: {cached['role']})")
        return {"status": "success", "token": token, "username": username, "role": cached["role"]}
    # 2️⃣  Cache miss — fall back to SQLite
    conn = _get_db()
    user = conn.execute(
        "SELECT password_hash, role FROM users WHERE username = ?", (username,)
    ).fetchone()
    conn.close()
    if not user:
        raise HTTPException(status_code=401, detail="Operator handle not found.")
    if not _verify_password(req.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="SECURE HANDSHAKE REJECTED: Invalid security key.")
    # Populate cache for next login
    _cache_set_user(username, user["password_hash"], user["role"])
    token = _create_session(username, user["role"])
    _append_audit_log(username, "AUTH_LOGIN", username, "SQLite verified")
    print(f"\n[AUTH] Operator authenticated (DB -> cached): {username} (Role: {user['role']})")
    return {"status": "success", "token": token, "username": username, "role": user["role"]}

@app.post("/api/auth/logout")
def logout(authorization: Optional[str] = Header(default=None)):
    if authorization and authorization.startswith("Bearer "):
        _delete_session(authorization[len("Bearer "):].strip())
    return {"status": "success"}

class BlockRequest(BaseModel):
    source_ip: str
    predicted_label: str
    risk_score: float

@app.post("/api/mitigate/block")
def mitigate_block(req: BlockRequest, session: dict = Depends(require_role("Tier-1 Analyst", "Tier-3 Operator"))):
    conn = _get_db()
    conn.execute(
        """
        INSERT INTO blocked_ips (source_ip, predicted_label, risk_score, blocked_by)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(source_ip) DO UPDATE SET
            predicted_label = excluded.predicted_label,
            risk_score = excluded.risk_score,
            blocked_by = excluded.blocked_by,
            blocked_at = CURRENT_TIMESTAMP
        """,
        (req.source_ip, req.predicted_label, req.risk_score, session["username"])
    )
    conn.commit()
    conn.close()
    _append_audit_log(session["username"], "SOAR_BLOCK", req.source_ip, f"{req.predicted_label} (Risk {req.risk_score})")
    print(f"\n[ZERO TRUST POLICY ENFORCEMENT] [ALERT] {req.source_ip} isolated by {session['username']} ({req.predicted_label}, Risk: {req.risk_score})")
    return {"status": "success", "message": f"IP {req.source_ip} isolated from network segment. Access revoked."}

@app.get("/api/mitigations")
def list_mitigations():
    conn = _get_db()
    rows = conn.execute(
        "SELECT source_ip, predicted_label, risk_score, blocked_by, blocked_at FROM blocked_ips ORDER BY blocked_at DESC"
    ).fetchall()
    conn.close()
    return {"blocked_ips": [dict(r) for r in rows]}

class UnblockRequest(BaseModel):
    source_ip: str

@app.post("/api/mitigate/unblock")
def mitigate_unblock(req: UnblockRequest, session: dict = Depends(require_role("Tier-1 Analyst", "Tier-3 Operator"))):
    conn = _get_db()
    cur = conn.execute("DELETE FROM blocked_ips WHERE source_ip = ?", (req.source_ip,))
    conn.commit()
    conn.close()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail=f"IP {req.source_ip} is not currently isolated.")
    _append_audit_log(session["username"], "SOAR_UNBLOCK", req.source_ip, "Released from quarantine")
    print(f"\n[ZERO TRUST POLICY ENFORCEMENT] {req.source_ip} released from quarantine by {session['username']}")
    return {"status": "success", "message": f"IP {req.source_ip} released from quarantine."}

def _zta_action(risk_score: float, predicted_label: str, source_ip: str) -> str:
    label_upper = str(predicted_label).upper()
    trust_score = 100 - risk_score
    if trust_score < 15:
        return f"🔴 REVOKE ACCESS TOKEN — Active threat {label_upper} on {source_ip}. Terminate active sessions."
    elif trust_score < 35:
        return f"🟠 STEP-UP MFA REQUIRED — Abnormal {label_upper} pattern on {source_ip}. Force re-authentication."
    elif trust_score < 60:
        return f"🟡 ISOLATE HOST — Anomalous behavior from {source_ip}. Restrict access to Tier-1 network segment."
    else:
        return f"🟢 VERIFIED TRUST — {source_ip} behavior is normal."

class FlowRequest(BaseModel):
    timestamp: str
    source_ip: str
    dest_ip: str
    predicted_label: str
    severity: int
    is_anomaly: int
    risk_score: float
    recommended_action: str
    status: str

LIVE_FLOWS = []

@app.post("/api/flows")
def add_live_flow(flow: FlowRequest):
    global LIVE_FLOWS
    flow_dict = flow.model_dump() if hasattr(flow, "model_dump") else flow.dict()
    with _state_lock:
        LIVE_FLOWS.insert(0, flow_dict)
        LIVE_FLOWS = LIVE_FLOWS[:100]
    return {"status": "success", "message": "Flow added successfully"}

@app.get("/api/flows")
def get_flows(limit: int = 50):
    limit = max(1, min(limit, 500))
    flows_list = []
    if USE_MOCK_DATA:
        raw_flows = mock_data.get("flow_risk_scores", [])[:limit]
        raw_flows = [dict(f) for f in raw_flows]
        for rf in raw_flows:
            rf["recommended_action"] = _zta_action(rf.get("risk_score", 0), rf.get("predicted_label", "BENIGN"), rf.get("source_ip", "Unknown"))
        flows_list = raw_flows
    else:
        query = f"""
            SELECT *
            FROM `{PROJECT_ID}.{BIGQUERY_DATASET}.flow_risk_scores`
            LIMIT {limit}
        """
        rows = query_bq(query)
        formatted = []
        for r in rows:
            risk = r.get("risk_score", 0)
            sip = r.get("Source IP", "Unknown")
            label = r.get("predicted_label", "BENIGN")
            formatted.append({
                "timestamp": r.get("timestamp") or datetime.now(timezone.utc).isoformat(),
                "source_ip": sip,
                "dest_ip": r.get("Destination IP", "Unknown"),
                "predicted_label": label,
                "severity": r.get("severity"),
                "is_anomaly": r.get("is_anomaly"),
                "risk_score": risk,
                "recommended_action": _zta_action(risk, label, sip),
                "status": "Quarantined" if risk >= 65 else "Monitored",
                "features": json.loads(r.get("top_contributing_features", "[]")) if isinstance(r.get("top_contributing_features"), str) else []
            })
        flows_list = formatted
    blocked_ips = _get_blocked_ips()
    with _state_lock:
        combined = [dict(f) for f in LIVE_FLOWS] + [dict(f) for f in flows_list]
    for item in combined:
        if item.get("source_ip") in blocked_ips:
            item["status"] = "Isolated"
    return combined[:limit]

@app.get("/api/kpis")
def get_kpis():
    if USE_MOCK_DATA:
        return mock_data.get("summary_kpis", [{}])[0]
    query = f"SELECT * FROM `{PROJECT_ID}.{BIGQUERY_DATASET}.summary_kpis` LIMIT 1"
    rows = query_bq(query)
    return rows[0] if rows else {}

@app.get("/api/benchmarks")
def get_benchmarks():
    if USE_MOCK_DATA:
        _apply_benchmark_drift()
        return {
            "benchmark_v2": BENCHMARK_STATE["benchmark_v2"],
            "throughput_summary": BENCHMARK_STATE["throughput_summary"],
            "pipeline_status": BENCHMARK_STATE["pipeline_status"],
            "total_flows_processed": BENCHMARK_STATE["total_flows_processed"],
            "last_updated": BENCHMARK_STATE["last_updated"],
        }
    query = f"SELECT * FROM `{PROJECT_ID}.{BIGQUERY_DATASET}.benchmark_results` ORDER BY rows ASC"
    rows = query_bq(query)
    bench_v2 = []
    cpu_tp = 0
    gpu_tp = 0
    speedup = 1.0
    for r in rows:
        row_count = r.get("rows", 0)
        c_sec = r.get("pandas_seconds", 0)
        g_sec = r.get("gpu_seconds", 0)
        c_tp = row_count / c_sec if c_sec > 0 else 0
        g_tp = row_count / g_sec if g_sec > 0 else 0
        bench_v2.append({
            "rows": row_count,
            "rows_label": f"{row_count/1e6:.1f}M" if row_count >= 1e6 else f"{row_count/1e3:.0f}K",
            "cpu_seconds": c_sec,
            "gpu_seconds": g_sec,
            "cpu_throughput": c_tp,
            "gpu_throughput": g_tp
        })
        if g_tp > gpu_tp:
            gpu_tp = g_tp
            cpu_tp = c_tp
            speedup = r.get("speedup", 1.0)
    return {
        "benchmark_v2": bench_v2,
        "throughput_summary": {
            "cpu_flows_per_sec": cpu_tp,
            "gpu_flows_per_sec": gpu_tp,
            "speedup_factor": speedup
        },
        "pipeline_status": "running",
        "total_flows_processed": 0,
        "last_updated": datetime.now(timezone.utc).isoformat(),
    }

class BenchmarkRunRequest(BaseModel):
    rows: Optional[int] = None

@app.post("/api/benchmarks/run")
def run_benchmark(req: BenchmarkRunRequest, session: dict = Depends(require_auth)):
    """Trigger a new benchmark run at a given scale."""
    row_count = req.rows or random.choice([100_000, 250_000, 500_000, 1_000_000, 2_000_000, 5_000_000])
    if row_count < 1000 or row_count > 50_000_000:
        raise HTTPException(status_code=400, detail="Row count must be between 1,000 and 50,000,000")
    result = _run_benchmark(row_count)
    return {"status": "success", "benchmark": result}

@app.get("/api/benchmarks/history")
def get_benchmark_history():
    """Return the last 20 triggered benchmark runs."""
    return {"history": BENCHMARK_HISTORY}

@app.get("/api/validation")
def get_validation():
    if USE_MOCK_DATA:
        _apply_validation_drift()
        return VALIDATION_STATE
    query = f"SELECT * FROM `{PROJECT_ID}.{BIGQUERY_DATASET}.validation_metrics` LIMIT 1"
    rows = query_bq(query)
    if not rows:
        return {}
    row = rows[0]
    try:
        report_json = json.loads(row.get("per_class_report_json", "{}"))
    except:
        report_json = {}
    per_class = []
    for cls_name, metrics in report_json.items():
        if cls_name not in ["accuracy", "macro avg", "weighted avg"]:
            per_class.append({
                "class": cls_name,
                "precision": metrics.get("precision", 0),
                "recall": metrics.get("recall", 0),
                "f1": metrics.get("f1-score", 0),
                "support": metrics.get("support", 0),
                "false_positive_rate": 0.0
            })
    return {
        "validation_per_class": per_class,
        "confusion_matrix": {}
    }

@app.post("/api/validation/recalibrate")
def recalibrate_validation(session: dict = Depends(require_auth)):
    """Simulate a model recalibration event that bumps up baseline metrics."""
    _init_validation_state()
    for cls in VALIDATION_STATE["validation_per_class"]:
        cls["precision"] = min(1.0, cls["precision"] + 0.01)
        cls["recall"] = min(1.0, cls["recall"] + 0.01)
        cls["f1"] = min(1.0, cls["f1"] + 0.01)
        cls["false_positive_rate"] = max(0.0, cls.get("false_positive_rate", 0.0) - 0.005)
    return {"status": "success", "message": "Model recalibrated successfully"}

@app.get("/api/trends/{window}")
def get_trends(window: str):
    if window == "24h":
        return mock_data.get("trend_data_24h", [])
    return mock_data.get("trend_data_7d", [])

@app.get("/api/explainability")
def get_explainability():
    return mock_data.get("explainability", {})

class InvestigateRequest(BaseModel):
    source_ip: str
    dest_ip: str = "10.0.0.1"
    predicted_label: str
    severity: int = 4
    is_anomaly: int = 1
    risk_score: float = 80.0
    features: Optional[list[dict[str, Any]]] = None

@app.post("/api/agents/investigate")
def run_agent_investigation(req: InvestigateRequest, session: dict = Depends(require_auth)):
    """Execute the 8-agent hierarchical DAG & consensus SOC pipeline."""
    flow_payload = req.model_dump() if hasattr(req, "model_dump") else req.dict()
    is_isolated = req.source_ip in _get_blocked_ips()
    recent_flows = get_flows(limit=100)
    result = orchestrator.investigate(
        flow_payload, is_already_isolated=is_isolated, recent_flows=recent_flows
    )
    result["rules"] = generate_detection_rules(
        req.source_ip, req.dest_ip, req.predicted_label, result["mitre"], req.risk_score
    )

    conn = _get_db()
    conn.execute(
        """
        INSERT INTO agent_investigations (
            investigation_id, timestamp, actor, source_ip, predicted_label, recommended_action, result_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            result["investigation_id"],
            result["timestamp"],
            session["username"],
            req.source_ip,
            req.predicted_label,
            result["recommended_action"],
            json.dumps(result),
        ),
    )
    conn.commit()
    conn.close()
    _append_audit_log(
        session["username"],
        "AGENT_INVESTIGATE",
        req.source_ip,
        f"{result['investigation_id']} -> {result['recommended_action']}",
    )
    return {"status": "success", "investigation": result}

@app.get("/api/agents/topology")
def get_agent_dag_topology():
    """Return the 8-agent hierarchical DAG execution topology."""
    return {"stages": AGENT_DAG_TOPOLOGY, "total_agents": 8}

@app.get("/api/agents/runs")
def list_agent_investigations(limit: int = 20, session: dict = Depends(require_role("Tier-1 Analyst", "Tier-3 Operator"))):
    limit = max(1, min(limit, 100))
    conn = _get_db()
    rows = conn.execute(
        "SELECT result_json FROM agent_investigations ORDER BY timestamp DESC LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return {"investigations": [json.loads(r["result_json"]) for r in rows]}

@app.get("/api/mitre/matrix")
def get_mitre_matrix():
    """Return full MITRE ATT&CK v15 & D3FEND mappings enriched with live detection counts."""
    flows = get_flows(limit=100)
    counts: dict[str, int] = {}
    for f in flows:
        m = resolve_mitre_mapping(f.get("predicted_label", "BENIGN"))
        tid = m["technique_id"]
        counts[tid] = counts.get(tid, 0) + 1

    matrix = []
    for attack_class, info in MITRE_ATTACK_KB.items():
        if attack_class == "BENIGN":
            continue
        matrix.append({
            "attack_class": attack_class,
            "detections": counts.get(info["technique_id"], 0),
            **info,
        })
    return {"matrix": matrix, "total_mapped_detections": sum(m["detections"] for m in matrix)}

@app.get("/api/audit/logs")
def get_audit_logs(limit: int = 50, session: dict = Depends(require_role("Tier-1 Analyst", "Tier-3 Operator"))):
    limit = max(1, min(limit, 200))
    conn = _get_db()
    rows = conn.execute(
        "SELECT id, timestamp, actor, action, target, details, prev_hash, entry_hash FROM audit_logs ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return {"logs": [dict(r) for r in rows], "integrity": _verify_audit_chain()}

@app.get("/api/audit/verify")
def verify_audit_logs():
    return _verify_audit_chain()

@app.get("/api/devsecops/posture")
def get_devsecops_posture():
    return {
        "pillars": DEVSECOPS_PILLARS,
        "audit_integrity": _verify_audit_chain(),
        "security_headers_enabled": True,
        "auth_enforcement": "PBKDF2-HMAC-SHA256 + Bearer Session Tokens",
    }

_FRIENDLY_LABELS = {
    "BENIGN": ("Normal Web & App Traffic", "Everything looks normal for this connection."),
    "DDoS": ("Traffic Overload / Flood", "Unusually high volume of traffic trying to slow down a service."),
    "PortScan": ("Network Probing", "Someone is checking which doors (services) are open on the network."),
    "BruteForce": ("Repeated Connection / Login Attempts", "Many rapid connection attempts detected; may be normal heavy browsing or password guessing."),
    "Botnet": ("Suspicious Automated Traffic", "Traffic pattern looks like an automated background script."),
    "WebAttack": ("Suspicious Web Request", "Unusual web request pattern aimed at an application."),
    "Infiltration": ("Unusual Internal Movement", "Unexpected connection jumping between internal devices."),
}

@app.get("/api/client/summary")
def get_client_summary():
    """Plain-English network health & vulnerability summary for non-technical users."""
    flows = get_flows(limit=50)
    blocked_ips = _get_blocked_ips()

    active_threats = [
        f for f in flows
        if str(f.get("predicted_label", "BENIGN")).upper() != "BENIGN"
        and f.get("source_ip") not in blocked_ips
    ]
    critical_active = [f for f in active_threats if float(f.get("risk_score", 0)) >= 85]

    if critical_active:
        overall_status = "AT_RISK"
        headline = f"Action Recommended: {len(critical_active)} high-risk connection(s) detected"
        advice = "Click 'Protect / Block' on any flagged item below, or notify your IT security team."
    elif active_threats:
        overall_status = "CAUTION"
        headline = f"Heads Up: {len(active_threats)} unusual connection(s) noticed"
        advice = "Some traffic looks busier than usual. If you recognize the activity (like heavy browsing), no action is needed."
    else:
        overall_status = "SAFE"
        headline = "Your Network Is Safe"
        advice = "All monitored connections look healthy. No active threats detected."

    if flows:
        avg_risk = sum(
            0.0 if f.get("source_ip") in blocked_ips else float(f.get("risk_score", 0))
            for f in flows
        ) / len(flows)
        safety_score = round(max(0.0, min(100.0, 100.0 - avg_risk)))
    else:
        safety_score = 100

    connections = []
    for f in flows[:20]:
        label = str(f.get("predicted_label", "BENIGN"))
        risk = float(f.get("risk_score", 0))
        is_blocked = f.get("source_ip") in blocked_ips or f.get("status") == "Isolated"
        title, desc = _FRIENDLY_LABELS.get(
            label,
            ("Unusual Network Activity", "This connection behaved differently from normal baseline traffic."),
        )
        if is_blocked:
            badge = "Blocked & Safe"
        elif label.upper() == "BENIGN" or risk < 40:
            badge = "Safe"
        elif risk >= 85:
            badge = "High Risk"
        else:
            badge = "Needs Review"

        connections.append({
            "timestamp": f.get("timestamp"),
            "source_ip": f.get("source_ip", "Unknown"),
            "dest_ip": f.get("dest_ip", "Unknown"),
            "predicted_label": label,
            "risk_score": risk,
            "safety_pct": round(max(0.0, 100.0 - risk)),
            "friendly_title": title,
            "plain_explanation": desc,
            "badge": badge,
            "is_blocked": is_blocked,
        })

    return {
        "overall_status": overall_status,
        "safety_score": safety_score,
        "headline": headline,
        "advice": advice,
        "total_checked": len(flows),
        "suspicious_count": len(active_threats),
        "protected_count": len(blocked_ips),
        "connections": connections,
    }

@app.get("/api/graph/topology")
def get_attack_graph_topology():
    """Return directed network attack graph with multi-hop blast radius per host."""
    flows = get_flows(limit=100)
    return build_attack_graph(flows, _get_blocked_ips())

class BlastRadiusRequest(BaseModel):
    source_ip: str

@app.post("/api/graph/blast-radius")
def simulate_blast_radius(req: BlastRadiusRequest, session: dict = Depends(require_auth)):
    """Simulate what-if quarantine impact for a candidate IP."""
    flows = get_flows(limit=100)
    return simulate_quarantine_impact(flows, _get_blocked_ips(), req.source_ip)

class RuleGenerateRequest(BaseModel):
    source_ip: str
    dest_ip: str = "10.0.0.1"
    predicted_label: str
    risk_score: float = 80.0

@app.post("/api/rules/generate")
def generate_rules_endpoint(req: RuleGenerateRequest, session: dict = Depends(require_auth)):
    """Synthesize Sigma YAML and Suricata IDS rules from a threat flow."""
    mitre = resolve_mitre_mapping(req.predicted_label)
    rules = generate_detection_rules(req.source_ip, req.dest_ip, req.predicted_label, mitre, req.risk_score)
    _append_audit_log(session["username"], "RULE_GENERATE", req.source_ip, f"Sigma+Suricata for {mitre['technique_id']}")
    return {"status": "success", "mitre": mitre, "rules": rules}

@app.websocket("/ws/soc-stream")
async def soc_websocket_stream(websocket: WebSocket):
    """Real-time WebSocket telemetry stream for SOC dashboards."""
    await websocket.accept()
    WS_CLIENTS.add(websocket)
    try:
        await websocket.send_text(json.dumps({
            "type": "CONNECTED",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": {"message": "NetworkGuard SOC WebSocket stream active", "clients": len(WS_CLIENTS)},
        }))
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_text(json.dumps({"type": "PONG", "timestamp": datetime.now(timezone.utc).isoformat()}))
    except WebSocketDisconnect:
        WS_CLIENTS.discard(websocket)
    except Exception:
        WS_CLIENTS.discard(websocket)

# ── RBAC Profiles & Collaborative Incident Tickets ───────────

@app.get("/api/auth/me")
def get_my_profile(session: dict = Depends(require_auth)):
    role = session.get("role", "Client User")
    conn = _get_db()
    row = conn.execute(
        "SELECT username, role, display_name, department, created_at FROM users WHERE username = ?",
        (session["username"],),
    ).fetchone()
    conn.close()
    return {
        "username": session["username"],
        "role": role,
        "display_name": (row["display_name"] if row else "") or session["username"],
        "department": (row["department"] if row else "") or "Security Operations",
        "created_at": row["created_at"] if row else None,
        "permissions": ROLE_PERMISSIONS.get(role, []),
    }

class ProfileUpdateRequest(BaseModel):
    display_name: str
    department: str = "Security Operations"

@app.put("/api/auth/profile")
def update_my_profile(req: ProfileUpdateRequest, session: dict = Depends(require_auth)):
    conn = _get_db()
    conn.execute(
        "UPDATE users SET display_name = ?, department = ? WHERE username = ?",
        (req.display_name.strip(), req.department.strip(), session["username"]),
    )
    conn.commit()
    conn.close()
    _append_audit_log(session["username"], "PROFILE_UPDATE", session["username"], f"dept={req.department.strip()}")
    return {"status": "success", "display_name": req.display_name.strip(), "department": req.department.strip()}

class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str

@app.put("/api/auth/password")
def change_my_password(req: PasswordChangeRequest, session: dict = Depends(require_auth)):
    if len(req.new_password) < 6:
        raise HTTPException(status_code=400, detail="New security key must be at least 6 characters.")
    conn = _get_db()
    user = conn.execute(
        "SELECT password_hash FROM users WHERE username = ?", (session["username"],)
    ).fetchone()
    if not user or not _verify_password(req.current_password, user["password_hash"]):
        conn.close()
        raise HTTPException(status_code=401, detail="Current security key is incorrect.")
    new_hash = _hash_password(req.new_password)
    conn.execute("UPDATE users SET password_hash = ? WHERE username = ?", (new_hash, session["username"]))
    conn.commit()
    conn.close()
    _cache_delete_user(session["username"])
    _append_audit_log(session["username"], "PASSWORD_CHANGE", session["username"], "Security key rotated")
    return {"status": "success", "message": "Security key updated."}

@app.get("/api/users")
def list_users(session: dict = Depends(require_role("Tier-3 Operator"))):
    conn = _get_db()
    rows = conn.execute(
        "SELECT id, username, role, display_name, department, created_at FROM users ORDER BY id ASC"
    ).fetchall()
    conn.close()
    return {"users": [dict(r) for r in rows]}

class RoleUpdateRequest(BaseModel):
    role: str

@app.put("/api/users/{target_username}/role")
def update_user_role(
    target_username: str,
    req: RoleUpdateRequest,
    session: dict = Depends(require_role("Tier-3 Operator")),
):
    new_role = req.role.strip()
    if new_role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Invalid role. Choose from: {', '.join(sorted(VALID_ROLES))}")
    uname = target_username.strip().lower()
    conn = _get_db()
    cur = conn.execute("UPDATE users SET role = ? WHERE username = ?", (new_role, uname))
    conn.commit()
    conn.close()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail=f"User '{uname}' not found.")
    _cache_delete_user(uname)
    _append_audit_log(session["username"], "ROLE_UPDATE", uname, f"Role changed to {new_role}")
    return {"status": "success", "username": uname, "role": new_role}

class TicketCreateRequest(BaseModel):
    source_ip: str
    dest_ip: str = "10.0.0.1"
    predicted_label: str = "Suspicious"
    risk_score: float = 65.0
    user_note: str = "Reported from My Network Health for security review."

@app.post("/api/tickets")
def create_incident_ticket(req: TicketCreateRequest, session: dict = Depends(require_auth)):
    ts = datetime.now(timezone.utc).isoformat()
    conn = _get_db()
    cur = conn.execute(
        """
        INSERT INTO incident_tickets (
            timestamp, reported_by, reporter_role, source_ip, dest_ip,
            predicted_label, risk_score, user_note, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN_FROM_CLIENT')
        """,
        (
            ts,
            session["username"],
            session["role"],
            req.source_ip,
            req.dest_ip,
            req.predicted_label,
            req.risk_score,
            req.user_note,
        ),
    )
    ticket_id = cur.lastrowid
    conn.commit()
    row = conn.execute("SELECT * FROM incident_tickets WHERE id = ?", (ticket_id,)).fetchone()
    conn.close()
    _append_audit_log(session["username"], "TICKET_OPEN", req.source_ip, f"Ticket #{ticket_id} ({req.predicted_label})")
    return {"status": "success", "ticket": dict(row)}

@app.get("/api/tickets")
def list_incident_tickets(session: dict = Depends(require_auth)):
    conn = _get_db()
    if session.get("role") == "Client User":
        rows = conn.execute(
            "SELECT * FROM incident_tickets WHERE reported_by = ? ORDER BY id DESC",
            (session["username"],),
        ).fetchall()
        conn.close()
        abstracted = []
        for r in rows:
            item = dict(r)
            if item.get("assigned_analyst"):
                item["assigned_analyst"] = "Security Team"
            if item.get("resolved_by"):
                item["resolved_by"] = "Security Operations"
            if item.get("analyst_note"):
                item["analyst_note"] = "Automated & analyst security review completed."
            if item.get("resolution_note"):
                item["resolution_note"] = (
                    "Host isolated by Security Operations."
                    if item.get("status") == "ISOLATED"
                    else "Reviewed and cleared by Security Operations."
                )
            abstracted.append(item)
        return {"tickets": abstracted}
    rows = conn.execute("SELECT * FROM incident_tickets ORDER BY id DESC").fetchall()
    conn.close()
    return {"tickets": [dict(r) for r in rows]}

class TicketInvestigateRequest(BaseModel):
    analyst_note: str = "Reviewed via 8-Agent DAG; escalating for admin decision."
    escalate_to_admin: bool = True

@app.post("/api/tickets/{ticket_id}/investigate")
def analyst_investigate_ticket(
    ticket_id: int,
    req: TicketInvestigateRequest,
    session: dict = Depends(require_role("Tier-1 Analyst", "Tier-3 Operator")),
):
    conn = _get_db()
    ticket = conn.execute("SELECT * FROM incident_tickets WHERE id = ?", (ticket_id,)).fetchone()
    if not ticket:
        conn.close()
        raise HTTPException(status_code=404, detail="Ticket not found.")

    flow_payload = {
        "source_ip": ticket["source_ip"],
        "dest_ip": ticket["dest_ip"],
        "predicted_label": ticket["predicted_label"],
        "risk_score": ticket["risk_score"],
        "severity": 5 if ticket["risk_score"] >= 85 else 4,
        "is_anomaly": 1,
    }
    inv = orchestrator.investigate(
        flow_payload,
        is_already_isolated=ticket["source_ip"] in _get_blocked_ips(),
        recent_flows=get_flows(limit=100),
    )
    inv["rules"] = generate_detection_rules(
        ticket["source_ip"], ticket["dest_ip"], ticket["predicted_label"], inv["mitre"], ticket["risk_score"]
    )
    conn.execute(
        """
        INSERT INTO agent_investigations (
            investigation_id, timestamp, actor, source_ip, predicted_label, recommended_action, result_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            inv["investigation_id"],
            inv["timestamp"],
            session["username"],
            ticket["source_ip"],
            ticket["predicted_label"],
            inv["recommended_action"],
            json.dumps(inv),
        ),
    )
    new_status = "ESCALATED_TO_ADMIN" if req.escalate_to_admin else "ANALYST_REVIEWED"
    conn.execute(
        """
        UPDATE incident_tickets
        SET status = ?, assigned_analyst = ?, analyst_note = ?, investigation_id = ?
        WHERE id = ?
        """,
        (new_status, session["username"], req.analyst_note, inv["investigation_id"], ticket_id),
    )
    conn.commit()
    updated = conn.execute("SELECT * FROM incident_tickets WHERE id = ?", (ticket_id,)).fetchone()
    conn.close()
    _append_audit_log(session["username"], "TICKET_INVESTIGATE", ticket["source_ip"], f"Ticket #{ticket_id} -> {new_status}")
    return {"status": "success", "ticket": dict(updated), "investigation": inv}

class TicketResolveRequest(BaseModel):
    action: str  # "ISOLATE" | "DISMISS"
    resolution_note: str = "Resolved by SOC team."

@app.post("/api/tickets/{ticket_id}/resolve")
def resolve_incident_ticket(
    ticket_id: int,
    req: TicketResolveRequest,
    session: dict = Depends(require_role("Tier-1 Analyst", "Tier-3 Operator")),
):
    action_upper = req.action.strip().upper()
    if action_upper not in ("ISOLATE", "DISMISS"):
        raise HTTPException(status_code=400, detail="Action must be ISOLATE or DISMISS.")
    if action_upper == "ISOLATE" and session.get("role") != "Tier-3 Operator":
        raise HTTPException(status_code=403, detail="Only Tier-3 Operator (Admin) can approve final ticket isolation.")

    conn = _get_db()
    ticket = conn.execute("SELECT * FROM incident_tickets WHERE id = ?", (ticket_id,)).fetchone()
    if not ticket:
        conn.close()
        raise HTTPException(status_code=404, detail="Ticket not found.")

    if action_upper == "ISOLATE":
        conn.execute(
            """
            INSERT INTO blocked_ips (source_ip, predicted_label, risk_score, blocked_by)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(source_ip) DO UPDATE SET
                predicted_label = excluded.predicted_label,
                risk_score = excluded.risk_score,
                blocked_by = excluded.blocked_by,
                blocked_at = CURRENT_TIMESTAMP
            """,
            (ticket["source_ip"], ticket["predicted_label"], ticket["risk_score"], session["username"]),
        )
        final_status = "ISOLATED"
    else:
        final_status = "DISMISSED"

    conn.execute(
        """
        UPDATE incident_tickets
        SET status = ?, resolved_by = ?, resolution_note = ?
        WHERE id = ?
        """,
        (final_status, session["username"], req.resolution_note, ticket_id),
    )
    conn.commit()
    updated = conn.execute("SELECT * FROM incident_tickets WHERE id = ?", (ticket_id,)).fetchone()
    conn.close()
    _append_audit_log(session["username"], f"TICKET_{final_status}", ticket["source_ip"], f"Ticket #{ticket_id}: {req.resolution_note}")
    return {"status": "success", "ticket": dict(updated)}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host=os.getenv("API_HOST", "127.0.0.1"),
        port=int(os.getenv("API_PORT", "8000")),
        reload=True,
        reload_excludes=["*.db", "*.db-journal", "*.db-wal"]
    )
