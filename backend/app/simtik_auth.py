"""
Modul Otentikasi Mahasiswa SIMAK UMPO (REST API v1)
Menghubungkan otentikasi login mahasiswa ke REST API resmi SIMAK UMPO:
POST https://srv.simakumpo.com/v1/auth/login/mhs
"""

import logging
import os
import re
import time
import requests

logger = logging.getLogger("simtik_auth")
logging.basicConfig(level=logging.INFO)

SIMAK_BASE_URL = os.getenv("SIMAK_BASE_URL", "https://srv.simakumpo.com").rstrip("/")
SIMAK_LOGIN_URL = f"{SIMAK_BASE_URL}/v1/auth/login/mhs"
SIMAK_USER_URL = f"{SIMAK_BASE_URL}/v1/auth/user"
SIMAK_LOGOUT_URL = f"{SIMAK_BASE_URL}/v1/auth/logout"
SIMAK_CLIENT_ID = os.getenv("SIMAK_CLIENT_ID", "lab_umpo_ai").strip() or "lab_umpo_ai"

# Kebijakan Prodi Lab AI UMPO:
# Hanya mahasiswa Teknik Informatika (S1) yang diizinkan masuk.
# Struktur NIM UMPO: YYPPNNNN (8 digit), dengan PP = kode prodi.
# Contoh: 21533045 -> angkatan 2021, prodi 53 (Teknik Informatika), nomor 3045.
PRODI_TI_CODE = "53"
NIM_TI_REGEX = re.compile(r"^\d{2}53\d{4}$")


def is_ti_nim(nim: str) -> bool:
    """True jika NIM berformat 8 digit dan berkode prodi Teknik Informatika (53)."""
    return bool(NIM_TI_REGEX.match(str(nim).strip()))


def _logout_simak_session(session: requests.Session, token: str, timeout: int = 5) -> None:
    """Best-effort mencabut sesi SIMAK setelah verifikasi agar tidak menumpuk sesi yatim."""
    if not token:
        return
    try:
        session.post(
            SIMAK_LOGOUT_URL,
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {token}",
            },
            timeout=timeout,
        )
    except Exception:
        # Gagal logout SIMAK tidak menggagalkan login lokal; jangan pernah mencatat token ke log.
        pass


def verify_simtik_credentials(nim: str, password: str, timeout: int = 20, max_retries: int = 1) -> tuple[bool, str, dict]:
    """
    Memverifikasi kredensial mahasiswa ke REST API SIMAK UMPO.
    Returns:
        (is_valid: bool, message: str, user_data: dict)
        Jika terjadi gangguan jaringan/timeout/server SIMAK sementara,
        user_data berisi {"transient_error": True} (dan "rate_limited": True bila HTTP 429)
        agar caller dapat membedakannya dari kesalahan kredensial (password/NIM salah).
    """
    nim = str(nim).strip()
    if not nim or not password:
        return False, "NIM dan Password tidak boleh kosong.", {}

    payload = {
        "nim": nim,
        "password": password,
        "client_id": SIMAK_CLIENT_ID,
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    last_err_msg = "Server autentikasi SIMAK UMPO sedang tidak dapat dihubungi. Silakan coba beberapa saat lagi."

    for attempt in range(max_retries + 1):
        session = requests.Session()
        try:
            resp = session.post(
                SIMAK_LOGIN_URL,
                json=payload,
                headers=headers,
                timeout=timeout,
            )

            try:
                body = resp.json()
            except ValueError:
                body = None

            status = resp.status_code

            # Kasus 1: HTTP 200 -> validasi kontrak minimum JSON
            if status == 200 and isinstance(body, dict):
                if body.get("error") is False:
                    data_obj = body.get("data")
                    token = data_obj.get("token") if isinstance(data_obj, dict) else None
                    user_obj = data_obj.get("user") if isinstance(data_obj, dict) else None

                    if isinstance(token, str) and token.strip() and isinstance(user_obj, dict):
                        role = str(user_obj.get("role") or "").strip().lower()
                        # Cabut sesi SIMAK karena JupyterHub/Web Admin mengelola sesi sendiri.
                        _logout_simak_session(session, token.strip())

                        if role and role != "mahasiswa":
                            logger.warning(f"SIMAK menolak NIM {nim}: role tidak sesuai ({role})")
                            return False, "Akses ditolak: akun tidak berstatus mahasiswa.", {}

                        user_id = str(user_obj.get("id") or nim).strip() or nim
                        nama = str(user_obj.get("nama") or "").strip() or f"Mahasiswa {nim}"
                        user_data = {
                            "nim": user_id,
                            "nama": nama,
                            "level": "mhs",
                            "role": role or "mahasiswa",
                        }
                        return True, "Otentikasi SIMAK Berhasil", user_data

                # HTTP 200 tapi error=true atau payload tidak sesuai kontrak
                err_msg = str(body.get("message") or "NIM atau password yang Anda masukkan salah.").strip()
                return False, err_msg, {}

            # Kasus 2: Kesalahan kredensial / input / akses ditolak (jangan retry)
            if status in (400, 401, 403, 404):
                default_msgs = {
                    400: "Format NIM atau input login tidak valid.",
                    401: "NIM atau password yang Anda masukkan salah.",
                    403: "Akses akun ditolak oleh layanan SIMAK UMPO.",
                    404: "Akun mahasiswa tidak ditemukan di SIMAK UMPO.",
                }
                api_msg = str(body.get("message")).strip() if isinstance(body, dict) and body.get("message") else ""
                return False, api_msg or default_msgs[status], {}

            # Kasus 3: Rate limit (10 req/15 menit per IP+akun) -> JANGAN retry
            if status == 429:
                retry_after = resp.headers.get("Retry-After", "").strip() if hasattr(resp, "headers") else ""
                msg = "Terlalu banyak percobaan login ke SIMAK UMPO. Silakan tunggu beberapa menit lalu coba lagi."
                if retry_after:
                    msg = f"Terlalu banyak percobaan login ke SIMAK UMPO. Coba lagi setelah {retry_after} detik."
                logger.warning(f"SIMAK rate limit (HTTP 429) untuk NIM {nim}")
                return False, msg, {"transient_error": True, "rate_limited": True}

            # Kasus 4: Timeout upstream (408), gangguan server (5xx), atau respons non-JSON gateway
            if status == 408 or status >= 500 or body is None:
                last_err_msg = (
                    f"Layanan autentikasi SIMAK UMPO sedang mengalami gangguan sementara (HTTP {status}). "
                    "Silakan coba beberapa saat lagi."
                )
                if attempt < max_retries:
                    logger.warning(
                        f"SIMAK mengembalikan HTTP {status} untuk NIM {nim} "
                        f"(percobaan {attempt + 1}/{max_retries + 1}), mencoba ulang..."
                    )
                    time.sleep(0.8)
                    continue
                logger.error(f"SIMAK gagal setelah {max_retries + 1} percobaan untuk NIM {nim}: HTTP {status}")
                return False, last_err_msg, {"transient_error": True}

            # Fallback status lain
            api_msg = str(body.get("message")).strip() if isinstance(body, dict) and body.get("message") else ""
            return False, api_msg or f"Gagal memverifikasi akun ke SIMAK (HTTP {status}).", {}

        except requests.exceptions.Timeout:
            last_err_msg = "Koneksi ke server SIMAK UMPO timeout. Silakan coba beberapa saat lagi."
            if attempt < max_retries:
                logger.warning(
                    f"Timeout menghubungi SIMAK UMPO untuk NIM {nim} "
                    f"(percobaan {attempt + 1}/{max_retries + 1}), mencoba ulang..."
                )
                time.sleep(0.8)
                continue
            logger.error(f"Timeout saat menghubungi SIMAK UMPO untuk NIM {nim}")
            return False, last_err_msg, {"transient_error": True}
        except requests.exceptions.RequestException as e:
            last_err_msg = f"Terjadi kesalahan jaringan ke SIMAK UMPO: {str(e)}"
            if attempt < max_retries:
                logger.warning(
                    f"Network error menghubungi SIMAK UMPO untuk NIM {nim} "
                    f"(percobaan {attempt + 1}/{max_retries + 1}): {e}"
                )
                time.sleep(0.8)
                continue
            logger.error(f"Network error saat menghubungi SIMAK UMPO: {e}")
            return False, last_err_msg, {"transient_error": True}
        except Exception as e:
            logger.error(f"Internal error di verifikasi SIMAK: {e}")
            return False, f"Kesalahan internal sistem otentikasi: {str(e)}", {"transient_error": True}
        finally:
            try:
                session.close()
            except Exception:
                pass

    return False, last_err_msg, {"transient_error": True}


if __name__ == "__main__":
    print(f"SIMAK Auth Module -> {SIMAK_LOGIN_URL} (client_id={SIMAK_CLIENT_ID})")
