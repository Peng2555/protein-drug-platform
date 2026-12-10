"""独立折叠接口：只检查 JSON 和任务记录，不连接 npu-3。"""

from __future__ import annotations

import importlib.util

from fastapi.testclient import TestClient

from app.core.config import ROOT


def _load():
    path = ROOT / "scripts" / "npu_fold_api.py"
    spec = importlib.util.spec_from_file_location("npu_fold_api_under_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_yaml_uses_chain_id_and_sequence(tmp_path) -> None:
    api = _load()
    api.JOBS_ROOT = tmp_path
    body = api.FoldIn(sequences=[api.ChainIn(id="H", sequence="evqlv esgg")])
    text = api.build_yaml(body)
    assert "id: H" in text
    assert "sequence: EVQLVESGG" in text


def test_create_queues_without_calling_npu(tmp_path) -> None:
    api = _load()
    api.JOBS_ROOT = tmp_path
    api.enqueue = lambda job_id: None
    client = TestClient(api.app)
    response = client.post(
        "/v1/fold",
        json={"sequences": [{"id": "H", "sequence": "EVQLVESGG"}]},
    )
    assert response.status_code == 202
    job_id = response.json()["id"]
    status = client.get(f"/v1/fold/{job_id}")
    assert status.status_code == 200
    assert status.json()["status"] == "queued"
    assert (tmp_path / job_id / "input.yaml").is_file()


def test_bad_sequence_is_rejected(tmp_path) -> None:
    api = _load()
    api.JOBS_ROOT = tmp_path
    client = TestClient(api.app)
    response = client.post(
        "/v1/fold",
        json={"sequences": [{"id": "H", "sequence": "EVQLV1ESGG"}]},
    )
    assert response.status_code == 400
