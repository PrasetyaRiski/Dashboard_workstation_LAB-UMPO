import asyncio
import importlib
import os
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BACKEND_DIR = os.path.join(REPO_ROOT, "backend")
for _p in (REPO_ROOT, BACKEND_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app import simtik_auth


def _import_jupyterhub_simtik_auth():
    """Import jupyterhub_simtik_auth dengan stub minimal jika paket jupyterhub tidak terpasang di env tes."""
    stubs = {}

    if "tornado" not in sys.modules:
        try:
            import tornado.web  # noqa: F401
        except ImportError:
            t_mod = types.ModuleType("tornado")
            t_web = types.ModuleType("tornado.web")

            class _HTTPError(Exception):
                def __init__(self, status_code=500, log_message=None, *args, **kwargs):
                    super().__init__(log_message or kwargs.get("reason") or f"HTTP {status_code}")
                    self.status_code = status_code
                    self.reason = kwargs.get("reason", "")
                    self.log_message = log_message

            t_web.HTTPError = _HTTPError
            t_http = types.ModuleType("tornado.httpclient")
            t_mod.web = t_web
            t_mod.httpclient = t_http
            stubs["tornado"] = t_mod
            stubs["tornado.web"] = t_web
            stubs["tornado.httpclient"] = t_http

    if "jupyterhub" not in sys.modules:
        try:
            import jupyterhub.auth  # noqa: F401
        except ImportError:
            jh = types.ModuleType("jupyterhub")
            jh_auth = types.ModuleType("jupyterhub.auth")
            jh_handlers = types.ModuleType("jupyterhub.handlers")
            jh_handlers_base = types.ModuleType("jupyterhub.handlers.base")
            jh_utils = types.ModuleType("jupyterhub.utils")
            jh_spawner = types.ModuleType("jupyterhub.spawner")

            class _DummyAuthenticator:
                pass

            class _DummyBaseHandler:
                pass

            class _DummySpawner:
                options_form = "default_form"

                def options_from_form(self, formdata):
                    return formdata

            jh_auth.Authenticator = _DummyAuthenticator
            jh_handlers_base.BaseHandler = _DummyBaseHandler
            jh_utils.url_path_join = lambda *parts: "/".join(p.strip("/") for p in parts)
            jh_spawner.Spawner = _DummySpawner

            stubs["jupyterhub"] = jh
            stubs["jupyterhub.auth"] = jh_auth
            stubs["jupyterhub.handlers"] = jh_handlers
            stubs["jupyterhub.handlers.base"] = jh_handlers_base
            stubs["jupyterhub.utils"] = jh_utils
            stubs["jupyterhub.spawner"] = jh_spawner

    if "systemdspawner" not in sys.modules:
        try:
            import systemdspawner  # noqa: F401
        except ImportError:
            ss = types.ModuleType("systemdspawner")

            class _DummySystemdSpawner:
                options_form = "default_form"

                def options_from_form(self, formdata):
                    return formdata

            ss.SystemdSpawner = _DummySystemdSpawner
            stubs["systemdspawner"] = ss

    if "lab_gemini" not in sys.modules:
        try:
            import lab_gemini  # noqa: F401
        except ImportError:
            stubs["lab_gemini"] = types.ModuleType("lab_gemini")

    for name, mod in stubs.items():
        sys.modules[name] = mod

    if "jupyterhub_simtik_auth" in sys.modules:
        return importlib.reload(sys.modules["jupyterhub_simtik_auth"])
    return importlib.import_module("jupyterhub_simtik_auth")


def _json_response(status_code: int, payload, headers=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = headers or {}
    if isinstance(payload, Exception):
        resp.json.side_effect = payload
    else:
        resp.json.return_value = payload
    return resp


def test_simak_auth_success_returns_real_name_and_calls_logout():
    """Login sukses via REST API SIMAK harus mengembalikan nama asli, client_id=lab_umpo_ai, dan mencabut sesi via logout."""
    posted = []

    class SuccessSession:
        def post(self, url, json=None, headers=None, timeout=20):
            posted.append((url, json, headers))
            if url.endswith("/v1/auth/login/mhs"):
                return _json_response(
                    200,
                    {
                        "error": False,
                        "message": "Login Mahasiswa berhasil",
                        "data": {
                            "user": {
                                "id": "25534009",
                                "nama": "HAFIDZ AHMAD MUZAKHI",
                                "role": "mahasiswa",
                            },
                            "token": "eyJhbGciOiJFUzI1NiJ9.dummy.sig",
                        },
                    },
                )
            if url.endswith("/v1/auth/logout"):
                return _json_response(200, {"error": False, "message": "Logout berhasil", "data": None})
            raise AssertionError(f"Unexpected URL: {url}")

        def close(self):
            pass

    with patch.object(simtik_auth.requests, "Session", side_effect=lambda: SuccessSession()):
        valid, msg, data = simtik_auth.verify_simtik_credentials("25534009", "secret")

    assert valid is True
    assert data["nim"] == "25534009"
    assert data["nama"] == "HAFIDZ AHMAD MUZAKHI"
    assert "transient_error" not in data
    assert len(posted) == 2
    assert posted[0][0].endswith("/v1/auth/login/mhs")
    assert posted[0][1]["client_id"] == simtik_auth.SIMAK_CLIENT_ID
    assert posted[1][0].endswith("/v1/auth/logout")
    assert posted[1][2]["Authorization"] == "Bearer eyJhbGciOiJFUzI1NiJ9.dummy.sig"


def test_simak_auth_retries_on_connection_error_then_succeeds():
    """verify_simtik_credentials harus retry saat ConnectionError sementara dan sukses pada percobaan berikutnya."""
    call_count = {"n": 0}

    class FlakySession:
        def post(self, url, json=None, headers=None, timeout=20):
            if url.endswith("/v1/auth/login/mhs"):
                call_count["n"] += 1
                if call_count["n"] == 1:
                    raise requests.exceptions.ConnectionError("Connection refused")
                return _json_response(
                    200,
                    {
                        "error": False,
                        "message": "Login berhasil",
                        "data": {
                            "user": {"id": "21533045", "nama": "Budi Santoso", "role": "mahasiswa"},
                            "token": "tok-123",
                        },
                    },
                )
            return _json_response(200, {"error": False, "message": "Logout berhasil", "data": None})

        def close(self):
            pass

    with patch.object(simtik_auth.requests, "Session", side_effect=lambda: FlakySession()), \
         patch.object(simtik_auth.time, "sleep", return_value=None):
        valid, msg, data = simtik_auth.verify_simtik_credentials("21533045", "secret", max_retries=1)

    assert valid is True
    assert data["nim"] == "21533045"
    assert data["nama"] == "Budi Santoso"
    assert call_count["n"] == 2


def test_simak_auth_marks_transient_error_on_timeout_and_non_json_gateway():
    """Timeout maupun 502 HTML non-JSON dari gateway harus menandai transient_error=True."""
    class TimeoutSession:
        def post(self, url, json=None, headers=None, timeout=20):
            raise requests.exceptions.Timeout("read timed out")

        def close(self):
            pass

    with patch.object(simtik_auth.requests, "Session", side_effect=lambda: TimeoutSession()), \
         patch.object(simtik_auth.time, "sleep", return_value=None):
        valid, msg, data = simtik_auth.verify_simtik_credentials("21533045", "secret", max_retries=1)

    assert valid is False
    assert data.get("transient_error") is True
    assert "timeout" in msg.lower()

    class BadGatewaySession:
        def post(self, url, json=None, headers=None, timeout=20):
            return _json_response(502, ValueError("<html>502 Bad Gateway</html>"))

        def close(self):
            pass

    with patch.object(simtik_auth.requests, "Session", side_effect=lambda: BadGatewaySession()), \
         patch.object(simtik_auth.time, "sleep", return_value=None):
        valid, msg, data = simtik_auth.verify_simtik_credentials("21533045", "secret", max_retries=1)

    assert valid is False
    assert data.get("transient_error") is True
    assert "502" in msg


def test_simak_auth_401_wrong_password_is_not_transient_and_no_retry():
    """HTTP 401 (password salah) harus langsung gagal tanpa retry dan tanpa transient_error."""
    attempts = {"count": 0}

    class WrongPassSession:
        def post(self, url, json=None, headers=None, timeout=20):
            attempts["count"] += 1
            return _json_response(
                401,
                {"error": True, "message": "NIM atau password yang Anda masukkan salah", "data": None},
            )

        def close(self):
            pass

    with patch.object(simtik_auth.requests, "Session", side_effect=lambda: WrongPassSession()), \
         patch.object(simtik_auth.time, "sleep", return_value=None) as mock_sleep:
        valid, msg, data = simtik_auth.verify_simtik_credentials("21533045", "wrong", max_retries=1)

    assert valid is False
    assert "salah" in msg.lower()
    assert data == {}
    assert attempts["count"] == 1
    mock_sleep.assert_not_called()


def test_simak_auth_429_rate_limit_no_retry_and_flags_rate_limited():
    """HTTP 429 tidak boleh di-retry dan harus menandai transient_error + rate_limited."""
    attempts = {"count": 0}

    class RateLimitSession:
        def post(self, url, json=None, headers=None, timeout=20):
            attempts["count"] += 1
            return _json_response(429, {"error": True, "message": "Too many requests"}, headers={"Retry-After": "900"})

        def close(self):
            pass

    with patch.object(simtik_auth.requests, "Session", side_effect=lambda: RateLimitSession()), \
         patch.object(simtik_auth.time, "sleep", return_value=None) as mock_sleep:
        valid, msg, data = simtik_auth.verify_simtik_credentials("21533045", "secret", max_retries=2)

    assert valid is False
    assert data.get("transient_error") is True
    assert data.get("rate_limited") is True
    assert "900" in msg
    assert attempts["count"] == 1
    mock_sleep.assert_not_called()


def test_ensure_linux_user_skips_usermod_when_groups_already_present():
    """Fast-path: jika user sudah ada dan sudah masuk grup video & render, subprocess tidak boleh dipanggil."""
    mod = _import_jupyterhub_simtik_auth()

    fake_pw = SimpleNamespace(pw_gid=1001)
    fake_groups = {
        "video": SimpleNamespace(gr_gid=44, gr_mem=["m21533045"]),
        "render": SimpleNamespace(gr_gid=109, gr_mem=["m21533045"]),
    }

    with patch.object(mod.pwd, "getpwnam", return_value=fake_pw), \
         patch.object(mod.grp, "getgrnam", side_effect=lambda name: fake_groups[name]), \
         patch.object(mod.subprocess, "run") as mock_run:
        ok = mod.ensure_linux_user("m21533045")

    assert ok is True
    mock_run.assert_not_called()


def test_ensure_linux_user_retries_on_transient_useradd_lock_failure():
    """Jika useradd gagal sementara (misal /etc/passwd terkunci), harus retry dan berhasil."""
    mod = _import_jupyterhub_simtik_auth()

    useradd_results = [
        SimpleNamespace(returncode=10, stderr="useradd: cannot lock /etc/passwd; try again later."),
        SimpleNamespace(returncode=0, stderr=""),
    ]
    run_calls = []

    def fake_run(cmd, *args, **kwargs):
        run_calls.append(cmd)
        if "useradd" in cmd:
            return useradd_results.pop(0)
        return SimpleNamespace(returncode=0, stderr="")

    with patch.object(mod.pwd, "getpwnam", side_effect=KeyError("not found")), \
         patch.object(mod.subprocess, "run", side_effect=fake_run), \
         patch.object(mod, "ensure_dataset_shared_symlink", return_value=None), \
         patch.object(mod.time, "sleep", return_value=None):
        ok = mod.ensure_linux_user("m25539999")

    assert ok is True
    useradd_invocations = [c for c in run_calls if "useradd" in c]
    assert len(useradd_invocations) == 2


def test_options_from_form_remains_callable():
    """Spawner.options_from_form dan SystemdSpawner.options_from_form tidak boleh ditimpa menjadi None."""
    _import_jupyterhub_simtik_auth()
    from jupyterhub.spawner import Spawner
    from systemdspawner import SystemdSpawner

    assert Spawner.options_form is None
    assert SystemdSpawner.options_form is None
    assert callable(Spawner.options_from_form)
    assert callable(SystemdSpawner.options_from_form)


def test_authenticate_raises_503_and_429_on_simak_transient_errors():
    """Saat SIMAK mengalami transient_error/rate_limited, authenticate() harus raise HTTPError 503/429 bukan return None."""
    mod = _import_jupyterhub_simtik_auth()
    auth = mod.SimtikAuthenticator()
    fake_handler = SimpleNamespace(request=SimpleNamespace(remote_ip="10.0.0.1"))

    with patch.object(
        simtik_auth,
        "verify_simtik_credentials",
        return_value=(False, "Koneksi ke server SIMAK UMPO timeout.", {"transient_error": True}),
    ):
        with pytest.raises(mod.tornado.web.HTTPError) as exc_info:
            asyncio.run(auth.authenticate(fake_handler, {"username": "21533045", "password": "secret"}))
    assert exc_info.value.status_code == 503

    with patch.object(
        simtik_auth,
        "verify_simtik_credentials",
        return_value=(False, "Terlalu banyak percobaan login.", {"transient_error": True, "rate_limited": True}),
    ):
        with pytest.raises(mod.tornado.web.HTTPError) as exc_info:
            asyncio.run(auth.authenticate(fake_handler, {"username": "21533045", "password": "secret"}))
    assert exc_info.value.status_code == 429


def test_authenticate_raises_503_when_ensure_linux_user_fails():
    """Saat ensure_linux_user gagal, authenticate() harus raise HTTPError(503) bukan return None."""
    mod = _import_jupyterhub_simtik_auth()
    auth = mod.SimtikAuthenticator()
    fake_handler = SimpleNamespace(request=SimpleNamespace(remote_ip="10.0.0.1"))

    with patch.object(
        simtik_auth,
        "verify_simtik_credentials",
        return_value=(True, "OK", {"nim": "21533045", "nama": "Mahasiswa 21533045"}),
    ), patch.object(mod, "is_user_process_running", return_value=False), \
       patch.object(mod, "ensure_linux_user", return_value=False), \
       patch("app.db.get_or_create_user", return_value={"is_active": True}), \
       patch("app.db.set_user_active_session", return_value=None):
        with pytest.raises(mod.tornado.web.HTTPError) as exc_info:
            asyncio.run(auth.authenticate(fake_handler, {"username": "21533045", "password": "secret"}))

    assert exc_info.value.status_code == 503


def test_labriset_telemetry_reports_level1_priority(monkeypatch):
    """GET /api/user-telemetry/labriset harus melaporkan Level 1 (GPU 0, 20 core, 60G) meski is_priority=0 di DB."""
    from fastapi.testclient import TestClient
    from app import main as main_module

    token = "test-admin-telemetry"
    main_module.ACTIVE_SESSIONS[token] = {
        "role": "admin",
        "nim": None,
        "nama": "Super Admin",
        "expires_at": 9999999999.0,
    }
    monkeypatch.setattr(
        main_module,
        "get_full_snapshot",
        lambda: {"gpus": [{"index": 0, "name": "RTX 4000 Ada", "total_vram_mb": 16384}], "users": []},
    )
    with patch("app.db.is_user_priority", return_value=False), \
         patch("app.db.is_user_gpu_boosted", return_value=False), \
         patch("app.db.get_lab_profile", return_value={"ram_limit_mb": 3072.0, "cpu_limit_cores": 2.0}), \
         patch("app.telemetry.get_user_disk_metrics", return_value={"disk_used_mb": 10.0, "disk_quota_gb": 50.0, "disk_percent": 0.0, "is_over_quota": False}):
        client = TestClient(main_module.app)
        resp = client.get("/api/user-telemetry/labriset", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["is_priority"] is True
    assert "Level 1" in body["tier"]
    assert body["gpu_index"] == 0
    assert body["cpu_cores_limit"] == 20
    assert body["ram_max_mb"] == 61440.0


def test_level1_boost_allows_aslab_and_admin_students(monkeypatch):
    """POST /api/users/boost harus mengizinkan mahasiswa dengan role aslab atau admin."""
    from fastapi.testclient import TestClient
    from app import main as main_module

    token = "test-admin-boost-aslab"
    main_module.ACTIVE_SESSIONS[token] = {
        "role": "admin",
        "nim": None,
        "nama": "Super Admin",
        "expires_at": 9999999999.0,
    }
    aslab_user = {"nim": "23533757", "nama": "Meyta Najma", "role": "aslab", "is_admin": False, "is_active": True, "is_priority": False}
    monkeypatch.setattr(main_module, "get_user", lambda nim: aslab_user if nim == "23533757" else None)
    monkeypatch.setattr(main_module, "list_users", lambda: [aslab_user])
    monkeypatch.setattr(main_module, "set_user_priority", lambda nim, hours, reason: True)
    monkeypatch.setattr(main_module, "_restart_user_sessions", lambda nim: None)
    monkeypatch.setattr(main_module, "record_audit", lambda **kwargs: None)

    client = TestClient(main_module.app)
    resp = client.post(
        "/api/users/boost",
        json={"nim": "23533757", "hours": 4, "reason": "Riset Aslab"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True
