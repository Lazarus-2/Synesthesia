"""Cross-platform E2E test runner for Synesthesia (Windows + Linux)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

_E2E_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _E2E_DIR.parents[2]
_FRONTEND_DIR = _REPO_ROOT / "frontend" / "web"
_PYTEST_INI = _E2E_DIR / "pytest.ini"


def _port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_ready(url: str, timeout: float = 5.0) -> bool:
    try:
        resp = httpx.get(url, timeout=timeout, trust_env=False)
        return resp.status_code == 200
    except Exception:
        return False


def _wait_for_http(url: str, label: str, proc: subprocess.Popen[Any] | None, timeout_s: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"{label} exited prematurely with code {proc.returncode}")
        if _http_ready(url):
            return
        time.sleep(0.5)
    raise TimeoutError(f"{label} did not become ready at {url} within {timeout_s}s")


def _terminate_proc(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            if sys.platform.startswith("win"):
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:
                proc.kill()
        except Exception:
            pass


def _spawn_frontend(
    mode: str,
    port: int,
    log_dir: Path,
    api_url: str | None = None,
) -> subprocess.Popen[Any]:
    next_js = _FRONTEND_DIR / "node_modules" / "next" / "dist" / "bin" / "next"
    if not next_js.exists():
        raise FileNotFoundError(f"Next.js binary not found at {next_js}")

    has_prod_build = (_FRONTEND_DIR / ".next" / "BUILD_ID").exists()
    effective_mode = mode
    api_rebound = bool(
        api_url and api_url.rstrip("/") not in {"http://127.0.0.1:8001", "http://localhost:8001"}
    )
    if api_rebound and effective_mode in ("auto", "prod"):
        print(
            f"[e2e] notice: api_url rebound to {api_url}; switching frontend from "
            f"'{effective_mode}' to 'dev' so NEXT_PUBLIC_API_URL is honored"
        )
        effective_mode = "dev"

    use_prod = effective_mode == "prod" or (effective_mode == "auto" and has_prod_build)
    if use_prod and not has_prod_build:
        npm_cmd = "npm.cmd" if sys.platform.startswith("win") else "npm"
        subprocess.run([npm_cmd, "run", "build"], cwd=str(_FRONTEND_DIR), check=True)

    subcmd = "start" if use_prod else "dev"
    log_path = log_dir / f"frontend_{subcmd}.log"
    cmd = ["node", str(next_js), subcmd, "-H", "127.0.0.1", "-p", str(port)]
    env = os.environ.copy()
    env.setdefault("NEXT_TELEMETRY_DISABLED", "1")
    env["CI"] = "true"
    if api_url:
        env["NEXT_PUBLIC_API_URL"] = api_url
    log_file = log_path.open("w", encoding="utf-8")
    try:
        return subprocess.Popen(
            cmd,
            cwd=str(_FRONTEND_DIR),
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
    finally:
        log_file.close()


def _spawn_backend(
    mode: str,
    port: int,
    tmp_dir: Path,
    log_dir: Path,
    allowed_origins: list[str] | None = None,
) -> tuple[subprocess.Popen[Any], subprocess.Popen[Any] | None]:
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env.setdefault("AUTH_SECRET_KEY", "e2e-dev-secret-key-at-least-32-bytes")
    env.setdefault("LLM_PROVIDER", "ollama")

    storage_dir = tmp_dir / "storage"
    upload_dir = storage_dir / "uploads"
    stems_dir = storage_dir / "stems"
    upload_dir.mkdir(parents=True, exist_ok=True)
    stems_dir.mkdir(parents=True, exist_ok=True)
    env["STORAGE_DIR"] = str(storage_dir)
    env["AUDIO_UPLOAD_DIR"] = str(upload_dir)
    env["STEMS_DIR"] = str(stems_dir)

    if mode == "sqlite":
        env["DATABASE_BACKEND"] = "sqlite"
        env["SQLITE_DB_PATH"] = str(tmp_dir / "synesthesia.db")
        env["DUCKDB_PATH"] = str(tmp_dir / "analytics.duckdb")
        env["REDIS_ENABLED"] = "false"
        env["ORCHESTRATOR_MODE"] = "local"

    if allowed_origins:
        env["ALLOWED_ORIGINS"] = json.dumps(allowed_origins)

    api_log = (log_dir / "uvicorn_e2e.log").open("w", encoding="utf-8")
    try:
        api_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "backend.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            cwd=str(_REPO_ROOT),
            env=env,
            stdout=api_log,
            stderr=subprocess.STDOUT,
        )
    finally:
        api_log.close()

    worker_proc: subprocess.Popen[Any] | None = None
    if mode == "mongo":
        worker_log = (log_dir / "worker_e2e.log").open("w", encoding="utf-8")
        try:
            worker_proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "taskiq",
                    "worker",
                    "backend.worker:broker",
                    "backend.tasks",
                    "--workers",
                    "1",
                ],
                cwd=str(_REPO_ROOT),
                env=env,
                stdout=worker_log,
                stderr=subprocess.STDOUT,
            )
        finally:
            worker_log.close()

    return api_proc, worker_proc


def _run_seed_samples(mode: str, tmp_dir: Path) -> None:
    seed_script = _REPO_ROOT / "backend" / "scripts" / "seed_samples.py"
    if not seed_script.exists():
        return
    seed_env = os.environ.copy()
    storage_dir = tmp_dir / "storage"
    upload_dir = storage_dir / "uploads"
    stems_dir = storage_dir / "stems"
    upload_dir.mkdir(parents=True, exist_ok=True)
    stems_dir.mkdir(parents=True, exist_ok=True)
    seed_env["STORAGE_DIR"] = str(storage_dir)
    seed_env["AUDIO_UPLOAD_DIR"] = str(upload_dir)
    seed_env["STEMS_DIR"] = str(stems_dir)
    if mode == "sqlite":
        seed_env["DATABASE_BACKEND"] = "sqlite"
        seed_env["SQLITE_DB_PATH"] = str(tmp_dir / "synesthesia.db")
        seed_env["DUCKDB_PATH"] = str(tmp_dir / "analytics.duckdb")
    res = subprocess.run(
        [sys.executable, str(seed_script)],
        cwd=str(_REPO_ROOT),
        env=seed_env,
        check=False,
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        print(
            f"[e2e] warning: seed_samples.py exited with {res.returncode} in {mode} mode; "
            "sample_job_id fixture will fall back to uploading c_major_4_4.wav"
        )


def _build_marker_expr(tier: str, smoke: bool, include_network: bool) -> str:
    tier_map = {
        "1": "e2e_tier1",
        "2": "e2e_tier2",
        "3": "e2e_tier3",
        "4": "e2e_tier4",
        "all": "(e2e_tier1 or e2e_tier2 or e2e_tier3 or e2e_tier4)",
    }
    parts = [tier_map[tier]]
    if smoke:
        parts.append("baseline_smoke")
    if not include_network:
        parts.append("not live_network")
    return " and ".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Synesthesia cross-platform E2E runner")
    parser.add_argument("--tier", choices=["1", "2", "3", "4", "all"], default="1")
    parser.add_argument("--mode", choices=["auto", "sqlite", "mongo", "attach"], default="auto")
    parser.add_argument("--frontend", choices=["auto", "prod", "dev", "skip"], default="auto")
    parser.add_argument("--smoke", action="store_true", help="Run baseline_smoke tests only")
    parser.add_argument("--include-network", action="store_true", help="Include live_network tests")
    parser.add_argument("--headed", action="store_true", help="Launch Chromium in headed mode")
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER, help="Extra arguments forwarded to pytest")
    args = parser.parse_args(argv)

    run_tmp_root = _E2E_DIR / "artifacts" / "run_tmp"
    run_tmp_root.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="synesthesia_e2e_", dir=str(run_tmp_root)))
    log_dir = _E2E_DIR / "artifacts" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    api_url = os.environ.get("E2E_API_URL", "http://127.0.0.1:8001").rstrip("/")
    frontend_url = os.environ.get("E2E_FRONTEND_URL", "http://127.0.0.1:3001").rstrip("/")

    spawned: list[subprocess.Popen[Any]] = []

    # Pre-resolve frontend URL/port so ALLOWED_ORIGINS includes it when backend spawns
    fe_already_ready = False
    fe_port = urlparse(frontend_url).port or 3001
    if args.frontend != "skip":
        if _http_ready(frontend_url):
            fe_already_ready = True
        elif _port_open("127.0.0.1", fe_port):
            fe_port = _free_port()
            frontend_url = f"http://127.0.0.1:{fe_port}"

    allowed_origins = list(
        dict.fromkeys(
            [
                frontend_url,
                frontend_url.replace("127.0.0.1", "localhost"),
                "http://localhost:3001",
                "http://127.0.0.1:3001",
            ]
        )
    )

    try:
        # 1. Resolve / boot backend unless --smoke or --mode attach
        if args.mode == "attach":
            pass
        elif args.smoke:
            # Smoke mode only needs Next.js (backend optional; attaches if already running)
            pass
        elif args.mode == "auto":
            if _http_ready(f"{api_url}/health"):
                print(f"[e2e] attached to healthy backend at {api_url}")
            else:
                parsed_api = urlparse(api_url)
                api_port = parsed_api.port or 8001
                if _port_open("127.0.0.1", api_port):
                    api_port = _free_port()
                    api_url = f"http://127.0.0.1:{api_port}"
                boot_mode = "mongo" if (_port_open("127.0.0.1", 27017) and _port_open("127.0.0.1", 6379)) else "sqlite"
                print(f"[e2e] booting backend in {boot_mode} mode on {api_url}")
                api_proc, worker_proc = _spawn_backend(
                    boot_mode,
                    api_port,
                    tmp_dir,
                    log_dir,
                    allowed_origins=allowed_origins,
                )
                spawned.append(api_proc)
                if worker_proc is not None:
                    spawned.append(worker_proc)
                try:
                    _wait_for_http(f"{api_url}/health", "backend", api_proc, timeout_s=30.0)
                except Exception as exc:
                    print(f"[e2e] warning: auto backend boot did not become ready ({exc}); requires_full_stack tests will skip")
                    _terminate_proc(api_proc)
                    _terminate_proc(worker_proc)
                else:
                    _run_seed_samples(boot_mode, tmp_dir)
        else:
            parsed_api = urlparse(api_url)
            api_port = parsed_api.port or 8001
            if _port_open("127.0.0.1", api_port):
                api_port = _free_port()
                api_url = f"http://127.0.0.1:{api_port}"
            print(f"[e2e] booting backend in {args.mode} mode on {api_url}")
            api_proc, worker_proc = _spawn_backend(
                args.mode,
                api_port,
                tmp_dir,
                log_dir,
                allowed_origins=allowed_origins,
            )
            spawned.append(api_proc)
            if worker_proc is not None:
                spawned.append(worker_proc)
            _wait_for_http(f"{api_url}/health", "backend", api_proc, timeout_s=45.0)
            _run_seed_samples(args.mode, tmp_dir)

        # 2. Resolve / boot frontend
        if args.frontend != "skip":
            if fe_already_ready:
                print(f"[e2e] attached to healthy frontend at {frontend_url}")
            else:
                print(f"[e2e] booting Next.js ({args.frontend}) on {frontend_url}")
                fe_proc = _spawn_frontend(args.frontend, fe_port, log_dir, api_url=api_url)
                spawned.append(fe_proc)
                _wait_for_http(frontend_url, "frontend", fe_proc, timeout_s=60.0)

        # 3. Invoke pytest
        marker_expr = _build_marker_expr(args.tier, args.smoke, args.include_network)
        pytest_cmd = [
            sys.executable,
            "-m",
            "pytest",
            "-c",
            str(_PYTEST_INI),
            str(_E2E_DIR),
            "-m",
            marker_expr,
            "-v",
        ]
        if args.pytest_args:
            extra = [a for a in args.pytest_args if a != "--"]
            pytest_cmd.extend(extra)

        run_env = os.environ.copy()
        run_env["E2E_API_URL"] = api_url
        run_env["E2E_FRONTEND_URL"] = frontend_url
        run_env["E2E_HEADLESS"] = "0" if args.headed else "1"
        existing_no_proxy = run_env.get("NO_PROXY") or run_env.get("no_proxy") or ""
        no_proxy_parts = [p.strip() for p in existing_no_proxy.split(",") if p.strip()]
        for local_host in ("127.0.0.1", "localhost"):
            if local_host not in no_proxy_parts:
                no_proxy_parts.append(local_host)
        no_proxy_val = ",".join(no_proxy_parts)
        run_env["NO_PROXY"] = no_proxy_val
        run_env["no_proxy"] = no_proxy_val

        print(f"[e2e] running: {' '.join(pytest_cmd)}")
        result = subprocess.run(pytest_cmd, cwd=str(_E2E_DIR), env=run_env, check=False)
        return int(result.returncode)
    finally:
        for proc in reversed(spawned):
            _terminate_proc(proc)
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
