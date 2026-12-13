import asyncio
import os
import secrets
import signal
import subprocess
import time
import hmac
import logging
from datetime import datetime, timedelta
from collections import deque, defaultdict
import psutil
import re

logger = logging.getLogger("panel-lab")
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request, Depends, File, Form, UploadFile
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from typing import List, Optional, Dict, Any

from app.telemetry import (
    get_snapshot, TRAINING_UIDS, PROTECTED_PROCESS_NAMES,
    get_user_disk_metrics, update_all_user_disk_usage
)
from app.simtik_auth import verify_simtik_credentials, is_ti_nim
import app.db as db
from app.db import (
    init_db, get_or_create_user, list_users,
    set_user_priority, unset_user_priority,
    toggle_user_admin, toggle_user_active, set_user_role,
    is_user_priority, auto_expire_priorities, get_connection,
    perform_database_backup, perform_database_restore, list_database_backups, checkpoint_wal_database,
    get_user, nim_to_username,
    verify_master_pin, get_master_pin_hash, set_master_pin,
    set_user_gpu_boost, unset_user_gpu_boost,
    list_active_gpu_boosts, auto_expire_gpu_boosts,
    get_gpu_boost_enabled, set_gpu_boost_enabled,
    GPU_BOOST_MAX_SLOTS, GPU_BOOST_VRAM_MB,
    get_lab_mode, set_lab_profile, normalize_lab_mode,
    LAB_MODE_BOOST30, LAB_MODE_CPU60,
)

# Load .env file automatically jika tersedia di root direktori atau backend
_CURR_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJ_ROOT = os.path.dirname(os.path.dirname(_CURR_DIR))
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_PROJ_ROOT, ".env"))
    load_dotenv(os.path.join(os.path.dirname(_CURR_DIR), ".env"))
    load_dotenv()
except Exception:
    pass

_ENV_CANDIDATES = [
    os.path.join(_PROJ_ROOT, ".env"),
    os.path.join(os.path.dirname(_CURR_DIR), ".env"),
    os.path.join(_CURR_DIR, ".env"),
    "/home/public/web/panel-lab/.env",
    "/home/public/web/.env",
]


def _read_env_value(key: str) -> str:
    """Ambil nilai dari environment atau file .env tanpa menimpa env systemd."""
    value = os.getenv(key, "")
    if value:
        return value
    for path in _ENV_CANDIDATES:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r") as fh:
                for line in fh:
                    line = line.strip()
                    if line.startswith(key + "="):
                        return line.split("=", 1)[1].strip().strip('"').strip("'")
        except Exception:
            continue
    return ""


app = FastAPI(title="AI Lab Compute Dashboard", version="2.1.0")

security = HTTPBearer(auto_error=False)
ADMIN_PIN = _read_env_value("ADMIN_PIN")
if not ADMIN_PIN:
    logger.warning("PENTING: ADMIN_PIN belum dikonfigurasi di .env. Menggunakan kunci acak sementara.")
    ADMIN_PIN = secrets.token_hex(16)

# Username wajib untuk login PIN Master (mode ketat). Nilai bersifat publik;
# rahasia tetap pada PIN. Dapat diubah lewat environment.
ADMIN_LOGIN_USERNAME = (_read_env_value("ADMIN_LOGIN_USERNAME") or "Admin").strip() or "Admin"

LAB_INTERNAL_TOKEN = _read_env_value("LAB_INTERNAL_TOKEN")
if LAB_INTERNAL_TOKEN and len(LAB_INTERNAL_TOKEN) < 32:
    logger.warning("LAB_INTERNAL_TOKEN kurang dari 32 karakter; telemetri internal dinonaktifkan.")
    LAB_INTERNAL_TOKEN = ""
elif not LAB_INTERNAL_TOKEN:
    logger.warning("LAB_INTERNAL_TOKEN belum diset; telemetri internal JupyterLab akan ditolak.")

ACTIVE_SESSIONS: Dict[str, Dict[str, Any]] = {}
FAILED_LOGIN_ATTEMPTS: Dict[str, List[float]] = defaultdict(list)
FAILED_LOGIN_BY_ACCOUNT: Dict[str, List[float]] = defaultdict(list)
SESSION_MAX_AGE_SECONDS = 12 * 3600  # Maksimal 12 jam
LOGIN_WINDOW_SECONDS = 300
LOGIN_MAX_FAILURES_PER_IP = 5
LOGIN_ACCOUNT_WINDOW_SECONDS = 900
LOGIN_MAX_FAILURES_PER_ACCOUNT = 10
WS_TICKETS: Dict[str, Dict[str, Any]] = {}
WS_TICKET_TTL_SECONDS = 30
WS_MAX_CONNECTIONS_PER_SESSION = 3

def get_current_session(credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)) -> Dict[str, Any]:
    if not credentials or not credentials.credentials:
        raise HTTPException(status_code=401, detail="Autentikasi diperlukan. Silakan login terlebih dahulu.")
    token = credentials.credentials
    session = ACTIVE_SESSIONS.get(token)
    if not session:
        raise HTTPException(status_code=401, detail="Sesi login kedaluwarsa atau tidak valid. Silakan login kembali.")
    if session.get("expires_at") and time.time() > session["expires_at"]:
        ACTIVE_SESSIONS.pop(token, None)
        raise HTTPException(status_code=401, detail="Sesi login telah kedaluwarsa (maksimal 12 jam). Silakan login kembali.")
    return session

def verify_operator_or_admin(session: Dict[str, Any] = Depends(get_current_session)) -> Dict[str, Any]:
    """Mengizinkan Asisten Lab (Operator) dan Super Admin"""
    role = session.get("role")
    if role not in ["aslab", "admin"]:
        raise HTTPException(status_code=403, detail="Akses ditolak: Memerlukan hak akses Operator (Aslab) atau Admin.")
    return session

def verify_super_admin(session: Dict[str, Any] = Depends(get_current_session)) -> Dict[str, Any]:
    """Hanya mengizinkan Super Admin"""
    role = session.get("role")
    if role != "admin":
        raise HTTPException(status_code=403, detail="Akses ditolak: Aksi ini memerlukan hak akses Super Admin.")
    return session

# Kompatibilitas untuk handler umum
verify_admin = verify_operator_or_admin

class LoginRequest(BaseModel):
    username: Optional[str] = None
    pin: Optional[str] = None
    nim: Optional[str] = None
    password: Optional[str] = None

class SetRoleRequest(BaseModel):
    nim: str
    role: str

class SetLabProfileRequest(BaseModel):
    mode: str  # "boost30" (Mode 30) | "cpu60" (Mode 60); alias ai/basic didukung

class ChangeMasterPinRequest(BaseModel):
    current_pin: str
    new_pin: str
    confirm_pin: str

class RestoreDatabaseRequest(BaseModel):
    filename: str
    pin: str

_TRUSTED_PROXIES = {
    ip.strip()
    for ip in (_read_env_value("TRUSTED_PROXIES") or "127.0.0.1,::1").split(",")
    if ip.strip()
}


def get_client_ip(request: Request) -> str:
    """IP klien nyata.

    Header forwarding hanya dipercaya bila koneksi berasal dari reverse proxy
    yang terdaftar. Dashboard saat ini diekspos langsung tanpa proxy, sehingga
    klien biasa tidak boleh bisa memalsukan X-Forwarded-For demi melewati
    pembatasan percobaan login.
    """
    peer_ip = request.client.host if request.client else "unknown"
    if peer_ip not in _TRUSTED_PROXIES:
        return peer_ip

    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first_ip = forwarded.split(",")[0].strip()
        if first_ip:
            return first_ip
    cf_ip = request.headers.get("cf-connecting-ip")
    if cf_ip:
        return cf_ip.strip()
    return peer_ip

@app.post("/api/admin/login")
def admin_login(req: LoginRequest, request: Request):
    client_ip = get_client_ip(request)
    now_ts = time.time()
    account_key = (req.nim or "").strip() or ("master-pin" if req.pin else "unknown")

    # Rate limiting per IP: maksimal 5 kegagalan per 5 menit.
    recent_fails = [
        t for t in FAILED_LOGIN_ATTEMPTS[client_ip]
        if now_ts - t < LOGIN_WINDOW_SECONDS
    ]
    FAILED_LOGIN_ATTEMPTS[client_ip] = recent_fails
    if len(recent_fails) >= LOGIN_MAX_FAILURES_PER_IP:
        raise HTTPException(
            status_code=429,
            detail="Terlalu banyak percobaan login yang gagal. Akses dibatasi sementara selama 5 menit demi keamanan.",
            headers={"Retry-After": str(LOGIN_WINDOW_SECONDS)},
        )

    # Rate limiting per akun: mencegah brute force terdistribusi dari banyak IP.
    recent_account_fails = [
        t for t in FAILED_LOGIN_BY_ACCOUNT[account_key]
        if now_ts - t < LOGIN_ACCOUNT_WINDOW_SECONDS
    ]
    FAILED_LOGIN_BY_ACCOUNT[account_key] = recent_account_fails
    if len(recent_account_fails) >= LOGIN_MAX_FAILURES_PER_ACCOUNT:
        raise HTTPException(
            status_code=429,
            detail="Terlalu banyak percobaan untuk akun ini. Coba lagi dalam 15 menit.",
            headers={"Retry-After": str(LOGIN_ACCOUNT_WINDOW_SECONDS)},
        )

    def _fail(reason: str):
        FAILED_LOGIN_ATTEMPTS[client_ip].append(now_ts)
        FAILED_LOGIN_BY_ACCOUNT[account_key].append(now_ts)
        try:
            record_audit(
                target=f"NIM {req.nim}" if req.nim else "MASTER_PIN",
                action="LOGIN_FAILED",
                detail=f"Percobaan login gagal dari {client_ip}: {reason}",
                log_type="warning",
            )
        except Exception:
            pass

    # 1. Login via Master PIN (Super Admin) + username wajib.
    if req.pin:
        supplied_username = (req.username or "").strip()
        if supplied_username.lower() != ADMIN_LOGIN_USERNAME.lower():
            _fail(
                "Username master kosong"
                if not supplied_username
                else "Username master tidak cocok"
            )
            raise HTTPException(status_code=401, detail="Username atau PIN Master salah")

        db_pin_hash = get_master_pin_hash()
        target_pin_ref = db_pin_hash if db_pin_hash else ADMIN_PIN
        if verify_master_pin(req.pin, target_pin_ref):
            FAILED_LOGIN_ATTEMPTS.pop(client_ip, None)
            FAILED_LOGIN_BY_ACCOUNT.pop(account_key, None)
            token = secrets.token_hex(32)
            ACTIVE_SESSIONS[token] = {
                "role": "admin",
                "nim": None,
                "nama": "Super Admin",
                "expires_at": now_ts + SESSION_MAX_AGE_SECONDS
            }
            return {
                "success": True,
                "token": token,
                "role": "admin",
                "user": {"nim": None, "nama": "Super Admin", "role": "admin"}
            }
        _fail("PIN Master Admin salah")
        raise HTTPException(status_code=401, detail="Username atau PIN Master salah")

    # 2. Login via Akun SIMTIK (Aslab / Admin)
    if req.nim and req.password:
        is_valid, msg, user_data = verify_simtik_credentials(req.nim, req.password)
        if not is_valid:
            if isinstance(user_data, dict) and user_data.get("transient_error"):
                status_code = 429 if user_data.get("rate_limited") else 503
                raise HTTPException(
                    status_code=status_code,
                    detail=msg or "Layanan autentikasi SIMAK UMPO sedang mengalami gangguan sementara. Silakan coba lagi.",
                )
            _fail(msg or "Kredensial SIMAK salah.")
            raise HTTPException(status_code=401, detail=msg or "Kredensial SIMAK salah.")

        if not is_ti_nim(req.nim):
            _fail("NIM bukan prodi Teknik Informatika")
            raise HTTPException(
                status_code=403,
                detail="Akses ditolak: hanya mahasiswa Teknik Informatika (S1) yang diizinkan masuk."
            )

        user = get_or_create_user(req.nim, user_data.get("nama"))
        if not user.get("is_active", True):
            _fail("Akun dinonaktifkan admin")
            raise HTTPException(status_code=403, detail="Akses ditolak: Akun Anda dinonaktifkan oleh Admin Lab.")

        user_role = user.get("role") or ("admin" if user.get("is_admin") else "mahasiswa")
        if user_role not in ["aslab", "admin"]:
            _fail(f"Akun role {user_role} tidak punya akses administratif")
            raise HTTPException(
                status_code=403,
                detail=f"Akses Ditolak: Akun NIM {req.nim} terdaftar sebagai Mahasiswa dan tidak memiliki izin akses administratif lab."
            )

        FAILED_LOGIN_ATTEMPTS.pop(client_ip, None)
        FAILED_LOGIN_BY_ACCOUNT.pop(account_key, None)
        token = secrets.token_hex(32)
        nama_user = user.get("nama") or f"Mahasiswa {req.nim}"
        ACTIVE_SESSIONS[token] = {
            "role": user_role,
            "nim": req.nim,
            "nama": nama_user,
            "expires_at": now_ts + SESSION_MAX_AGE_SECONDS
        }
        record_audit(
            target=f"NIM {req.nim}",
            action="LOGIN_DASHBOARD",
            detail=f"{nama_user} login ke dashboard sebagai {user_role.upper()}.",
            log_type="info"
        )
        return {
            "success": True,
            "token": token,
            "role": user_role,
            "user": {"nim": req.nim, "nama": nama_user, "role": user_role}
        }

    raise HTTPException(status_code=400, detail="Harap masukkan PIN Master atau NIM & Password SIMTIK.")

# Kompatibilitas endpoint login lama (dipakai cache frontend versi sebelumnya).
@app.post("/api/admin/verify-pin")
def admin_verify_pin(req: LoginRequest, request: Request):
    if not req.pin:
        raise HTTPException(status_code=400, detail="PIN Operator wajib diisi.")
    return admin_login(req, request)

@app.post("/api/admin/login-simtik")
def admin_login_simtik(req: LoginRequest, request: Request):
    if not req.nim or not req.password:
        raise HTTPException(status_code=400, detail="NIM dan Password wajib diisi.")
    return admin_login(req, request)

@app.post("/api/admin/logout")
def admin_logout(credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)):
    if credentials and credentials.credentials:
        ACTIVE_SESSIONS.pop(credentials.credentials, None)
    return {"success": True}

@app.get("/api/admin/session")
def check_admin_session(session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Verifikasi apakah token sesi admin/aslab masih aktif dan valid."""
    return {
        "authenticated": True,
        "role": session.get("role"),
        "user": {
            "nim": session.get("nim"),
            "nama": session.get("nama"),
            "role": session.get("role"),
        }
    }

@app.post("/api/admin/change-pin")
def change_admin_pin(
    req: ChangeMasterPinRequest,
    request: Request,
    session: Dict[str, Any] = Depends(verify_super_admin)
):
    """Mengubah PIN Master Super Admin (khusus Super Admin yang terotentikasi)."""
    current_pin = req.current_pin.strip()
    new_pin = req.new_pin.strip()
    confirm_pin = req.confirm_pin.strip()

    # 1. Validasi PIN Master saat ini
    db_pin_hash = get_master_pin_hash()
    target_pin_ref = db_pin_hash if db_pin_hash else ADMIN_PIN
    if not verify_master_pin(current_pin, target_pin_ref):
        raise HTTPException(status_code=400, detail="PIN Master saat ini tidak sesuai.")

    # 2. Validasi format & kekuatan PIN baru
    if len(new_pin) < 10:
        raise HTTPException(status_code=400, detail="PIN Master baru minimal 10 karakter demi keamanan.")
    if new_pin != confirm_pin:
        raise HTTPException(status_code=400, detail="Konfirmasi PIN Master baru tidak cocok.")
    if new_pin == current_pin:
        raise HTTPException(status_code=400, detail="PIN Master baru tidak boleh sama dengan PIN saat ini.")

    # 3. Simpan hash PIN baru ke system_settings
    set_master_pin(new_pin)

    # 4. Sinkronisasi aman ke file .env jika file ada dan dapat ditulis (abaikan saat testing)
    if not os.environ.get("TESTING") and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            import re
            for env_path in _ENV_CANDIDATES:
                if os.path.isfile(env_path) and os.access(env_path, os.W_OK):
                    txt = open(env_path, "r", encoding="utf-8").read()
                    if re.search(r"^ADMIN_PIN=", txt, re.M):
                        txt = re.sub(r"^ADMIN_PIN=.*$", f"ADMIN_PIN={new_pin}", txt, count=1, flags=re.M)
                    else:
                        txt += f"\nADMIN_PIN={new_pin}\n"
                    open(env_path, "w", encoding="utf-8").write(txt)
                    break
        except Exception as exc:
            logger.warning(f"Gagal memperbarui file .env (hash di database tetap aktif): {exc}")

    # 5. Cabut semua sesi lain demi keamanan
    auth_header = request.headers.get("authorization", "")
    current_token = auth_header.replace("Bearer ", "").strip() if auth_header else ""
    for tok in list(ACTIVE_SESSIONS.keys()):
        if tok != current_token:
            ACTIVE_SESSIONS.pop(tok, None)

    # 6. Catat log audit sistem
    actor = session.get("nama") or "Super Admin"
    record_audit(
        target="MASTER_PIN",
        action="CHANGE_MASTER_PIN",
        detail=f"PIN Master Super Admin berhasil diubah oleh {actor}. Seluruh sesi lain telah dicabut.",
        log_type="warning"
    )

    return {
        "success": True,
        "message": "PIN Master berhasil diperbarui dan disimpan sebagai hash aman di database."
    }

@app.post("/api/users/set-role")
def set_role_api(req: SetRoleRequest, session: Dict[str, Any] = Depends(verify_super_admin)):
    """Mengubah role pengguna: 'mahasiswa', 'aslab', atau 'admin' (Hanya Super Admin)"""
    success = set_user_role(req.nim, req.role)
    if success:
        admin_nama = session.get("nama") or "Super Admin"
        record_audit(
            target=f"NIM {req.nim}",
            action="SET_ROLE",
            detail=f"Role NIM {req.nim} diubah menjadi {req.role.upper()} oleh {admin_nama}.",
            log_type="info"
        )
        return {"success": True, "message": f"Role NIM {req.nim} berhasil diubah menjadi {req.role.upper()}."}
    raise HTTPException(status_code=400, detail="Gagal mengubah role atau role tidak valid.")

@app.get("/api/stats/capacity")
def get_capacity():
    users = list_users()
    active_boosts = 0
    now = datetime.now()
    for u in users:
        if u.get("is_priority") and u.get("priority_expires_at"):
            exp_str = u.get("priority_expires_at")
            try:
                if isinstance(exp_str, str):
                    exp_dt = datetime.strptime(exp_str, "%Y-%m-%d %H:%M:%S")
                else:
                    exp_dt = exp_str
                if exp_dt > now:
                    active_boosts += 1
            except Exception:
                pass

    # GPU Boost Level 2: agregat saja (tanpa identitas) karena endpoint ini
    # dapat diakses tanpa sesi login.
    try:
        gpu_boosts = list_active_gpu_boosts()
    except Exception as exc:
        logger.warning("Gagal membaca GPU boost: %s", exc)
        gpu_boosts = []

    lab_mode = get_lab_mode()
    gpu_boost_allowed = lab_mode == LAB_MODE_BOOST30
    from app.db import get_lab_profile
    prof = get_lab_profile()
    cpu_limit_cores = float(prof.get("cpu_limit_cores", 2.0 if gpu_boost_allowed else 1.0))
    ram_limit_gb = float(prof.get("ram_limit_gb", 3.0 if gpu_boost_allowed else 1.5))
    ram_limit_mb = float(prof.get("ram_limit_mb", 3072.0 if gpu_boost_allowed else 1536.0))

    return {
        "success": True,
        "total_slots": 1,
        "used_slots": active_boosts,
        "lab_mode": lab_mode,
        "gpu_boost_allowed": gpu_boost_allowed,
        "cpu_limit_cores": cpu_limit_cores,
        "ram_limit_gb": ram_limit_gb,
        "ram_limit_mb": ram_limit_mb,
        "gpu_boost": {
            "enabled": get_gpu_boost_enabled(),
            "allowed": gpu_boost_allowed,
            "total_slots": GPU_BOOST_MAX_SLOTS,
            "used_slots": len(gpu_boosts),
            "vram_mb": GPU_BOOST_VRAM_MB,
            "available_slots": max(0, GPU_BOOST_MAX_SLOTS - len(gpu_boosts)) if gpu_boost_allowed else 0,
        },
    }

@app.get("/api/audit-logs")
def get_audit_logs_api(limit: int = 100, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    from app.db import get_audit_logs
    safe_limit = max(1, min(int(limit), 1000))
    return {"success": True, "logs": get_audit_logs(safe_limit)}


# Default Admin PIN (dapat diubah via Environment Variable LAB_ADMIN_PIN)
LAB_ADMIN_PIN = os.getenv("LAB_ADMIN_PIN", ADMIN_PIN)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(BASE_DIR)

# In-Memory Audit Logs Buffer
audit_logs = deque(maxlen=60)
audit_logs.append({
    "time": time.strftime("%H:%M:%S"),
    "action": "SYSTEM_INIT",
    "target": "Server Node UMPO",
    "detail": "Dashboard Monitoring v2.1 aktif. Sistem kontrol hak akses Admin siap.",
    "type": "info"
})

def record_audit(target: str, action: str, detail: str, log_type: str = "info"):
    now_time = time.strftime("%H:%M:%S")
    audit_logs.appendleft({
        "time": now_time,
        "action": action,
        "target": target,
        "detail": detail,
        "type": log_type
    })
    try:
        conn, engine = get_connection()
        cur = conn.cursor()
        placeholder = "%s" if engine == "postgres" else "?"
        cur.execute(
            f"INSERT INTO audit_logs (nim, action, detail) VALUES ({placeholder}, {placeholder}, {placeholder})",
            (target, action, detail)
        )
        conn.commit()
        cur.close()
        conn.close()
    except Exception as e:
        print("Error writing to audit_logs DB:", e)

# CORS: dashboard disajikan same-origin, jadi cukup daftar origin eksplisit.
# Bisa ditambah lewat CORS_ALLOW_ORIGINS (dipisah koma) bila ada domain lain.
_CORS_DEFAULT = (
    "http://76.76.76.188:8888,http://76.76.76.188:8090,"
    "http://localhost:8888,http://127.0.0.1:8888,"
    "http://localhost:8090,http://127.0.0.1:8090"
)
CORS_ALLOW_ORIGINS = [
    origin.strip()
    for origin in (_read_env_value("CORS_ALLOW_ORIGINS") or _CORS_DEFAULT).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOW_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

class VerifyPinRequest(BaseModel):
    pin: str

class KillProcessRequest(BaseModel):
    pid: int

class KillUserAllRequest(BaseModel):
    username: str

class ResetPasswordRequest(BaseModel):
    username: str
    new_password: str

class SimulationRequest(BaseModel):
    pass

class SimtikLoginRequest(BaseModel):
    nim: str
    password: str

class BoostUserRequest(BaseModel):
    nim: str
    hours: int = 4
    reason: Optional[str] = "Admin Boost"

class GpuBoostRequest(BaseModel):
    nim: str
    hours: int = 4
    reason: Optional[str] = "GPU Boost Level 2"

class GpuBoostToggleRequest(BaseModel):
    enabled: bool

class UserActionRequest(BaseModel):
    nim: str

def get_full_snapshot():
    s = get_snapshot()

    # Aggregate all active processes (GPU & non-GPU user processes) for unified Process Manager
    all_processes = []
    seen_pids = set()

    for gpu in s.get("gpus", []):
        g_idx = gpu.get("index")
        for p in gpu.get("processes", []):
            pid = p.get("pid")
            if pid not in seen_pids:
                seen_pids.add(pid)
                all_processes.append({
                    "gpu_index": g_idx,
                    "gpu_name": f"GPU {g_idx}",
                    "pid": pid,
                    "username": p.get("username"),
                    "name": p.get("name"),
                    "cmdline": p.get("cmdline"),
                    "vram_mb": p.get("vram_mb", 0.0),
                    "ram_mb": p.get("ram_mb", 0.0),
                    "cpu_percent": p.get("cpu_percent", 0.0),
                    "uptime": p.get("uptime", "00:00:00"),
                    "is_system": p.get("is_system", False),
                    "is_killable": p.get("is_killable", True)
                })

    # Include user CPU & session processes
    for u in s.get("users", []):
        uname = u.get("username")
        for p in u.get("processes", []):
            pid = p.get("pid")
            if pid and pid not in seen_pids:
                seen_pids.add(pid)
                all_processes.append({
                    "gpu_index": p.get("gpu_index"),
                    "gpu_name": p.get("gpu_name", "CPU / Sesi"),
                    "pid": pid,
                    "username": uname,
                    "name": p.get("name"),
                    "cmdline": p.get("cmdline"),
                    "vram_mb": p.get("vram_mb", 0.0),
                    "ram_mb": p.get("ram_mb", 0.0),
                    "cpu_percent": p.get("cpu_percent", 0.0),
                    "uptime": p.get("uptime", "00:00:00"),
                    "is_system": p.get("is_system", False),
                    "is_killable": p.get("is_killable", True)
                })

    s["all_processes"] = all_processes

    # Check for over-quota users and log to audit_logs once per minute
    now_m = time.strftime("%H:%M")
    for u in s.get("users", []):
        if u.get("status_color") == "red":
            uname = u.get("username")
            recent_keys = [f"{log.get('target')}_{log.get('time')[:5]}" for log in audit_logs if log.get('action') == "OVER_QUOTA"]
            if f"{uname}_{now_m}" not in recent_keys:
                record_audit(
                    target=uname,
                    action="OVER_QUOTA",
                    detail=f"Penggunaan VRAM ({u.get('vram_used_mb')} MB) melebihi ambang batas praktikum (30%)",
                    log_type="warning"
                )
        if u.get("is_over_quota"):
            uname = u.get("username")
            recent_keys_disk = [f"{log.get('target')}_{log.get('time')[:5]}" for log in audit_logs if log.get('action') == "OVER_QUOTA_STORAGE"]
            if f"{uname}_{now_m}" not in recent_keys_disk:
                used_gb = round(u.get('disk_used_mb', 0) / 1024, 2)
                record_audit(
                    target=uname,
                    action="OVER_QUOTA_STORAGE",
                    detail=f"Penggunaan Storage ({used_gb} GB) melebihi kuota ({u.get('disk_quota_gb', 10)} GB). Peringatan backup segera dikirimkan ke layar mahasiswa.",
                    log_type="danger"
                )
    from app.db import get_audit_logs
    s["audit_logs"] = get_audit_logs(60)
    s["admin_pin_required"] = False

    # ---------------------------------------------------------
    # Hitung slot praktikum Level 2 (profil tetap 60 mahasiswa).
    # Admin, Aslab, dan mahasiswa Level 1 (prioritas riset) di-bypass.
    # ---------------------------------------------------------
    try:
        from app import lab_policy
        from app.db import get_lab_profile

        profile = get_lab_profile()
        session_summary = lab_policy.get_active_session_summary()
        level2_active_count = len(session_summary.get("level2", []))
        level2_bypass_count = len(session_summary.get("bypass", []))
        level2_max_slots = profile.get("max_slots", 30)
        idle_release_minutes = profile.get("idle_release_minutes", 15)
        lab_mode = profile.get("mode", LAB_MODE_BOOST30)
        mode_name = profile.get("name", "Mode 30 - GPU Boost")
        short_name = profile.get("short_name", "Mode 30 (30 Slot)")
        gpu_enabled = profile.get("gpu_enabled", False)
        gpu_name = profile.get("gpu_name", "GPU Boost (3 Slot)")
        ram_limit_gb = float(profile.get("ram_limit_gb", 3.0 if lab_mode == LAB_MODE_BOOST30 else 1.5))
        ram_limit_mb = float(profile.get("ram_limit_mb", 3072.0 if lab_mode == LAB_MODE_BOOST30 else 1536.0))
        cpu_limit_cores = float(profile.get("cpu_limit_cores", 2.0 if lab_mode == LAB_MODE_BOOST30 else 1.0))
        gpu_boost_allowed = bool(profile.get("gpu_boost_allowed", lab_mode == LAB_MODE_BOOST30))
    except Exception as e:
        logger.warning(f"Error calculating level2 slots: {e}")
        level2_active_count = 0
        level2_bypass_count = 0
        level2_max_slots = 30
        idle_release_minutes = 15
        lab_mode = LAB_MODE_BOOST30
        mode_name = "Mode 30 - GPU Boost"
        short_name = "Mode 30 (30 Slot)"
        gpu_enabled = False
        gpu_name = "GPU Boost (3 Slot)"
        ram_limit_gb = 3.0
        ram_limit_mb = 3072.0
        cpu_limit_cores = 2.0
        gpu_boost_allowed = True

    try:
        active_gpu_boosts = list_active_gpu_boosts()
    except Exception as exc:
        logger.warning("Gagal membaca daftar GPU boost: %s", exc)
        active_gpu_boosts = []

    s["level2_slots"] = {
        "max_slots": level2_max_slots,
        "active_count": level2_active_count,
        "active_bypass_count": level2_bypass_count,
        "available_slots": max(0, level2_max_slots - level2_active_count),
        "idle_release_minutes": idle_release_minutes,
        "lab_mode": lab_mode,
        "mode_name": mode_name,
        "short_name": short_name,
        "gpu_enabled": gpu_enabled,
        "gpu_name": gpu_name,
        "ram_limit_gb": ram_limit_gb,
        "ram_limit_mb": ram_limit_mb,
        "cpu_limit_cores": cpu_limit_cores,
        "gpu_boost_enabled": get_gpu_boost_enabled(),
        "gpu_boost_allowed": gpu_boost_allowed,
        "gpu_boost_active": len(active_gpu_boosts),
        "gpu_boost_max": GPU_BOOST_MAX_SLOTS,
        "gpu_boost_vram_mb": GPU_BOOST_VRAM_MB,
    }

    return s

@app.get("/api/status")
def get_status(session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    return get_full_snapshot()

@app.get("/api/lab/profile")
def get_lab_profile_api(session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Profil operasional aktif: Mode 30 (GPU Boost) atau Mode 60 (CPU only)."""
    from app.db import get_lab_profile
    return get_lab_profile()

@app.post("/api/lab/profile")
def set_lab_profile_api(req: SetLabProfileRequest, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Ubah mode operasional lab (Aslab/Admin).

    - Mode 30: maksimal 30 sesi Level 2, GPU Boost diizinkan (3 slot).
    - Mode 60: maksimal 60 sesi Level 2, GPU Boost dikunci OFF.

    Perpindahan mode tidak menghentikan sesi aktif; hanya spawn baru yang dibatasi.
    Boost yang sudah berjalan tetap dihormati sampai kedaluwarsa/dicabut.
    """
    try:
        target = normalize_lab_mode(req.mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    previous = get_lab_mode()
    try:
        profile = set_lab_profile(target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    try:
        from app import lab_policy
        active_count = lab_policy.count_active_level2_students()
    except Exception as exc:
        logger.warning("Gagal menghitung sesi Level 2 saat ganti mode: %s", exc)
        active_count = 0

    try:
        active_boosts = list_active_gpu_boosts()
    except Exception as exc:
        logger.warning("Gagal membaca GPU boost saat ganti mode: %s", exc)
        active_boosts = []

    max_slots = int(profile.get("max_slots", 30 if target == LAB_MODE_BOOST30 else 60))
    warnings: List[str] = []
    if active_count > max_slots:
        warnings.append(
            f"{active_count} sesi Level 2 masih aktif, melebihi batas baru {max_slots}. "
            "Sesi berjalan tidak dihentikan; spawn baru akan ditolak sampai jumlah turun."
        )
    if target == LAB_MODE_CPU60 and active_boosts:
        warnings.append(
            f"{len(active_boosts)} GPU Boost masih berjalan dan tetap dihormati sampai "
            "kedaluwarsa atau dicabut manual. Boost baru diblokir."
        )

    actor = session.get("nama") or session.get("nim") or "Operator"
    record_audit(
        target="LAB_MODE",
        action="SET_LAB_MODE",
        detail=(
            f"Mode lab diubah dari {previous} ke {target} oleh {actor}. "
            f"Batas Level 2: {max_slots} sesi; GPU Boost "
            f"{'diizinkan' if profile.get('gpu_boost_allowed') else 'dikunci OFF'}."
        ),
        log_type="info" if target == LAB_MODE_BOOST30 else "warning",
    )

    return {
        "success": True,
        "message": f"Mode lab diubah ke {profile.get('name', target)}.",
        "previous_mode": previous,
        "mode": target,
        "profile": profile,
        "active_level2": active_count,
        "available_slots": max(0, max_slots - active_count),
        "active_gpu_boosts": len(active_boosts),
        "gpu_boost_enabled": get_gpu_boost_enabled(),
        "gpu_boost_allowed": bool(profile.get("gpu_boost_allowed")),
        "warnings": warnings,
    }

@app.get("/api/user-telemetry/{username}")
def get_user_telemetry(
    username: str,
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
):
    """
    Mengembalikan data performa real-time spesifik untuk satu user (Live Monitoring di JupyterLab)
    Mencakup: CPU, RAM, GPU (Compute % & VRAM), dan Storage Kuota.
    """
    clean_user = username.strip().lower()
    if clean_user.isdigit():
        clean_user = f"m{clean_user}"

    authorized = False
    if credentials and credentials.credentials:
        session = ACTIVE_SESSIONS.get(credentials.credentials)
        if session and session.get("role") in ["admin", "aslab"]:
            authorized = True

    # Jalur internal: dipakai proxy JupyterHub setelah user terautentikasi.
    if not authorized and LAB_INTERNAL_TOKEN:
        internal_token = request.headers.get("x-lab-internal-token", "")
        internal_user = (request.headers.get("x-lab-telemetry-user", "") or "").strip().lower()
        if internal_user.isdigit():
            internal_user = f"m{internal_user}"
        if (
            internal_token
            and internal_user == clean_user
            and hmac.compare_digest(
                internal_token.encode("utf-8"),
                LAB_INTERNAL_TOKEN.encode("utf-8"),
            )
        ):
            authorized = True

    if not authorized:
        raise HTTPException(
            status_code=401,
            detail="Autentikasi diperlukan untuk membaca telemetri pengguna.",
        )

    snapshot = get_full_snapshot()
    gpus = snapshot.get("gpus", [])
    users = snapshot.get("users", [])
    
    target = None
    for u in users:
        if u.get("username") == clean_user:
            target = dict(u)
            break
            
    from app.db import is_user_priority, is_user_gpu_boosted, get_lab_profile
    nim = clean_user[1:] if clean_user.startswith("m") and clean_user[1:].isdigit() else clean_user
    is_priority = (clean_user == "labriset") or is_user_priority(nim)
    # GPU Boost Level 2 hanya berlaku untuk mahasiswa non-prioritas yang sedang di-boost.
    is_gpu_boosted = (not is_priority) and is_user_gpu_boosted(nim)
    profile = get_lab_profile()

    assigned_gpu_idx = 0 if is_priority else (1 if is_gpu_boosted else None)
    gpu_obj = (
        gpus[assigned_gpu_idx]
        if assigned_gpu_idx is not None and len(gpus) > assigned_gpu_idx
        else {}
    )

    from app.telemetry import get_user_disk_metrics
    disk_info = get_user_disk_metrics(clean_user, is_priority)

    if is_priority:
        default_tier = "Level 1 (Priority)"
        default_gpu_assigned = "GPU 0 (Dedicated)"
        default_vram_limit = 16311.0
        default_ram_max = 61440.0
        default_cpu_limit = 20
    elif is_gpu_boosted:
        default_tier = "Level 2 (GPU Boost)"
        default_gpu_assigned = "GPU 1 (Boost)"
        default_vram_limit = float(GPU_BOOST_VRAM_MB)
        default_ram_max = float(profile.get("ram_limit_mb", 3072.0))
        default_cpu_limit = float(profile.get("cpu_limit_cores", 2.0))
    else:
        # Baseline Level 2: CPU-only, tanpa akses GPU sama sekali.
        default_tier = "Level 2 (CPU-only)"
        default_gpu_assigned = "CPU only"
        default_vram_limit = 0.0
        default_ram_max = float(profile.get("ram_limit_mb", 3072.0))
        default_cpu_limit = float(profile.get("cpu_limit_cores", 2.0))

    if not target:
        target = {
            "username": clean_user,
            "tier": default_tier,
            "is_priority": is_priority,
            "gpu_assigned": default_gpu_assigned,
            "gpu_index": assigned_gpu_idx,
            "vram_used_mb": 0.0,
            "vram_limit_mb": default_vram_limit,
            "vram_percent_of_quota": 0.0,
            "cpu_percent": 0.0,
            "cpu_cores_used": 0.0,
            "cpu_cores_limit": default_cpu_limit,
            "cpu_quota_percent": 0.0,
            "ram_used_mb": 0.0,
            "ram_max_mb": default_ram_max,
            "ram_percent": 0.0,
            "disk_used_mb": disk_info["disk_used_mb"],
            "disk_quota_gb": disk_info["disk_quota_gb"],
            "disk_percent": disk_info["disk_percent"],
            "is_over_quota": disk_info["is_over_quota"],
            "status": "Online (Idle)",
            "status_color": "blue"
        }
    else:
        target["disk_used_mb"] = disk_info["disk_used_mb"]
        target["disk_quota_gb"] = disk_info["disk_quota_gb"]
        target["disk_percent"] = disk_info["disk_percent"]
        target["is_over_quota"] = disk_info["is_over_quota"]

    # Selalu sinkronkan klasifikasi akses dengan status boost terkini, agar sesi
    # yang sudah berjalan tidak menampilkan GPU/VRAM yang tidak ia miliki.
    target["tier"] = default_tier
    target["is_priority"] = is_priority
    target["gpu_assigned"] = default_gpu_assigned
    target["gpu_index"] = assigned_gpu_idx
    target["vram_limit_mb"] = default_vram_limit
    target["cpu_cores_limit"] = default_cpu_limit
    target["ram_max_mb"] = default_ram_max

    if assigned_gpu_idx is None:
        target["gpu_name"] = "CPU Only (GPU Blocked)"
        target["gpu_compute_percent"] = 0
        target["gpu_temperature"] = 0
        target["gpu_total_vram_mb"] = 0
        target["vram_used_mb"] = 0.0
        target["vram_percent_of_gpu"] = 0.0
        target["vram_percent_of_quota"] = 0.0
    else:
        target["gpu_name"] = gpu_obj.get("name", default_gpu_assigned)
        target["gpu_compute_percent"] = gpu_obj.get("compute_percent", 0)
        target["gpu_temperature"] = gpu_obj.get("temperature", 0)
        target["gpu_total_vram_mb"] = gpu_obj.get("total_vram_mb", 16384)
        target["vram_percent_of_quota"] = (
            round((target.get("vram_used_mb", 0.0) / default_vram_limit) * 100, 1)
            if default_vram_limit > 0
            else 0.0
        )
    target["server_time"] = time.strftime("%H:%M:%S")

    # Informasi Peringatan Overquota & Instruksi Backup
    used_gb = round(disk_info["disk_used_mb"] / 1024, 2)
    quota_gb = disk_info["disk_quota_gb"]
    if disk_info.get("is_over_quota"):
        target["over_quota_warning"] = {
            "is_over_quota": True,
            "title": "🚨 PERINGATAN KRITIS: PENYIMPANAN MELEBIHI KUOTA",
            "message": f"Kapasitas penyimpanan akun Anda telah mencapai {used_gb} GB dari batas kuota {quota_gb} GB ({disk_info['disk_percent']}%). Segera lakukan BACKUP (Download) berkas penting Anda ke komputer lokal dalam waktu dekat. Berkas besar dan cache yang tidak dibersihkan berisiko DIHAPUS OTOMATIS OLEH ADMIN LAB untuk mencegah gangguan server.",
            "used_gb": used_gb,
            "quota_gb": quota_gb,
            "percent": disk_info["disk_percent"],
            "urgency": "danger"
        }
    elif disk_info.get("disk_percent", 0) >= 85.0:
        target["over_quota_warning"] = {
            "is_over_quota": False,
            "title": "⚠️ PERINGATAN: PENYIMPANAN HAMPIR PENUH",
            "message": f"Kapasitas penyimpanan akun Anda telah terpakai {disk_info['disk_percent']}% ({used_gb} GB / {quota_gb} GB). Segera cadangkan berkas dan bersihkan file yang tidak digunakan.",
            "used_gb": used_gb,
            "quota_gb": quota_gb,
            "percent": disk_info["disk_percent"],
            "urgency": "warning"
        }
    else:
        target["over_quota_warning"] = None

    # Karakteristik & Kapasitas Beban Kerja berdasarkan spesifikasi alokasi hardware
    lab_mode = profile.get("mode", LAB_MODE_BOOST30)
    if is_priority:
        target["workload_specs"] = {
            "mode": "priority",
            "name": "Level 1 Prioritas Riset (20 Core · 60 GB RAM · GPU 0 Dedicated)",
            "cores": 20.0,
            "ram_gb": 60.0,
            "gpu_allowed": True,
            "capable_for": "Deep Learning skala penuh, pelatihan PyTorch/TensorFlow, Computer Vision resolusi tinggi, pemrosesan dataset besar, dan riset skripsi/dosen.",
            "limitations": "Dedicated GPU 0 terisolasi penuh (16 GB VRAM, 60 GB RAM). Gunakan komputasi secara bertanggung jawab.",
            "is_oom_risk": False,
        }
    elif is_gpu_boosted:
        target["workload_specs"] = {
            "mode": "boosted",
            "name": f"Level 2 GPU Boost Aktif (2 Core · 3.0 GB RAM · GPU 1 {GPU_BOOST_VRAM_MB} MB)",
            "cores": 2.0,
            "ram_gb": 3.0,
            "gpu_allowed": True,
            "capable_for": "Akselerasi GPU 1 untuk model AI, CNN, Machine Learning berbasis CUDA, dan inferensi neural network (selama pemakaian VRAM < 4.8 GB).",
            "limitations": "Batas RAM sistem tetap 3.0 GB, CPU 2 Core. Akses GPU bersifat sementara dan akan kembali ke CPU-only saat kedaluwarsa.",
            "is_oom_risk": target.get("ram_percent", 0) >= 85.0,
        }
    elif lab_mode == LAB_MODE_CPU60 or lab_mode in ("cpu60", "basic", "standard"):
        target["workload_specs"] = {
            "mode": "cpu60",
            "name": "Mode 60 (1 Core CPU · 1.5 GB RAM · Tanpa GPU)",
            "cores": 1.0,
            "ram_gb": 1.5,
            "gpu_allowed": False,
            "capable_for": "Scripting Python/C/Java, algoritma dasar, struktur data, pengolahan file CSV/JSON kecil (<50MB), dan visualisasi data sederhana.",
            "limitations": "Maks RAM 1.5 GB. Beban kerja > 1.5 GB akan dihentikan paksa (OOM Kill). Tidak mendukung Machine Learning / Deep Learning (PyTorch/TensorFlow) dan GPU diblokir.",
            "is_oom_risk": target.get("ram_percent", 0) >= 80.0,
        }
    else:
        target["workload_specs"] = {
            "mode": "boost30",
            "name": "Mode 30 (2 Core CPU · 3.0 GB RAM · GPU Boost Ready)",
            "cores": 2.0,
            "ram_gb": 3.0,
            "gpu_allowed": True,
            "capable_for": "Analisis data menengah (Pandas/Numpy), Machine Learning klasik (Scikit-Learn/XGBoost), OpenCV dasar, multi-core 2 Core, serta opsi GPU Boost untuk model AI.",
            "limitations": "Batas RAM sistem 3.0 GB. Tidak mendukung model AI besar / LLM (>7B). Akses GPU membutuhkan izin GPU Boost dari Asisten Lab.",
            "is_oom_risk": target.get("ram_percent", 0) >= 85.0,
        }

    return target



@app.get("/api/export-telemetry")
def export_telemetry(session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    return get_full_snapshot()

@app.post("/api/kill-process")
def kill_process(req: KillProcessRequest, request: Request, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    try:
        p = psutil.Process(req.pid)
        username = p.username()
        proc_name = p.name()
        cmd = p.cmdline()
        cmdline = " ".join(cmd) if cmd else proc_name

        # 1. Proteksi Akun Sistem: Hanya akun user/riset yang boleh di-kill
        allowed_users = set(TRAINING_UIDS.values())
        if username not in allowed_users and not (username.startswith("m") and username[1:].isdigit()):
            raise HTTPException(
                status_code=403,
                detail=f"Ditolak: Proses '{proc_name}' (PID {req.pid}) milik akun sistem '{username}' diproteksi dan TIDAK DAPAT dimatikan."
            )

        # 2. Proteksi Layanan / Shell Sistem Penting (Kecuali server notebook singleuser mahasiswa)
        critical_keywords = ["cloudflared", "1panel", "portainer", "systemd", "dockerd", "uvicorn", "sshd", "gunicorn"]
        is_student_notebook = (proc_name.lower() == "jupyterhub-singleuser" or "singleuser" in cmdline.lower())
        if not is_student_notebook:
            if proc_name.lower() in PROTECTED_PROCESS_NAMES or any(k in cmdline.lower() for k in critical_keywords) or ("jupyterhub" in cmdline.lower() and "singleuser" not in cmdline.lower()):
                raise HTTPException(
                    status_code=403,
                    detail=f"Ditolak: Proses '{proc_name}' (PID {req.pid}) merupakan layanan/shell sistem penting dan diproteksi dari penghentian."
                )

        p.terminate()
        try:
            p.wait(timeout=2)
        except psutil.TimeoutExpired:
            p.kill()

        actor_name = session.get("nama") or "Operator"
        record_audit(
            target=f"{username} (PID {req.pid})",
            action="KILL_PROCESS",
            detail=f"Proses komputasi '{proc_name}' ({req.pid}) milik user {username} dihentikan oleh {actor_name}.",
            log_type="danger"
        )

        return {"success": True, "message": f"Proses PID {req.pid} ({proc_name}) milik user {username} berhasil dihentikan."}
    except psutil.NoSuchProcess:
        return {"success": False, "message": f"Proses PID {req.pid} sudah tidak aktif lagi."}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Gagal menghentikan proses: {str(e)}")

@app.post("/api/kill-user-all")
def kill_user_all(req: KillUserAllRequest, request: Request, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    if req.username not in TRAINING_UIDS.values() and not (req.username.startswith("m") and req.username[1:].isdigit()):
        raise HTTPException(status_code=400, detail="User tidak valid")

    try:
        # 1. Hentikan service systemd SystemdSpawner jika ada
        try:
            subprocess.run(["systemctl", "stop", f"jupyter-{req.username}-singleuser.service"], check=False, timeout=3)
            subprocess.run(["systemctl", "stop", f"jupyter-{req.username}.service"], check=False, timeout=3)
        except Exception:
            pass

        # 2. Hentikan seluruh proses komputasi dan script user
        subprocess.run(["pkill", "-u", req.username], check=False)
        time.sleep(0.3)
        # 3. Paksa hentikan proses yang masih bertahan (SIGKILL)
        subprocess.run(["pkill", "-9", "-u", req.username], check=False)

        # 4. Putus sesi login/terminal user jika ada
        try:
            subprocess.run(["loginctl", "terminate-user", req.username], check=False, timeout=2)
        except Exception:
            pass

        # 4. Bebaskan sesi perangkat aktif di database
        try:
            from app.db import clear_user_active_session
            nim = req.username[1:] if (req.username.startswith("m") and req.username[1:].isdigit()) else req.username
            clear_user_active_session(nim)
        except Exception:
            pass

        actor_name = session.get("nama") or "Operator"
        record_audit(
            target=req.username,
            action="KILL_USER_ALL",
            detail=f"Seluruh sesi dan proses milik user '{req.username}' berhasil dihentikan paksa oleh {actor_name}.",
            log_type="danger"
        )
        return {"success": True, "message": f"Seluruh sesi dan proses komputasi milik user '{req.username}' berhasil dihentikan."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/admin/emergency-release-idle")
def emergency_release_idle(request: Request, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """
    Fitur darurat Admin/Aslab:
    Membebaskan slot praktikum Level 2 dengan menghentikan sesi mahasiswa yang
    benar-benar idle (tidak ada aktivitas komputasi dan tidak ada aktivitas
    notebook dalam `IDLE_RELEASE_MINUTES` menit terakhir).

    Akun Dosen, Aslab, dan Mahasiswa Prioritas Riset (Level 1) selalu di-bypass.
    """
    from app import lab_policy

    try:
        sessions = lab_policy.get_active_level2_sessions()
        snapshot = get_full_snapshot()
        users_by_name = {u.get("username"): u for u in snapshot.get("users", [])}

        stopped_users = []
        skipped_busy = []
        skipped_recent = []
        freed_vram_mb = 0.0

        for sess in sessions:
            uname = sess["username"]
            nim = sess["nim"]
            u = users_by_name.get(uname)

            # Tidak ada data telemetri: kemungkinan server baru start / sedang rusak.
            # Jangan sentuh agar tidak memutus sesi yang sedang bersiap.
            if not u:
                continue

            proc_cpu = float(u.get("cpu_percent") or 0.0)
            gpu_proc_cpu = sum(float(p.get("cpu_percent") or 0.0) for p in u.get("processes", []))
            vram_mb = float(u.get("vram_used_mb") or 0.0)

            # Sedang komputasi aktif -> jangan pernah dimatikan.
            if proc_cpu >= 5.0 or gpu_proc_cpu >= 5.0 or vram_mb >= 1024.0:
                skipped_busy.append(uname)
                continue

            idle_m = lab_policy.idle_minutes(sess.get("last_activity"))
            if idle_m < lab_policy.IDLE_RELEASE_MINUTES:
                skipped_recent.append(uname)
                continue

            # 1. Hentikan service singleuser (SystemdSpawner)
            for unit in (
                f"jupyter-{uname}-singleuser.service",
                f"jupyter-{uname}.service",
            ):
                try:
                    subprocess.run(["systemctl", "stop", unit], check=False, timeout=5)
                except Exception:
                    pass

            # 2. Hentikan seluruh proses milik user (notebook, kernel, dsb.)
            subprocess.run(["pkill", "-u", uname], check=False)
            time.sleep(0.2)
            subprocess.run(["pkill", "-9", "-u", uname], check=False)

            # 3. Lepaskan sesi perangkat di database dashboard
            try:
                from app.db import clear_user_active_session

                clear_user_active_session(nim)
            except Exception:
                pass

            freed_vram_mb += vram_mb
            stopped_users.append(uname)

        actor_name = session.get("nama") or "Operator"
        count = len(stopped_users)
        detail_msg = (
            f"Emergency Slot Release oleh {actor_name}: {count} sesi idle dihentikan "
            f"({freed_vram_mb:.0f} MB VRAM dibebaskan, {len(skipped_busy)} sesi komputasi aktif "
            f"dan {len(skipped_recent)} sesi baru dipertahankan)."
        )
        record_audit(
            target="LEVEL2_POOL",
            action="EMERGENCY_RELEASE_IDLE",
            detail=detail_msg,
            log_type="warning" if count else "info",
        )

        return {
            "success": True,
            "message": detail_msg,
            "released_count": count,
            "skipped_busy": len(skipped_busy),
            "skipped_recent": len(skipped_recent),
            "freed_vram_mb": round(freed_vram_mb, 1),
            "users": stopped_users,
        }
    except Exception as e:
        logger.error(f"Error emergency release idle: {e}")
        raise HTTPException(status_code=500, detail=f"Gagal membebaskan sesi idle: {str(e)}")

@app.post("/api/gpu/sweep-zombies")
def sweep_gpu_zombies(request: Request, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """
    Reclaim VRAM GPU 1 (pool praktikum):
    Hanya membunuh proses Python/IPython milik mahasiswa yang TIDAK memiliki sesi
    notebook aktif lagi (orphan/zombie). Sesi yang masih berjalan, akun sistem,
    aslab, dan mahasiswa Level 1 tidak disentuh.
    """
    from app import lab_policy

    try:
        snapshot = get_full_snapshot()
        gpus = snapshot.get("gpus", [])

        active_users = {
            s["username"] for s in lab_policy.get_active_level2_sessions(include_bypass=True)
        }

        reclaimed_vram_mb = 0.0
        killed_pids = []
        protected_active = []

        for gpu in gpus:
            if gpu.get("index") != 1:
                continue
            for p in gpu.get("processes", []):
                pid = p.get("pid")
                uname = (p.get("username") or "").strip()
                pname = (p.get("name") or "").lower()

                if pid is None:
                    continue
                if p.get("is_system") or not p.get("is_killable"):
                    continue
                if not lab_policy.is_level2_student(uname):
                    continue
                # Sesi masih hidup -> ini proses normal, bukan zombie.
                if uname in active_users:
                    protected_active.append(f"{uname}:{pid}")
                    continue
                if "python" not in pname and "ipykernel" not in pname and "jupyter" not in pname:
                    continue

                try:
                    proc_obj = psutil.Process(pid)
                    proc_obj.terminate()
                    try:
                        proc_obj.wait(timeout=1.5)
                    except psutil.TimeoutExpired:
                        proc_obj.kill()
                        proc_obj.wait(timeout=1.0)

                    killed_pids.append(pid)
                    reclaimed_vram_mb += float(p.get("vram_mb") or 0.0)
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.TimeoutExpired):
                    continue

        actor_name = session.get("nama") or "Operator"
        count = len(killed_pids)
        detail_msg = (
            f"Sweep Zombie GPU 1 oleh {actor_name}: {count} proses orphan dibersihkan "
            f"({reclaimed_vram_mb:.0f} MB VRAM dibebaskan, {len(protected_active)} proses "
            f"milik sesi aktif dipertahankan)."
        )
        record_audit(
            target="GPU_1",
            action="SWEEP_GPU_ZOMBIES",
            detail=detail_msg,
            log_type="warning" if count else "info",
        )

        return {
            "success": True,
            "message": detail_msg,
            "killed_count": count,
            "reclaimed_vram_mb": round(reclaimed_vram_mb, 1),
            "protected_active": len(protected_active),
            "pids": killed_pids,
        }
    except Exception as e:
        logger.error(f"Error sweep GPU zombies: {e}")
        raise HTTPException(status_code=500, detail=f"Gagal menyapu zombie GPU: {str(e)}")

@app.post("/api/reset-password")
def reset_password(req: ResetPasswordRequest, request: Request, session: Dict[str, Any] = Depends(verify_super_admin)):
    if req.username not in TRAINING_UIDS.values():
        raise HTTPException(status_code=400, detail="User target tidak valid (Hanya akun lab/training yang dapat direset)")
    if len(req.new_password) < 4:
        raise HTTPException(status_code=400, detail="Password minimal 4 karakter")
    if "\n" in req.new_password or "\r" in req.new_password or ":" in req.new_password:
        raise HTTPException(status_code=400, detail="Password tidak boleh mengandung karakter newline atau titik dua.")

    try:
        proc = subprocess.run(
            ["sudo", "chpasswd"],
            input=f"{req.username}:{req.new_password}",
            text=True,
            capture_output=True,
            check=True
        )

        actor_name = session.get("nama") or "Super Admin"
        record_audit(
            target=req.username,
            action="RESET_PASSWORD",
            detail=f"Password user '{req.username}' berhasil diperbarui oleh {actor_name}.",
            log_type="warning"
        )

        return {"success": True, "message": f"Password untuk user {req.username} berhasil diubah."}
    except subprocess.CalledProcessError as e:
        raise HTTPException(status_code=500, detail=f"Gagal mengubah password: {e.stderr}")


# ==========================================
# SIMTIK AUTHENTICATION & USER MANAGEMENT API
# ==========================================

@app.post("/api/auth/simtik")
async def auth_simtik(req: SimtikLoginRequest, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Verifikasi NIM & Password langsung ke SIMTIK UMPO (Khusus Operator / Admin)"""
    is_valid, msg, user_data = verify_simtik_credentials(req.nim, req.password)
    if not is_valid:
        status_code = 401
        if isinstance(user_data, dict) and user_data.get("transient_error"):
            status_code = 429 if user_data.get("rate_limited") else 503
        return JSONResponse(status_code=status_code, content={"success": False, "message": msg})

    if not is_ti_nim(req.nim):
        return JSONResponse(
            status_code=403,
            content={
                "success": False,
                "message": "Akses ditolak: hanya mahasiswa Teknik Informatika (S1) yang diizinkan."
            }
        )
    
    # Daftarkan/update user ke database lokal
    nama = user_data.get("nama", f"Mahasiswa {req.nim}")
    user = get_or_create_user(req.nim, nama)
    return {
        "success": True,
        "message": "Login SIMTIK Berhasil",
        "user": user
    }

@app.get("/api/users/students")
def get_students(session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Daftar mahasiswa + status prioritas Level 1, GPU Boost, dan kuota storage."""
    users = list_users()
    active_boosts = set()
    try:
        active_boosts = {str(b.get("nim")) for b in list_active_gpu_boosts()}
    except Exception as exc:
        logger.warning("Gagal membaca GPU boost students: %s", exc)

    for u in users:
        uname = nim_to_username(u["nim"])
        disk_info = get_user_disk_metrics(uname, is_priority=bool(u.get("is_priority")))
        u.update(disk_info)
        u["gpu_boost_active"] = str(u.get("nim")) in active_boosts
    return {"success": True, "users": users}

def _restart_user_sessions(nim: str) -> None:
    """Hentikan sesi OS milik NIM agar spawn berikutnya memakai kuota terbaru.

    systemd hanya menerapkan ulang ``DeviceAllow``/``CPUQuota`` saat unit baru
    dibuat, jadi proses lama harus dihentikan lebih dulu.
    """
    os_username = nim_to_username(nim)
    subprocess.run(["pkill", "-u", os_username], check=False)


def _clamp_boost_hours(hours: int, allow_unlimited: bool = False) -> int:
    """Batasi durasi boost ke rentang 1-12 jam, atau 0 untuk unlimited jika allow_unlimited=True."""
    try:
        value = int(hours)
    except (TypeError, ValueError):
        value = 4
    if allow_unlimited and value == 0:
        return 0
    return max(1, min(value, 12))


SYSTEM_NON_STUDENT_ACCOUNTS = {"labriset", "labadmin", "edy"}


def _require_student(user: Optional[Dict[str, Any]], nim: str) -> Dict[str, Any]:
    """Validasi target boost: harus ada, aktif, dan bukan akun sistem non-mahasiswa."""
    if not user:
        raise HTTPException(status_code=404, detail=f"User NIM {nim} tidak ditemukan.")
    if not user.get("is_active"):
        raise HTTPException(status_code=400, detail=f"Akun NIM {nim} sedang diblokir/nonaktif.")
    clean_id = str(nim).strip().lower()
    if clean_id in SYSTEM_NON_STUDENT_ACCOUNTS or clean_id.startswith("training"):
        raise HTTPException(status_code=400, detail="Akun sistem tidak memerlukan boost.")
    return user


@app.post("/api/users/boost")
def boost_student(req: BoostUserRequest, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Menaikkan NIM ke Mode Prioritas Level 1 (20 Core, 60G, GPU 0)."""
    clean_nim = str(req.nim).strip()
    user = _require_student(get_user(clean_nim), clean_nim)
    if user.get("is_priority"):
        raise HTTPException(status_code=400, detail=f"NIM {clean_nim} sudah berada di Prioritas Level 1.")

    # --- Admission Control ---
    # Hanya ada 1 slot GPU 0 (dedicated) untuk Prioritas Level 1.
    users = list_users()
    active_boosts = 0
    now = datetime.now()
    for u in users:
        if u.get("is_priority"):
            exp_str = u.get("priority_expires_at")
            if exp_str:
                try:
                    exp_dt = datetime.strptime(exp_str, "%Y-%m-%d %H:%M:%S") if isinstance(exp_str, str) else exp_str
                    if exp_dt > now:
                        active_boosts += 1
                except Exception:
                    pass

    if active_boosts >= 1:
        raise HTTPException(
            status_code=400,
            detail="Kapasitas Penuh: Saat ini sudah ada slot prioritas (GPU 0) yang digunakan. Silakan tunggu hingga sesi sebelumnya selesai/expired."
        )
    # -------------------------

    hours = _clamp_boost_hours(req.hours)
    success = set_user_priority(clean_nim, hours, req.reason or "Admin Boost")
    if success:
        _restart_user_sessions(clean_nim)
        actor = session.get("nama") or session.get("nim") or "Operator"
        record_audit(
            target=f"NIM {clean_nim}",
            action="BOOST_PRIORITY",
            detail=f"Dinaikkan ke Mode Prioritas Level 1 (20 Core, 60G, GPU 0) selama {hours} jam oleh {actor}.",
            log_type="success"
        )
        return {"success": True, "message": f"NIM {clean_nim} berhasil di-boost ke Mode Prioritas Level 1 selama {hours} jam."}
    raise HTTPException(status_code=400, detail="Gagal mengaktifkan mode prioritas.")


@app.post("/api/users/unboost")
def unboost_student(req: UserActionRequest, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Mengembalikan NIM ke profil Level 2 (CPU-only, GPU 1 dilepas)."""
    clean_nim = str(req.nim).strip()
    if not get_user(clean_nim):
        raise HTTPException(status_code=404, detail=f"User NIM {clean_nim} tidak ditemukan.")

    success = unset_user_priority(clean_nim)
    if success:
        # Hentikan sesi Level 1 agar GPU 0 dibebaskan dan sesi baru kembali CPU-only.
        _restart_user_sessions(clean_nim)
        actor = session.get("nama") or session.get("nim") or "Operator"
        record_audit(
            target=f"NIM {clean_nim}",
            action="UNBOOST_PRIORITY",
            detail=f"Dikembalikan ke profil Level 2 (CPU-only) oleh {actor}.",
            log_type="info"
        )
        return {"success": True, "message": f"NIM {clean_nim} dikembalikan ke profil Level 2 (CPU-only)."}
    raise HTTPException(status_code=400, detail="Gagal menonaktifkan mode prioritas.")


@app.post("/api/users/gpu-boost")
def gpu_boost_student(req: GpuBoostRequest, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Beri akses sementara ke GPU 1 (Level 2 Boost) untuk satu mahasiswa."""
    clean_nim = str(req.nim).strip()
    user = _require_student(get_user(clean_nim), clean_nim)
    if user.get("is_priority"):
        raise HTTPException(
            status_code=400,
            detail="Mahasiswa ini sedang memakai Prioritas Level 1 (GPU 0). GPU Boost hanya untuk Level 2.",
        )
    if get_lab_mode() != LAB_MODE_BOOST30:
        raise HTTPException(
            status_code=409,
            detail=(
                "GPU Boost hanya tersedia di Mode 30. Lab sedang di Mode 60 (CPU only). "
                "Ubah mode ke Mode 30 terlebih dahulu."
            ),
        )

    hours = _clamp_boost_hours(req.hours, allow_unlimited=True)
    active = list_active_gpu_boosts()
    already_boosted = any(str(item.get("nim")) == clean_nim for item in active)
    if not already_boosted and len(active) >= GPU_BOOST_MAX_SLOTS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Kuota GPU Boost penuh ({GPU_BOOST_MAX_SLOTS} slot). "
                "Cabut boost lain atau tunggu hingga kedaluwarsa."
            ),
        )

    is_unlimited = (hours == 0)
    dur_desc = "tanpa batas waktu (Unlimited)" if is_unlimited else f"selama {hours} jam"

    actor = session.get("nama") or session.get("nim") or "Operator"
    if not set_user_gpu_boost(clean_nim, hours, req.reason or "GPU Boost Level 2", actor):
        raise HTTPException(status_code=400, detail="Gagal mengaktifkan GPU Boost.")

    _restart_user_sessions(clean_nim)
    record_audit(
        target=f"NIM {clean_nim}",
        action="GPU_BOOST",
        detail=(
            f"Akses GPU 1 (Boost Level 2: VRAM {GPU_BOOST_VRAM_MB} MB) "
            f"{dur_desc} oleh {actor}. Alasan: {req.reason or 'GPU Boost Level 2'}."
        ),
        log_type="success",
    )
    return {
        "success": True,
        "message": f"NIM {clean_nim} mendapatkan GPU Boost Level 2 {dur_desc}.",
        "expires_in_hours": hours,
        "is_unlimited": is_unlimited,
        "vram_mb": GPU_BOOST_VRAM_MB,
    }


@app.post("/api/users/gpu-unboost")
def gpu_unboost_student(req: UserActionRequest, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Cabut akses GPU 1 milik satu mahasiswa."""
    clean_nim = str(req.nim).strip()
    if not get_user(clean_nim):
        raise HTTPException(status_code=404, detail=f"User NIM {clean_nim} tidak ditemukan.")

    actor = session.get("nama") or session.get("nim") or "Operator"
    if not unset_user_gpu_boost(clean_nim, actor=actor, reason="Dicabut melalui dashboard"):
        raise HTTPException(status_code=400, detail="Gagal mencabut GPU Boost.")

    _restart_user_sessions(clean_nim)
    record_audit(
        target=f"NIM {clean_nim}",
        action="GPU_UNBOOST",
        detail=f"GPU Boost Level 2 dicabut oleh {actor}. Sesi dihentikan dan kembali CPU-only.",
        log_type="info",
    )
    return {"success": True, "message": f"GPU Boost NIM {clean_nim} dicabut. Sesi akan kembali CPU-only."}


@app.post("/api/lab/gpu-boost-toggle")
def gpu_boost_toggle(req: GpuBoostToggleRequest, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Endpoint kompatibilitas lama. Status GPU Boost sekarang otomatis ditentukan oleh Mode 30/60."""
    enabled = (get_lab_mode() == LAB_MODE_BOOST30)
    return {
        "success": True,
        "enabled": enabled,
        "message": (
            "Status GPU Boost sekarang otomatis dikendalikan oleh Mode Lab "
            f"({'Aktif di Mode 30' if enabled else 'Nonaktif di Mode 60'})."
        ),
    }

@app.post("/api/users/toggle-admin")
def toggle_admin(req: UserActionRequest, session: Dict[str, Any] = Depends(verify_super_admin)):
    """Toggle hak akses admin dashboard untuk NIM tertentu"""
    success = toggle_user_admin(req.nim)
    if success:
        return {"success": True, "message": f"Status Admin untuk NIM {req.nim} berhasil diperbarui."}
    raise HTTPException(status_code=404, detail="User tidak ditemukan.")

@app.post("/api/users/toggle-active")
def toggle_active(req: UserActionRequest, request: Request, session: Dict[str, Any] = Depends(verify_super_admin)):
    """Toggle status aktif/blokir akses untuk NIM tertentu dan kill proses jika diblokir"""
    success = toggle_user_active(req.nim)
    if success:
        conn, engine = get_connection()
        cur = conn.cursor()
        placeholder = "%s" if engine == "postgres" else "?"
        cur.execute(f"SELECT is_active FROM users WHERE nim = {placeholder}", (req.nim,))
        row = cur.fetchone()
        if row:
            is_active = bool(row[0] if engine == "postgres" else row["is_active"])
            if not is_active:
                import subprocess
                os_username = f"m{req.nim}"
                subprocess.run(["pkill", "-u", os_username], check=False)
                subprocess.run(["pkill", "-9", "-u", os_username], check=False)
                try:
                    subprocess.run(["loginctl", "terminate-user", os_username], check=False, timeout=2)
                except:
                    pass
                record_audit(
                    target=f"NIM {req.nim}",
                    action="BLOCK_USER",
                    detail=f"Akun NIM {req.nim} dinonaktifkan/diblokir oleh {session.get('nama')} dan seluruh sesi dihentikan.",
                    log_type="danger"
                )
            else:
                record_audit(
                    target=f"NIM {req.nim}",
                    action="UNBLOCK_USER",
                    detail=f"Akun NIM {req.nim} diaktifkan kembali oleh {session.get('nama')}.",
                    log_type="success"
                )
        return {"success": True, "message": f"Status Akses untuk NIM {req.nim} berhasil diperbarui."}
    raise HTTPException(status_code=404, detail="User tidak ditemukan.")

class AddUserRequest(BaseModel):
    nim: str
    nama: str
    role: str = "mahasiswa"
    is_admin: bool = False
    is_priority: bool = False
    priority_days: int = 30
    password: Optional[str] = None
    create_os_user: bool = True

@app.post("/api/users/clear-cache")
def clear_user_cache(req: UserActionRequest, request: Request, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    import subprocess
    import shutil
    try:
        clean_nim = str(req.nim).strip()
        user_record = db.get_user(clean_nim)
        if not user_record:
            raise HTTPException(status_code=404, detail=f"Mahasiswa dengan NIM {clean_nim} tidak ditemukan di database.")
        
        # Cari username OS & direktori home (biasanya m<nim> atau <nim>)
        possible_unames = [f"m{clean_nim}", clean_nim]
        username = f"m{clean_nim}"
        home_dir = f"/home/m{clean_nim}"
        for u in possible_unames:
            h = f"/home/{u}"
            if os.path.exists(h):
                username = u
                home_dir = h
                break
        
        if not os.path.exists(home_dir):
            return {
                "success": True,
                "message": f"Direktori kerja /home/{username} belum dibuat (mahasiswa belum pernah membuka sesi notebook)."
            }
        
        deleted_items = []
        
        # 1. Hapus cache PIP: ~/.cache/pip
        pip_cache = f"{home_dir}/.cache/pip"
        if os.path.exists(pip_cache):
            cmd = ["rm", "-rf", "--", pip_cache]
            if os.geteuid() != 0:
                cmd = ["sudo", "-n"] + cmd
            subprocess.run(cmd, check=False)
            deleted_items.append("Cache PIP")
        
        # 2. Hapus .ipynb_checkpoints di seluruh direktori user
        cmd_find = ["find", home_dir, "-name", ".ipynb_checkpoints", "-type", "d", "-exec", "rm", "-rf", "{}", "+"]
        if os.geteuid() != 0:
            cmd_find = ["sudo", "-n"] + cmd_find
        subprocess.run(cmd_find, check=False)
        deleted_items.append("Checkpoints Notebook")
        
        # 3. Hapus cache Torch & HuggingFace jika ada
        for sub_cache in ["torch", "huggingface"]:
            p = f"{home_dir}/.cache/{sub_cache}"
            if os.path.exists(p):
                cmd_c = ["rm", "-rf", "--", p]
                if os.geteuid() != 0:
                    cmd_c = ["sudo", "-n"] + cmd_c
                subprocess.run(cmd_c, check=False)
                deleted_items.append(f"Cache {sub_cache.capitalize()}")

        # 4. Bersihkan berkas sementara > 1 hari di ~/.tmp (aman untuk sesi berjalan)
        tmp_dir = f"{home_dir}/.tmp"
        if os.path.isdir(tmp_dir):
            cmd_tmp = ["find", tmp_dir, "-mindepth", "1", "-mtime", "+1", "-exec", "rm", "-rf", "{}", "+"]
            if os.geteuid() != 0:
                cmd_tmp = ["sudo", "-n"] + cmd_tmp
            subprocess.run(cmd_tmp, check=False)
            deleted_items.append("Tmp > 1 Hari")
        
        operator = session.get("nama") or session.get("nim") or "Admin"
        items_desc = ", ".join(deleted_items) if deleted_items else "Cache sudah bersih"
        action_desc = f"Disk Cache Cleared ({items_desc}) oleh {operator}"
        try:
            record_audit(clean_nim, "CLEAR_CACHE", action_desc)
        except Exception as audit_err:
            logger.warning(f"Gagal mencatat audit log clear cache: {audit_err}")
        
        # Refresh metrik disk secara asinkron
        try:
            update_all_user_disk_usage([username])
        except Exception:
            pass
            
        return {
            "success": True,
            "message": f"Pembersihan cache NIM {clean_nim} selesai ({items_desc})."
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error clear cache {req.nim}: {e}")
        return JSONResponse(
            status_code=500,
            content={"success": False, "detail": f"Gagal membersihkan cache: {str(e)}"}
        )


from pydantic import BaseModel
class CopyRequest(BaseModel):
    filepath: str


class DeleteRequest(BaseModel):
    path: str

class RenameRequest(BaseModel):
    old_path: str
    new_name: str

class CreateFolderRequest(BaseModel):
    path: str
    folder_name: str

class MoveRequest(BaseModel):
    source_path: str
    target_dir: str
    is_copy: bool = False

def sanitize_filename(name: str) -> str:
    """Memastikan nama file atau folder aman dari path traversal dan argument injection."""
    if not name or not isinstance(name, str):
        raise HTTPException(status_code=400, detail="Nama file atau folder tidak valid.")
    clean = os.path.basename(name.strip())
    if not clean or clean in [".", ".."] or "/" in name or "\\" in name:
        raise HTTPException(status_code=400, detail="Nama file atau folder tidak valid.")
    if clean.startswith("-"):
        raise HTTPException(status_code=400, detail="Nama file atau folder tidak boleh diawali dengan tanda hubung (-).")
    if "\x00" in clean:
        raise HTTPException(status_code=400, detail="Karakter null-byte terdeteksi.")
    return clean

def resolve_safe_user_path(nim: str, relative_path: str = "", allow_home_root: bool = False, for_write: bool = False) -> tuple[str, str]:
    """
    Validasi keamanan ketat untuk akses file/folder pengguna:
    1. Memastikan clean_nim tidak kosong.
    2. Menemukan direktori home yang valid (/home/<clean_nim> atau /home/m<clean_nim>).
    3. Memastikan direktori home bukan root / atau /home atau direktori sistem.
    4. Menggunakan realpath/resolve untuk mencegah symlink traversal ke luar direktori home.
    5. Menghindari prefix mismatch bug (contoh: /home/user2 vs /home/user).
    6. Mencegah manipulasi root home jika allow_home_root=False.
    7. Mendukung symlink pintasan dataset_shared (/home/dataset_shared) secara read-only untuk akun pengguna.
    """
    clean_nim = "".join(c for c in str(nim) if c.isalnum() or c in ["_", "-"]).strip()
    if not clean_nim:
        raise HTTPException(status_code=400, detail="Identitas pengguna (NIM) tidak valid.")

    if clean_nim == "dataset_shared":
        possible_dirs = ["/home/dataset_shared", "/home/public/datasets"]
    else:
        possible_dirs = [f"/home/{clean_nim}", f"/home/m{clean_nim}"]
    home_dir = None
    for d in possible_dirs:
        if os.path.isdir(d):
            home_dir = os.path.realpath(d)
            break
            
    if not home_dir:
        home_dir = os.path.realpath(f"/home/dataset_shared" if clean_nim == "dataset_shared" else f"/home/m{clean_nim}")

    # Pastikan home_dir aman dan bukan direktori sistem
    if home_dir in ["/", "/home", "/root", "/var", "/tmp", "/etc", "/opt", "/usr"]:
        raise HTTPException(status_code=403, detail="Akses ke direktori sistem ditolak.")

    raw_path = (relative_path or "").strip()
    if "\x00" in raw_path:
        raise HTTPException(status_code=400, detail="Karakter null-byte terdeteksi.")

    # Jika dikirim jalur absolut (dimulai dengan /), tolak jika di luar batas direktori home
    if raw_path.startswith("/") and raw_path != "/":
        home_dir_sep = home_dir.rstrip(os.sep) + os.sep
        if raw_path != home_dir and not raw_path.startswith(home_dir_sep):
            raise HTTPException(status_code=400, detail="Jalur direktori absolut di luar batas akses tidak diizinkan.")
        safe_rel_path = raw_path[len(home_dir):].lstrip("/")
    else:
        safe_rel_path = raw_path.lstrip("/")

    joined = os.path.abspath(os.path.join(home_dir, safe_rel_path))
    
    # Path traversal check: pastikan joined berada di dalam home_dir
    # Menggunakan trailing slash untuk mencegah prefix collision
    home_dir_sep = home_dir.rstrip(os.sep) + os.sep
    if joined != home_dir and not joined.startswith(home_dir_sep):
        raise HTTPException(status_code=400, detail="Jalur direktori tidak valid atau di luar batas akses pengguna.")

    # Symlink traversal check jika target sudah ada di filesystem
    if os.path.exists(joined):
        real_target = os.path.realpath(joined)
        shared_dir = os.path.realpath("/home/dataset_shared")
        shared_dir_sep = shared_dir.rstrip(os.sep) + os.sep
        is_in_home = (real_target == home_dir or real_target.startswith(home_dir_sep))
        is_in_shared = (real_target == shared_dir or real_target.startswith(shared_dir_sep))

        if not (is_in_home or is_in_shared):
            raise HTTPException(status_code=403, detail="Akses ditolak: Symbolic link mengarah ke luar direktori aman.")

        # Blokir operasi modifikasi pada direktori bersama dataset_shared jika bukan dikelola langsung
        if is_in_shared and for_write and clean_nim != "dataset_shared":
            raise HTTPException(status_code=403, detail="Akses ditolak: Direktori bersama dataset_shared bersifat hanya-baca (read-only) untuk akun pengguna.")
            
    if not allow_home_root and joined == home_dir:
        raise HTTPException(status_code=400, detail="Operasi tidak diizinkan pada direktori utama pengguna (home root).")

    return home_dir, joined

@app.get("/api/users/{nim}/files")
def list_user_files(nim: str, path: str = "", session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    import subprocess, os
    home_dir, target_path = resolve_safe_user_path(nim, path, allow_home_root=True)
    if not os.path.exists(home_dir):
        return {
            "success": True, 
            "files": [], 
            "not_created": True, 
            "message": f"Direktori kerja /home/{os.path.basename(home_dir)} belum dibuat (mahasiswa belum pernah membuka sesi notebook)."
        }
    if not os.path.exists(target_path):
        return {"success": False, "files": [], "detail": "Direktori tidak ditemukan."}
    
    cmd = ["find", target_path, "-maxdepth", "1", "-printf", "%f|%y|%s|%T@\n"]
    if os.geteuid() != 0:
        cmd = ["sudo", "-n"] + cmd
        
    try:
        res = subprocess.run(cmd, capture_output=True, text=True)
        files = []
        for line in res.stdout.splitlines():
            parts = line.split("|")
            if len(parts) >= 4:
                name = parts[0]
                typ = parts[1]
                size = parts[2]
                mtime = parts[3]
                if name == "." or name == "..":
                    continue
                files.append({
                    "name": name,
                    "is_dir": typ == 'd',
                    "size": int(size),
                    "mtime": float(mtime)
                })
        return {"success": True, "files": sorted(files, key=lambda x: (not x['is_dir'], x['name'].lower()))}
    except Exception as e:
        return {"success": False, "detail": "Terjadi kesalahan internal: " + str(e)[:100]}

from fastapi.responses import Response, FileResponse, StreamingResponse
import mimetypes

@app.get("/api/users/{nim}/download")
def download_user_file(nim: str, filepath: str, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    import subprocess, os
    home_dir, target_path = resolve_safe_user_path(nim, filepath, allow_home_root=False)
    if not os.path.isfile(target_path):
        raise HTTPException(status_code=404, detail="File tidak ditemukan atau berupa direktori.")
        
    mime, _ = mimetypes.guess_type(target_path)
    filename = os.path.basename(target_path)

    # 1. Jika file dapat dibaca langsung oleh proses backend, gunakan FileResponse bawaan kernel (zero-copy)
    if os.access(target_path, os.R_OK):
        return FileResponse(
            path=target_path,
            filename=filename,
            media_type=mime or "application/octet-stream"
        )

    # 2. Jika memerlukan privilege escalation (sudo -n), gunakan streaming iterator tanpa memuat seluruh file ke RAM
    cmd = ["cat", "--", target_path]
    if os.geteuid() != 0:
        cmd = ["sudo", "-n"] + cmd
    
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def iterfile():
        try:
            while True:
                chunk = proc.stdout.read(64 * 1024)  # 64KB per chunk
                if not chunk:
                    break
                yield chunk
        finally:
            if proc.stdout:
                proc.stdout.close()
            proc.wait()

    return StreamingResponse(
        iterfile(),
        media_type=mime or "application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )

@app.post("/api/users/{nim}/copy-to-shared")
def copy_file_to_shared(nim: str, req: CopyRequest, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    import subprocess, os
    home_dir, target_path = resolve_safe_user_path(nim, req.filepath, allow_home_root=False)
    if not os.path.exists(target_path):
        raise HTTPException(status_code=404, detail="File atau direktori sumber tidak ditemukan.")
        
    shared_dir = "/home/dataset_shared"
    os.makedirs(shared_dir, exist_ok=True)
    dest_path = os.path.join(shared_dir, os.path.basename(target_path))
    
    cmd = ["cp", "-r", "--", target_path, dest_path]
    if os.geteuid() != 0:
        cmd = ["sudo", "-n"] + cmd
        
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return {"success": False, "detail": "Sistem gagal memproses permintaan ini. (Detail: " + res.stderr.strip()[:100] + ")" if res.stderr else "Sistem gagal memproses permintaan ini."}
        
    cmd_chmod = ["chmod", "-R", "755", "--", dest_path]
    if os.geteuid() != 0:
        cmd_chmod = ["sudo", "-n"] + cmd_chmod
    subprocess.run(cmd_chmod, check=False)
    
    return {"success": True, "message": f"Berhasil disalin ke {dest_path}"}


@app.post("/api/users/{nim}/delete")
def delete_file(nim: str, req: DeleteRequest, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    import os, subprocess
    home_dir, target_path = resolve_safe_user_path(nim, req.path, allow_home_root=False, for_write=True)
    if not os.path.exists(target_path):
        return {"success": True, "message": "File atau direktori sudah tidak ada."}
    
    cmd = ["rm", "-rf", "--", target_path]
    if os.geteuid() != 0:
        cmd = ["sudo", "-n"] + cmd
        
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return {"success": False, "detail": "Sistem gagal memproses permintaan ini. (Detail: " + res.stderr.strip()[:100] + ")" if res.stderr else "Sistem gagal memproses permintaan ini."}
    return {"success": True}

@app.post("/api/users/{nim}/rename")
def rename_file(nim: str, req: RenameRequest, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    import os, subprocess
    home_dir, old_path = resolve_safe_user_path(nim, req.old_path, allow_home_root=False, for_write=True)
    if not os.path.exists(old_path):
        raise HTTPException(status_code=404, detail="File atau direktori tidak ditemukan.")
        
    clean_new_name = sanitize_filename(req.new_name)
    new_path = os.path.join(os.path.dirname(old_path), clean_new_name)
    home_dir_sep = home_dir.rstrip(os.sep) + os.sep
    if new_path != home_dir and not new_path.startswith(home_dir_sep):
        raise HTTPException(status_code=400, detail="Jalur direktori tidak valid atau di luar batas akses.")
        
    if os.path.exists(new_path):
        return {"success": False, "detail": f"Nama '{clean_new_name}' sudah digunakan oleh file/folder lain."}
        
    cmd = ["mv", "--", old_path, new_path]
    if os.geteuid() != 0:
        cmd = ["sudo", "-n"] + cmd
        
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return {"success": False, "detail": "Sistem gagal memproses permintaan ini. (Detail: " + res.stderr.strip()[:100] + ")" if res.stderr else "Sistem gagal memproses permintaan ini."}
    return {"success": True}

@app.post("/api/users/{nim}/create-folder")
def create_folder(nim: str, req: CreateFolderRequest, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    import os, subprocess
    home_dir, parent_dir = resolve_safe_user_path(nim, req.path, allow_home_root=True, for_write=True)
    if not os.path.exists(parent_dir):
        raise HTTPException(status_code=404, detail="Direktori induk tidak ditemukan.")
        
    clean_folder = sanitize_filename(req.folder_name)
    target_path = os.path.join(parent_dir, clean_folder)
        
    if os.path.exists(target_path):
        return {"success": False, "detail": f"Folder atau file dengan nama '{clean_folder}' sudah ada."}
        
    cmd = ["mkdir", "--", target_path]
    if os.geteuid() != 0:
        cmd = ["sudo", "-n"] + cmd
        
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return {"success": False, "detail": "Sistem gagal memproses permintaan ini. (Detail: " + res.stderr.strip()[:100] + ")" if res.stderr else "Sistem gagal memproses permintaan ini."}
        
    owner = os.path.basename(home_dir)
    chown_cmd = ["chown", f"{owner}:{owner}", "--", target_path]
    if os.geteuid() != 0:
        chown_cmd = ["sudo", "-n"] + chown_cmd
    subprocess.run(chown_cmd, check=False)
    
    return {"success": True}

@app.post("/api/users/{nim}/upload")
def upload_file(nim: str, path: str = Form(...), file: UploadFile = File(...), session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    import os, subprocess, shutil
    home_dir, parent_dir = resolve_safe_user_path(nim, path, allow_home_root=True, for_write=True)
    if not os.path.exists(parent_dir):
        raise HTTPException(status_code=404, detail="Direktori tujuan tidak ditemukan.")
        
    clean_filename = sanitize_filename(file.filename or "uploaded_file")
    target_path = os.path.join(parent_dir, clean_filename)
        
    tmp_path = f"/tmp/upload_{secrets.token_hex(16)}.tmp"
    try:
        with open(tmp_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
            
        cmd = ["cp", "--", tmp_path, target_path]
        if os.geteuid() != 0:
            cmd = ["sudo", "-n"] + cmd
            
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            return {"success": False, "detail": "Sistem gagal memproses permintaan ini. (Detail: " + res.stderr.strip()[:100] + ")" if res.stderr else "Sistem gagal memproses permintaan ini."}
            
        owner = os.path.basename(home_dir)
        chown_cmd = ["chown", f"{owner}:{owner}", "--", target_path]
        if os.geteuid() != 0:
            chown_cmd = ["sudo", "-n"] + chown_cmd
        subprocess.run(chown_cmd, check=False)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
            
    return {"success": True}

@app.post("/api/users/{nim}/move")
def move_file(nim: str, req: MoveRequest, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    import os, subprocess
    home_dir, source_path = resolve_safe_user_path(nim, req.source_path, allow_home_root=False, for_write=True)
    if not os.path.exists(source_path):
        raise HTTPException(status_code=404, detail="File atau direktori sumber tidak ditemukan.")
        
    home_dir_target, target_parent = resolve_safe_user_path(nim, req.target_dir, allow_home_root=True, for_write=True)
    if not os.path.exists(target_parent):
        raise HTTPException(status_code=404, detail="Direktori tujuan tidak ditemukan.")
        
    target_path = os.path.join(target_parent, os.path.basename(source_path))
        
    bin_cmd = "cp" if req.is_copy else "mv"
    cmd = [bin_cmd]
    if req.is_copy:
        cmd.append("-r")
    cmd.extend(["--", source_path, target_path])
    
    if os.geteuid() != 0:
        cmd = ["sudo", "-n"] + cmd
        
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return {"success": False, "detail": "Sistem gagal memproses permintaan ini. (Detail: " + res.stderr.strip()[:100] + ")" if res.stderr else "Sistem gagal memproses permintaan ini."}
        
    if req.is_copy:
        owner = os.path.basename(home_dir)
        chown_cmd = ["chown", "-R", f"{owner}:{owner}", "--", target_path]
        if os.geteuid() != 0:
            chown_cmd = ["sudo", "-n"] + chown_cmd
        subprocess.run(chown_cmd, check=False)
        
    return {"success": True}

class UpdateUserNameRequest(BaseModel):
    nama: str

@app.post("/api/users/{nim}/update-name")
def update_user_name(nim: str, req: UpdateUserNameRequest, request: Request, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    clean_nama = req.nama.strip()
    if not clean_nama:
        raise HTTPException(status_code=400, detail="Nama tidak boleh kosong.")
    
    clean_nim = str(nim).strip()
    conn, engine = get_connection()
    cur = conn.cursor()
    try:
        placeholder = "%s" if engine == "postgres" else "?"
        cur.execute(f"SELECT nim FROM users WHERE nim = {placeholder}", (clean_nim,))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Mahasiswa tidak ditemukan.")

        cur.execute(f"UPDATE users SET nama = {placeholder} WHERE nim = {placeholder}", (clean_nama, clean_nim))
        conn.commit()
    finally:
        cur.close()
        conn.close()

    record_audit(
        target=f"NIM {clean_nim}",
        action="UPDATE_USER_NAME",
        detail=f"Admin {session.get('nama')} memperbarui nama mahasiswa NIM {clean_nim} menjadi '{clean_nama}'.",
        log_type="info"
    )
    return {"success": True, "message": f"Nama untuk NIM {clean_nim} berhasil diperbarui menjadi {clean_nama}."}

def create_system_os_user(os_username: str, password: Optional[str] = None) -> tuple[bool, str]:
    """Membuat akun user Linux OS, grup video/render, direktori home 0700, dan symlink dataset_shared."""
    if os.environ.get("TESTING") or os.environ.get("PYTEST_CURRENT_TEST"):
        return True, "Mock OS user created in test mode"

    import pwd
    try:
        try:
            pwd.getpwnam(os_username)
            user_exists = True
        except KeyError:
            user_exists = False

        if not user_exists:
            cmd = ["useradd", "-m", "-s", "/bin/bash", "-G", "video,render", "--", os_username]
            if os.geteuid() != 0:
                cmd = ["sudo", "-n"] + cmd
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if res.returncode != 0:
                return False, f"Gagal membuat akun OS: {res.stderr.strip()}"

            chmod_cmd = ["chmod", "0700", f"/home/{os_username}"]
            if os.geteuid() != 0:
                chmod_cmd = ["sudo", "-n"] + chmod_cmd
            subprocess.run(chmod_cmd, check=False, timeout=5)

        # Pasang symlink ~/dataset_shared jika ada
        shared_path = "/home/dataset_shared"
        symlink_path = f"/home/{os_username}/dataset_shared"
        if os.path.exists(shared_path) and os.path.isdir(f"/home/{os_username}") and not os.path.exists(symlink_path):
            ln_cmd = ["ln", "-s", shared_path, symlink_path]
            if os.geteuid() != 0:
                ln_cmd = ["sudo", "-n"] + ln_cmd
            subprocess.run(ln_cmd, check=False, timeout=5)

        # Set password jika diberikan
        if password and password.strip():
            ch_cmd = ["chpasswd"]
            if os.geteuid() != 0:
                ch_cmd = ["sudo", "-n"] + ch_cmd
            proc = subprocess.Popen(ch_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            _, err = proc.communicate(input=f"{os_username}:{password.strip()}\n", timeout=5)
            if proc.returncode != 0:
                return False, f"User OS dibuat tetapi gagal mengatur password: {err.strip()}"

        return True, "Akun OS dan home direktori berhasil disiapkan"
    except Exception as exc:
        logger.warning(f"Error creating OS user {os_username}: {exc}")
        return False, str(exc)

@app.post("/api/users")
def add_user(req: AddUserRequest, request: Request, session: Dict[str, Any] = Depends(verify_super_admin)):
    clean_nim = req.nim.strip().lower()
    if clean_nim.startswith("m") and clean_nim[1:].isdigit():
        clean_nim = clean_nim[1:]

    clean_nama = req.nama.strip()
    if not clean_nim or not clean_nama:
        raise HTTPException(status_code=400, detail="NIM/Username dan Nama Lengkap wajib diisi.")

    if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_\-\.]{2,31}$", clean_nim):
        raise HTTPException(status_code=400, detail="Format NIM/Username tidak valid. Karakter pertama harus huruf atau angka (3-32 karakter).")

    if req.password and ("\n" in req.password or "\r" in req.password):
        raise HTTPException(status_code=400, detail="Password tidak boleh mengandung karakter baris baru (newline).")

    target_role = (req.role or "mahasiswa").strip().lower()
    if target_role not in ["mahasiswa", "aslab", "admin"]:
        raise HTTPException(status_code=400, detail="Role tidak valid (pilih: mahasiswa, aslab, atau admin).")
    if req.is_admin:
        target_role = "admin"

    conn, engine = get_connection()
    cur = conn.cursor()
    placeholder = "%s" if engine == "postgres" else "?"
    try:
        cur.execute(f"SELECT nim FROM users WHERE nim = {placeholder}", (clean_nim,))
        if cur.fetchone():
            raise HTTPException(status_code=400, detail=f"Pengguna dengan NIM/Username '{clean_nim}' sudah terdaftar.")

        expires_str = None
        if req.is_priority:
            expires_at = datetime.now() + timedelta(days=max(1, int(req.priority_days or 30)))
            expires_str = expires_at.strftime("%Y-%m-%d %H:%M:%S")

        cur.execute(
            f"""INSERT INTO users (
                nim, nama, is_admin, is_active, role, is_priority, priority_expires_at
            ) VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})""",
            (
                clean_nim,
                clean_nama,
                1 if target_role == "admin" else 0,
                1,
                target_role,
                1 if req.is_priority else 0,
                expires_str,
            )
        )
        conn.commit()
    finally:
        cur.close()
        conn.close()

    os_msg = ""
    if req.create_os_user:
        os_username = f"m{clean_nim}" if clean_nim.isdigit() else clean_nim
        ok, msg = create_system_os_user(os_username, req.password)
        if not ok:
            logger.warning(f"Akun DB dibuat tapi OS user gagal: {msg}")
            os_msg = f" (Perhatian: {msg})"

    admin_nama = session.get("nama") or "Super Admin"
    role_label = target_role.upper()
    prio_label = " · Level 1 Prioritas Riset" if req.is_priority else ""
    record_audit(
        target=f"NIM {clean_nim}",
        action="ADD_USER",
        detail=f"Menambahkan pengguna baru: {clean_nama} ({clean_nim}) sebagai {role_label}{prio_label} oleh {admin_nama}.{os_msg}",
        log_type="info"
    )
    return {
        "success": True,
        "message": f"Pengguna {clean_nama} ({clean_nim}) berhasil ditambahkan sebagai {role_label}{os_msg}.",
        "nim": clean_nim
    }

@app.delete("/api/users/{nim}")
def delete_user(nim: str, request: Request, session: Dict[str, Any] = Depends(verify_super_admin)):
    clean_nim = nim.strip().lower()
    if clean_nim.startswith("m") and clean_nim[1:].isdigit():
        clean_nim = clean_nim[1:]

    conn, engine = get_connection()
    cur = conn.cursor()
    placeholder = "%s" if engine == "postgres" else "?"
    cur.execute(f"DELETE FROM users WHERE nim = {placeholder}", (clean_nim,))
    conn.commit()

    import subprocess
    os_username = f"m{clean_nim}" if clean_nim.isdigit() else clean_nim
    subprocess.run(["pkill", "-9", "-u", os_username], check=False)
    try:
        subprocess.run(["loginctl", "terminate-user", os_username], check=False, timeout=2)
    except Exception:
        pass
    record_audit(
        target=f"NIM {clean_nim}",
        action="DELETE_USER",
        detail=f"User {clean_nim} (OS user {os_username}) dihapus dari sistem beserta sesinya oleh {session.get('nama')}.",
        log_type="danger"
    )
    return {"success": True, "message": "User berhasil dihapus."}

@app.post("/api/admin/backup")
def trigger_backup(request: Request, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Membuat snapshot backup database instan (Admin / Aslab)"""
    res = perform_database_backup()
    if not res:
        raise HTTPException(status_code=500, detail="Gagal membuat backup database.")
    record_audit(
        target="SYSTEM_DATABASE",
        action="BACKUP_DATABASE",
        detail=f"Backup database dibuat manual: {os.path.basename(res)} oleh {session.get('nama')}",
        log_type="info"
    )
    return {"success": True, "message": "Backup database berhasil dibuat.", "backup_file": res}

@app.get("/api/admin/backups")
def get_backups(session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Mendaftar seluruh file snapshot backup database yang tersedia"""
    return {"success": True, "backups": list_database_backups()}

@app.post("/api/admin/restore")
def trigger_restore(
    req: RestoreDatabaseRequest,
    request: Request,
    session: Dict[str, Any] = Depends(verify_super_admin)
):
    """Memulihkan database SQLite dari snapshot cadangan (Hanya Super Admin dengan verifikasi PIN)"""
    client_ip = get_client_ip(request)
    pin = req.pin.strip()
    if not pin:
        raise HTTPException(status_code=400, detail="PIN Super Admin wajib diisi untuk verifikasi pemulihan.")

    db_pin_hash = get_master_pin_hash()
    target_pin_ref = db_pin_hash if db_pin_hash else ADMIN_PIN
    if not verify_master_pin(pin, target_pin_ref):
        record_audit(
            target="SYSTEM_DATABASE",
            action="RESTORE_FAILED",
            detail=f"Percobaan pemulihan database dari '{req.filename}' ditolak: PIN Master salah dari {client_ip}",
            log_type="danger"
        )
        raise HTTPException(status_code=401, detail="PIN Super Admin salah. Otorisasi pemulihan ditolak.")

    res = perform_database_restore(req.filename)
    if not res.get("success"):
        raise HTTPException(status_code=500, detail=res.get("message", "Gagal memulihkan database."))

    admin_nama = session.get("nama") or "Super Admin"
    pre_file = os.path.basename(res.get("pre_restore_backup") or "")
    record_audit(
        target="SYSTEM_DATABASE",
        action="RESTORE_DATABASE",
        detail=f"Database dipulihkan dari snapshot '{req.filename}' oleh {admin_nama}. Cadangan darurat: {pre_file}",
        log_type="danger"
    )
    return {
        "success": True,
        "message": f"Database berhasil dipulihkan dari {req.filename}. Snapshot darurat tersimpan.",
        "pre_restore_backup": res.get("pre_restore_backup"),
    }

@app.post("/api/admin/checkpoint-wal")
def trigger_wal_checkpoint(request: Request, session: Dict[str, Any] = Depends(verify_operator_or_admin)):
    """Melakukan checkpoint dan truncate SQLite WAL log untuk membebaskan ruang disk (Admin / Aslab)"""
    res = checkpoint_wal_database()
    if not res.get("success"):
        raise HTTPException(status_code=500, detail=res.get("message", "Gagal checkpoint WAL."))
    record_audit(
        target="SYSTEM_DATABASE",
        action="CHECKPOINT_WAL",
        detail=f"SQLite WAL checkpoint dieksekusi oleh {session.get('nama')}",
        log_type="info"
    )
    return res


# WebSocket Manager for real-time live telemetry
class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []
        self.connection_sessions: Dict[WebSocket, str] = {}

    def count_for_session(self, session_key: str) -> int:
        return sum(1 for key in self.connection_sessions.values() if key == session_key)

    async def connect(self, websocket: WebSocket, session_key: Optional[str] = None):
        await websocket.accept()
        self.active_connections.append(websocket)
        if session_key:
            self.connection_sessions[websocket] = session_key

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        self.connection_sessions.pop(websocket, None)

    async def broadcast(self, data: dict):
        for connection in list(self.active_connections):
            try:
                await connection.send_json(data)
            except Exception:
                self.disconnect(connection)

manager = ConnectionManager()


@app.post("/api/ws-ticket")
def create_ws_ticket(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    session: Dict[str, Any] = Depends(verify_operator_or_admin),
):
    """Tiket sekali pakai untuk membuka WebSocket tanpa menaruh token sesi di URL."""
    now_ts = time.time()
    for key in [k for k, v in WS_TICKETS.items() if v.get("expires_at", 0) < now_ts]:
        WS_TICKETS.pop(key, None)

    ticket = secrets.token_urlsafe(32)
    WS_TICKETS[ticket] = {
        "expires_at": now_ts + WS_TICKET_TTL_SECONDS,
        "session_key": credentials.credentials if credentials else "unknown",
        "role": session.get("role"),
    }
    return {
        "success": True,
        "ticket": ticket,
        "expires_in": WS_TICKET_TTL_SECONDS,
    }


@app.websocket("/ws")
@app.websocket("/ws/telemetry")
async def websocket_endpoint(websocket: WebSocket):
    ticket = (websocket.query_params.get("ticket") or "").strip()
    info = WS_TICKETS.pop(ticket, None) if ticket else None

    if not info or time.time() > info.get("expires_at", 0):
        await websocket.close(code=1008)
        return

    session_key = str(info.get("session_key") or ticket)
    if manager.count_for_session(session_key) >= WS_MAX_CONNECTIONS_PER_SESSION:
        await websocket.close(code=1008)
        return

    await manager.connect(websocket, session_key)
    try:
        await websocket.send_json(get_full_snapshot())
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)

@app.on_event("startup")
async def startup_event():
    # Inisialisasi tabel database
    init_db()

    async def telemetry_broadcaster():
        while True:
            try:
                if manager.active_connections:
                    snapshot = get_full_snapshot()
                    await manager.broadcast(snapshot)
            except Exception as e:
                print("Broadcast error:", e)
            await asyncio.sleep(1.0)

    async def auto_expire_worker():
        while True:
            try:
                expired_nims = auto_expire_priorities()
                # Level 1 (GPU 0) kedaluwarsa: hentikan sesi agar kembali ke Level 2.
                for nim in expired_nims:
                    os_username = nim_to_username(nim)
                    subprocess.run(["pkill", "-u", os_username], check=False)
                    try:
                        subprocess.run(["loginctl", "terminate-user", os_username], check=False, timeout=2)
                    except Exception:
                        pass
                    record_audit(
                        target=f"NIM {nim}",
                        action="AUTO_EXPIRE_BOOST",
                        detail="Durasi Prioritas habis. Sesi notebook dihentikan dan user kembali ke profil Level 2 (CPU-only).",
                        log_type="info"
                    )

                # GPU Boost Level 2 kedaluwarsa: hentikan sesi agar GPU 1 dilepas.
                expired_gpu_nims = auto_expire_gpu_boosts()
                for nim in expired_gpu_nims:
                    os_username = nim_to_username(nim)
                    subprocess.run(["pkill", "-u", os_username], check=False)
                    record_audit(
                        target=f"NIM {nim}",
                        action="AUTO_EXPIRE_GPU_BOOST",
                        detail="Durasi GPU Boost Level 2 habis. Sesi dihentikan dan GPU 1 dikembalikan ke pool.",
                        log_type="info"
                    )
            except Exception as e:
                print("Auto expire worker error:", e)
            await asyncio.sleep(60.0)

    async def gpu_guard_worker():
        """Tegakkan kuota VRAM per mahasiswa di GPU Boost (GPU 1)."""
        from app import gpu_guard
        while True:
            try:
                await asyncio.to_thread(gpu_guard.run_gpu_guard_once)
            except Exception as e:
                print("GPU guard worker error:", e)
            await asyncio.sleep(30.0)

    async def disk_usage_worker():
        while True:
            try:
                try:
                    db_users = list_users()
                    extra_unames = [f"m{u['nim']}" if str(u['nim']).isdigit() else str(u['nim']) for u in db_users if u.get("nim")]
                except Exception:
                    extra_unames = []
                await asyncio.to_thread(update_all_user_disk_usage, extra_unames)
            except Exception as e:
                print("Disk usage worker error:", e)
            await asyncio.sleep(60.0)

    async def daily_backup_worker():
        # Backup sekali saat startup jika belum ada backup hari ini
        try:
            today_prefix = f"lab_users_backup_{datetime.now().strftime('%Y%m%d')}"
            existing = list_database_backups()
            if not any(b["filename"].startswith(today_prefix) for b in existing):
                await asyncio.to_thread(perform_database_backup)
        except Exception as e:
            print("Startup auto-backup error:", e)

        while True:
            # Otomatis backup berkala setiap 24 jam (86400 detik)
            await asyncio.sleep(86400)
            try:
                await asyncio.to_thread(perform_database_backup)
            except Exception as e:
                print("Daily auto-backup worker error:", e)

    asyncio.create_task(telemetry_broadcaster())
    asyncio.create_task(auto_expire_worker())
    asyncio.create_task(gpu_guard_worker())
    asyncio.create_task(disk_usage_worker())
    asyncio.create_task(daily_backup_worker())

# Serve static frontend dist if it exists
FRONTEND_DIST = os.getenv("FRONTEND_DIST", os.path.join(PROJECT_ROOT, "frontend", "dist"))
if os.path.exists(FRONTEND_DIST):
    app.mount("/assets", StaticFiles(directory=os.path.join(FRONTEND_DIST, "assets")), name="assets")

    @app.get("/{full_path:path}")
    async def serve_frontend(full_path: str):
        if full_path.startswith("api/") or full_path.startswith("ws/"):
            raise HTTPException(status_code=404)
        base_dir = os.path.realpath(FRONTEND_DIST)
        base_dir_sep = base_dir.rstrip(os.sep) + os.sep
        target_path = os.path.realpath(os.path.join(base_dir, full_path.lstrip("/")))
        # Cegah Arbitrary File Read / Path Traversal di luar FRONTEND_DIST
        if target_path != base_dir and not target_path.startswith(base_dir_sep):
            raise HTTPException(status_code=403, detail="Akses ditolak: Percobaan path traversal terdeteksi.")
        if os.path.isfile(target_path):
            cache_headers = (
                {"Cache-Control": "no-cache, must-revalidate"}
                if target_path.endswith(".html")
                else None
            )
            return FileResponse(target_path, headers=cache_headers)
        index_file = os.path.join(base_dir, "index.html")
        if os.path.isfile(index_file):
            # index.html tidak boleh di-cache agar update frontend langsung terpakai.
            return FileResponse(index_file, headers={"Cache-Control": "no-cache, must-revalidate"})
        raise HTTPException(status_code=404, detail="File frontend tidak ditemukan.")
