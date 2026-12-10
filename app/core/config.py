"""Application configuration from environment."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = f"sqlite:///{ROOT / 'data' / 'boltzfold.db'}"
    redis_url: str = "redis://127.0.0.1:6380/0"
    secret_key: str = "dev-secret-change-in-production"
    access_token_expire_minutes: int = 60 * 24 * 7  # 7 days

    boltz2_out_root: Path = ROOT / "outputs"
    boltz_cache: str = "/home/pengpai/data/cache/boltz"
    hf_home: str = "/home/pengpai/data/cache/huggingface"
    torch_home: str = "/home/pengpai/data/cache/torch"
    boltz_bin: str = "/home/pengpai/data/envs/boltz2/bin/boltz"
    dockq_python: str = "/home/pengpai/data/envs/dockq/bin/python"
    esmfold_py: str = "/home/pengpai/data/envs/esmfold2/bin/python"
    esmfold_model: str = "biohub/ESMFold2"

    admin_username: str = "admin"
    admin_password: str = "admin123"

    # 允许自助注册；新用户默认 is_active=False，需管理员审批（scripts/manage_users.py approve）
    allow_registration: bool = True
    registration_requires_approval: bool = True

    max_total_sequence_length: int = 4000
    # 0 = no cap on queued jobs; workers keep pulling until queue empty
    max_jobs_per_user_queued: int = 0
    max_batch_jobs_per_user_queued: int = 0
    max_jobs_per_user_running: int = 0  # legacy alias; 0 = do not block submit
    max_vhh_panel_size: int = 5000
    celery_gpu_count: int = 4
    celery_gpu_queue: str = "gpu"  # MD 等仍走本机 NVIDIA
    celery_gpu_batch_queue: str = "gpu_batch"
    celery_fold_queue: str = "fold"
    celery_fold_batch_queue: str = "fold_batch"
    celery_fold_concurrency: int = 8
    # Redis 未确认消息默认 1 小时后会重新投递。结构预测经常超过 1 小时，
    # 不调长的话同一条任务会每小时再占一张 NPU。worker 真退出时仍靠
    # task_reject_on_worker_lost 立刻回到队列。
    celery_visibility_timeout: int = 60 * 60 * 24
    celery_cpu_queue: str = "cpu"
    celery_cpu_concurrency: int = 2
    boltz_npu_remote: bool = False
    boltz_npu_ssh_host: str = "npu-3"
    boltz_npu_count: int = 8

    md_out_root: Path = ROOT / "md_outputs"
    maturation_out_root: Path = ROOT / "maturation_outputs"
    ras_docking_root: Path = ROOT / "external" / "ras-tricomplex-docking"
    ras_docking_out_root: Path = ROOT / "docking_outputs"
    ras_docking_python: str = "python3"
    vina_bin: str = "vina"
    gnina_bin: str = "gnina"
    obabel_bin: str = "/home/pengpai/data/envs/boltz2/bin/obabel"
    docking_out_root: Path = ROOT / "docking_outputs"
    developability_out_root: Path = ROOT / "developability_outputs"
    design_out_root: Path = ROOT / "design_outputs"
    # ProteinMPNN（默认指向本机 RFantibody 内置脚本与权重）
    proteinmpnn_python: str = "/home/pengpai/projects/RFantibody/.venv/bin/python"
    proteinmpnn_script: Path = Path(
        "/home/pengpai/projects/RFantibody/src/rfantibody/proteinmpnn/model/protein_mpnn_run.py"
    )
    proteinmpnn_weights_dir: Path = Path("/home/pengpai/projects/RFantibody/weights")
    proteinmpnn_model_name: str = "ProteinMPNN_v48_noise_0.2"
    rosetta_eval_out_root: Path = ROOT / "rosetta_eval_outputs"
    affinity_redesign_out_root: Path = ROOT / "affinity_redesign_outputs"
    # 算法包默认用仓库内 workflows/affinity_redesign/；仍可通过环境变量改到外部目录
    antibody_redesign_root: Path = ROOT
    masking_peptide_out_root: Path = ROOT / "masking_peptide_outputs"
    hydro_redesign_out_root: Path = ROOT / "run" / "hydro_redesign_outputs"
    cic_profile_out_root: Path = ROOT / "run" / "cic_profile_outputs"
    tnp_profile_out_root: Path = ROOT / "run" / "tnp_profile_outputs"
    tm_disulfide_out_root: Path = ROOT / "run" / "tm_disulfide_outputs"
    antibody_projects_out_root: Path = ROOT / "run" / "antibody_projects"
    antibody_project_max_upload_mb: int = 200
    tnp_profile_max_batch: int = 100
    hydro_redesign_max_batch: int = 100
    masking_peptide_project_root: Path = Path(
        "/home/pengpai/data/Company_Project/CD98-23110_masking_peptide"
    )
    rfdiffusion_root: Path = Path("/home/pengpai/data/Company_Project/RFdiffusion")
    se3nv_python: str = "/home/pengpai/data/envs/SE3nv/bin/python"
    rosetta_bin_dir: str = ""
    rosetta_nstruct: int = 3
    rosetta_n_jobs: int = 16
    pyrosetta_python: str = "/home/pengpai/data/envs/pyrosetta/bin/python"
    # 亲和力改造 Rosetta：默认本机；开启后走 Slurm 集群
    rosetta_cluster_enabled: bool = False
    rosetta_cluster_host: str = "cluster-cpu"
    rosetta_cluster_workdir: str = "/share/home/bj3212/boltz2_rosetta"
    rosetta_cluster_partition: str = "batch"
    rosetta_cluster_cpus: int = 64
    rosetta_cluster_time: str = "24:00:00"
    rosetta_cluster_conda_env: str = "rosetta-eval"
    rosetta_cluster_fallback_local: bool = True
    esm2_3b_path: Path = Path(
        "/home/pengpai/data/cache/torch/hub/checkpoints/esm2_t36_3B_UR50D.pt"
    )
    maxwell_python: str = "/home/pengpai/miniconda3/envs/maxwell/bin/python"
    maxwell_ckpt: Path = Path(
        "/home/pengpai/data/Company_Project/Venus-MAXWELL/weights/esmif-maxwell.ckpt"
    )
    gmx_bin: str = "/home/pengpai/data/envs/IgGM/bin/gmx"
    gemmi_py: str = "/home/pengpai/data/envs/IgGM/bin/python"
    iggm_py: str = "/home/pengpai/data/envs/IgGM/bin/python"
    iggm_root: str = "/home/pengpai/data/Company_Project/IgGM"
    md_production_ns: float = 1.0
    md_replicas: int = 1
    md_parallel_replicas: bool = True  # run multiple replicas on different GPUs when idle
    max_md_jobs_per_user_running: int = 0

    api_host: str = "0.0.0.0"
    api_port: int = 8765
    api_workers: int = 4

    # Platform observability, database pool, and security controls
    log_level: str = "INFO"
    log_max_bytes: int = 20 * 1024 * 1024  # 20 MB per rotated file
    log_backup_count: int = 5
    log_json: bool = False

    cors_allow_origins: str = ""  # comma-separated whitelist; empty = regex-matched http(s) LAN origins

    db_pool_size: int = 8
    db_max_overflow: int = 12
    db_pool_recycle: int = 1800
    db_pool_timeout: int = 30

    rate_limit_login_max: int = 15
    rate_limit_login_window_seconds: int = 300
    rate_limit_register_max: int = 5
    rate_limit_register_window_seconds: int = 600

    disk_warn_percent: float = 85.0
    disk_critical_percent: float = 92.0
    allow_local_structure_path: bool = False

    # Celery soft/hard time limits (seconds). Soft raises SoftTimeLimitExceeded first.
    celery_soft_time_limit_fold: int = 60 * 60 * 6
    celery_time_limit_fold: int = 60 * 60 * 6 + 300
    celery_soft_time_limit_gpu: int = 60 * 60 * 12
    celery_time_limit_gpu: int = 60 * 60 * 12 + 600
    celery_soft_time_limit_cpu: int = 60 * 60 * 8
    celery_time_limit_cpu: int = 60 * 60 * 8 + 300
    zombie_running_stale_minutes: int = 60

    def cors_origins_list(self) -> list[str]:
        raw = (self.cors_allow_origins or "").strip()
        if not raw:
            return []
        return [item.strip() for item in raw.split(",") if item.strip()]


settings = Settings()


def affinity_redesign_src_dir() -> Path:
    bundled = ROOT / "workflows" / "affinity_redesign" / "src"
    if bundled.is_dir():
        return bundled
    return Path(settings.antibody_redesign_root) / "affinity_redesign" / "src"


def ensure_affinity_redesign_on_path() -> Path | None:
    from algorithm_paths import bootstrap_algorithm_paths

    bootstrap_algorithm_paths()
    src = affinity_redesign_src_dir()
    if not src.is_dir():
        return None
    src_str = str(src)
    if src_str not in sys.path:
        sys.path.insert(0, src_str)
    return src


ensure_affinity_redesign_on_path()

# Ensure output dirs exist
settings.boltz2_out_root.mkdir(parents=True, exist_ok=True)
settings.md_out_root.mkdir(parents=True, exist_ok=True)
settings.maturation_out_root.mkdir(parents=True, exist_ok=True)
settings.ras_docking_out_root.mkdir(parents=True, exist_ok=True)
settings.docking_out_root.mkdir(parents=True, exist_ok=True)
settings.developability_out_root.mkdir(parents=True, exist_ok=True)
settings.design_out_root.mkdir(parents=True, exist_ok=True)
settings.rosetta_eval_out_root.mkdir(parents=True, exist_ok=True)
settings.affinity_redesign_out_root.mkdir(parents=True, exist_ok=True)
settings.masking_peptide_out_root.mkdir(parents=True, exist_ok=True)
settings.hydro_redesign_out_root.mkdir(parents=True, exist_ok=True)
settings.cic_profile_out_root.mkdir(parents=True, exist_ok=True)
settings.tnp_profile_out_root.mkdir(parents=True, exist_ok=True)
settings.tm_disulfide_out_root.mkdir(parents=True, exist_ok=True)
settings.antibody_projects_out_root.mkdir(parents=True, exist_ok=True)
(ROOT / "data").mkdir(parents=True, exist_ok=True)

# Propagate cache env vars for boltz subprocess
os.environ.setdefault("BOLTZ2_OUT_ROOT", str(settings.boltz2_out_root))
os.environ.setdefault("BOLTZ_CACHE", settings.boltz_cache)
os.environ.setdefault("HF_HOME", settings.hf_home)
os.environ.setdefault("TORCH_HOME", settings.torch_home)
os.environ.setdefault("BOLTZ_BIN", settings.boltz_bin)
os.environ["BOLTZ_NPU_REMOTE"] = "1" if settings.boltz_npu_remote else "0"
os.environ.setdefault("BOLTZ_NPU_SSH_HOST", settings.boltz_npu_ssh_host)
os.environ.setdefault("NPU_SSH_HOST", settings.boltz_npu_ssh_host)
os.environ.setdefault("BOLTZ_NPU_COUNT", str(settings.boltz_npu_count))
os.environ.setdefault("DOCKQ_PYTHON", settings.dockq_python)
os.environ.setdefault("ESMFOLD_PY", settings.esmfold_py)
os.environ.setdefault("ESMFOLD_MODEL", settings.esmfold_model)
os.environ.setdefault("GMX_BIN", settings.gmx_bin)
os.environ.setdefault("GEMMI_PY", settings.gemmi_py)
os.environ.setdefault("IGGM_PY", settings.iggm_py)
os.environ.setdefault("IGGM_ROOT", settings.iggm_root)
os.environ.setdefault("MD_OUT_ROOT", str(settings.md_out_root))
os.environ.setdefault("MATURATION_OUT_ROOT", str(settings.maturation_out_root))
os.environ.setdefault("ESM2_3B_PATH", str(settings.esm2_3b_path))
_rosetta_bin = settings.rosetta_bin_dir or os.environ.get("ROSETTA_BIN") or os.environ.get("ROSETTA3") or ""
if _rosetta_bin:
    os.environ.setdefault("ROSETTA_BIN", _rosetta_bin)
if settings.pyrosetta_python:
    os.environ.setdefault("PYROSETTA_PYTHON", settings.pyrosetta_python)
if settings.rosetta_n_jobs:
    os.environ.setdefault("ROSETTA_N_JOBS", str(settings.rosetta_n_jobs))
