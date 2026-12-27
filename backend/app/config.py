"""Runtime settings. Override with VERISHIFT_* environment variables."""
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VERISHIFT_")

    db_path: Path = BACKEND_DIR / "data" / "verishift.db"
    docker_bin: str = "docker"
    cobol_image: str = "verishift-cobol:latest"
    python_image: str = "verishift-python:latest"
    timeout_seconds: float = 10.0
    memory_limit: str = "256m"
    cpu_limit: str = "1"
    pids_limit: int = 64
    work_dir_bytes: int = 32 * 1024 * 1024   # the program's writable /work (memory-backed, counts against memory_limit)
    work_dir_inodes: int = 1024              # files and folders in it
    max_output_bytes: int = 1_000_000
    # v1: limits
    compile_timeout_seconds: float = 60.0
    max_concurrent_containers: int = 2
    container_queue_timeout_seconds: float = 30.0
    max_request_seconds: float = 600.0   # worst-case duration a single /api/execute may take
    # v1.1 hardening: output-file limits (per case)
    max_output_files: int = 16                     # declared output_files per test case
    max_output_files_total_bytes: int = 4_000_000  # aggregate across a case's output files
    kill_timeout_seconds: float = 10.0
    cors_origins: list[str] = ["http://localhost:5173"]
    # v2: access control (app/security.py). Empty token: answer this machine only.
    api_token: str = ""
    allowed_hosts: list[str] = []
    max_body_bytes: int = 16_000_000
    # v2: optional z/OSMF connector (app/projects/zosmf.py)
    zosmf_url: str = ""
    zosmf_user: str = ""
    zosmf_password: SecretStr = SecretStr("")
    zosmf_allowed_datasets: list[str] = []
    zosmf_ca_file: str = ""
    # "zowe": reach the mainframe through the optional Zowe SDK adapter (zowe-adapter/, docs/v2/ZOWE.md)
    mainframe_provider: Literal["zosmf", "zowe"] = "zosmf"
    zowe_adapter_url: str = "http://127.0.0.1:8765"
    zowe_adapter_token: SecretStr = SecretStr("")


settings = Settings()
