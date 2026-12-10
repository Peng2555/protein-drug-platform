"""批量疏水改造按表头匹配已有结构。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.common.batch_structures import (
    assert_structure_sequences,
    match_batch_structures,
    materialize_structure_payloads,
    parse_antibody_samples,
)


def _pdb(name: str = "ATOM") -> bytes:
    return f"HEADER    {name}\n".encode() + b"ATOM" * 30


def _write_structure(path: Path, chains: dict[str, str]) -> None:
    import gemmi

    structure = gemmi.Structure()
    model = gemmi.Model("1")
    for chain_id, sequence in chains.items():
        chain = gemmi.Chain(chain_id)
        for index, amino in enumerate(sequence, start=1):
            residue = gemmi.Residue()
            residue.name = gemmi.expand_one_letter(amino, gemmi.ResidueKind.AA)
            residue.seqid = gemmi.SeqId(str(index))
            atom = gemmi.Atom()
            atom.name = "CA"
            atom.element = gemmi.Element("C")
            atom.pos = gemmi.Position(index * 3.8, 0, 0)
            residue.add_atom(atom)
            chain.add_residue(residue)
        model.add_chain(chain)
    structure.add_model(model)
    if path.suffix.lower() == ".pdb":
        structure.write_pdb(str(path))
    else:
        structure.make_mmcif_document().write_file(str(path))


def test_sample_name_groups_heavy_and_light_and_matches_structure_prefix(tmp_path: Path):
    heavy = "Q" * 80
    light = "E" * 80
    samples = parse_antibody_samples(f">RL002_H\n{heavy}\n>RL002_L\n{light}\n>nb1\n{heavy}\n")
    assert samples == [("RL002", {"H": heavy, "L": light}), ("nb1", {"H": heavy})]

    structure = tmp_path / "RL002_relaxed.cif"
    structure.write_bytes(b"placeholder-structure-bytes" + b"ATOM" * 20)
    matched = match_batch_structures(
        ["RL002", "nb1"],
        [("RL002_relaxed.cif", structure)],
    )
    assert matched == {"RL002": structure}


def test_structure_sequence_must_match_fasta(tmp_path: Path):
    heavy = "Q" * 80
    light = "E" * 90
    path = tmp_path / "RL002_model.cif"
    _write_structure(path, {"H": heavy, "L": light})
    assert_structure_sequences("RL002", path, {"H": heavy, "L": light})

    mismatched = tmp_path / "RL002_bad.cif"
    _write_structure(mismatched, {"H": "A" + heavy[1:], "L": light})
    with pytest.raises(HTTPException) as exc:
        assert_structure_sequences("RL002", mismatched, {"H": heavy, "L": light})
    assert exc.value.status_code == 400
    assert "第 1 位" in exc.value.detail


def test_match_is_case_insensitive_and_rejects_unknown_names(tmp_path: Path):
    nb1 = tmp_path / "NB1.pdb"
    nb1.write_bytes(_pdb())
    matched = match_batch_structures(["nb1", "nb2"], [("NB1.pdb", nb1)])
    assert matched == {"nb1": nb1}

    extra = tmp_path / "other.cif"
    extra.write_bytes(_pdb())
    with pytest.raises(HTTPException) as exc:
        match_batch_structures(["nb1"], [("NB1.pdb", nb1), ("other.cif", extra)])
    assert exc.value.status_code == 400
    assert "other.cif" in exc.value.detail


def test_zip_members_match_fasta_headers(tmp_path: Path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("structs/nb1.pdb", _pdb("nb1"))
        archive.writestr("structs/nb2.mmcif", _pdb("nb2"))
        archive.writestr("__MACOSX/._nb1.pdb", b"junk")
        archive.writestr("README.txt", b"ignore me")
    named = materialize_structure_payloads(tmp_path / "out", [("panel.zip", buf.getvalue())])
    matched = match_batch_structures(["nb1", "nb2", "nb3"], named)
    assert set(matched) == {"nb1", "nb2"}
    assert matched["nb1"].read_bytes().startswith(b"HEADER")
    assert matched["nb2"].suffix == ".cif"


def test_batch_job_keeps_uploaded_structure(monkeypatch, tmp_path: Path, sqlite_sessions, active_user):
    from app.modules.hydro_redesign import service as hydro

    monkeypatch.setattr(hydro.settings, "hydro_redesign_out_root", tmp_path / "hydro")
    monkeypatch.setattr(hydro, "dispatch_fold_compute", lambda *_args: SimpleNamespace(id="task"))
    heavy = "Q" * 80
    structure = tmp_path / "nb1.pdb"
    _write_structure(structure, {"H": heavy})
    fasta = f">nb1\n{heavy}\n>nb2\n" + ("A" * 80) + "\n"

    with sqlite_sessions() as db:
        _batch, jobs = hydro.create_and_queue_hydro_redesign_batch(
            db,
            user_id=active_user.id,
            name="with-structure",
            fasta_text=fasta,
            structures={"nb1": structure},
        )
        db.commit()
        by_id = {job.heavy_chain_id: job for job in jobs}
        assert by_id["nb1"].params_json["structure_path"]
        assert Path(by_id["nb1"].params_json["structure_path"]).is_file()
        assert by_id["nb2"].params_json["structure_path"] is None

        paired = tmp_path / "RL002_model.cif"
        heavy = "Q" * 80
        light = "E" * 90
        _write_structure(paired, {"H": heavy, "L": light})
        fasta = f">RL002_H\n{heavy}\n>RL002_L\n{light}\n>RL003_H\n{heavy}\n"
        _batch, paired_jobs = hydro.create_and_queue_hydro_redesign_batch(
            db,
            user_id=active_user.id,
            name="paired",
            fasta_text=fasta,
            structures={"RL002": paired},
        )
        db.commit()
        by_sample = {job.heavy_chain_id: job for job in paired_jobs}
        assert set(by_sample) == {"RL002", "RL003"}
        assert ">L\n" in by_sample["RL002"].fasta_text
        assert by_sample["RL002"].chains_json == {"H": 80, "L": 90}
        assert by_sample["RL003"].params_json["structure_path"] is None
