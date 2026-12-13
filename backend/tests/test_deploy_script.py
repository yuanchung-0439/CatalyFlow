"""一行部署指令（repo 根目錄的 catalyflow）在模擬的 Docker 與 Ollama 下的行為。"""

import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "catalyflow"


class FakeOllama(BaseHTTPRequestHandler):
    models: list[str] = []
    pulled: list[str] = []

    def _json(self, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/api/version":
            self._json({"version": "0.0.0"})
        elif self.path == "/api/tags":
            self._json({"models": [{"name": m} for m in self.models]})
        elif self.path == "/api/health":
            self._json({"status": "ok"})
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/pull":
            type(self).pulled.append(body["name"])
            type(self).models.append(body["name"])
            self._json({"status": "success"})
        else:
            self.send_error(404)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def ollama():
    FakeOllama.models = []
    FakeOllama.pulled = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def workdir(tmp_path):
    """複製腳本到暫存資料夾，並放一個只記錄參數的假 docker 指令。"""
    shutil.copy(SCRIPT, tmp_path / "catalyflow")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(f'#!/bin/sh\necho "$@" >> "{tmp_path}/docker.log"\n')
    docker.chmod(0o755)
    return tmp_path


def run_script(workdir: Path, ollama_url: str, command: str) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "PATH": f"{workdir / 'bin'}:/usr/bin:/bin",
        "OLLAMA_URL": ollama_url,
        "CATALYFLOW_HEALTH_URL": f"{ollama_url}/api/health",
    }
    return subprocess.run(
        ["bash", str(workdir / "catalyflow"), command],
        env=env, capture_output=True, text=True, timeout=60,
    )


def test_up_pulls_every_model_when_ollama_has_none(workdir, ollama):
    result = run_script(workdir, ollama, "up")
    assert result.returncode == 0, result.stdout + result.stderr
    assert FakeOllama.pulled == ["breeze2:8b", "qwen3:4b-instruct", "bge-m3"]
    assert "compose up -d --build" in (workdir / "docker.log").read_text()
    assert "CatalyFlow 已啟動：http://localhost:3800" in result.stdout


def test_up_skips_models_already_downloaded(workdir, ollama):
    FakeOllama.models = ["breeze2:8b", "qwen3:4b-instruct", "bge-m3:latest"]
    result = run_script(workdir, ollama, "up")
    assert result.returncode == 0, result.stdout + result.stderr
    assert FakeOllama.pulled == []


def test_up_pulls_the_safety_model_when_only_it_is_missing(workdir, ollama):
    """提示注入檢查與信心評分用 qwen3:4b-instruct，缺少時一樣要自動下載。"""
    FakeOllama.models = ["breeze2:8b", "bge-m3:latest"]
    result = run_script(workdir, ollama, "up")
    assert result.returncode == 0, result.stdout + result.stderr
    assert FakeOllama.pulled == ["qwen3:4b-instruct"]


def test_status_reports_missing_models_with_empty_list(workdir, ollama):
    result = run_script(workdir, ollama, "status")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "缺少模型：breeze2:8b qwen3:4b-instruct bge-m3" in result.stdout


def test_up_stops_without_starting_containers_when_ollama_is_down(workdir):
    result = run_script(workdir, "http://127.0.0.1:9", "up")
    assert result.returncode == 1
    assert "無法連線到 Ollama" in result.stderr
    assert "compose" not in (workdir / "docker.log").read_text()


def test_status_with_every_model_downloaded(workdir, ollama):
    FakeOllama.models = ["breeze2:8b", "qwen3:4b-instruct", "bge-m3:latest"]
    result = run_script(workdir, ollama, "status")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "需要的模型都已下載" in result.stdout
