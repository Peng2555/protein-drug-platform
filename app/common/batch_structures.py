"""Match uploaded structures to batch antibody sample names."""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

from fastapi import HTTPException

STRUCTURE_SUFFIXES = (".mmcif", ".pdb", ".cif")
_MAX_STRUCTURE_BYTES = 80 * 1024 * 1024
_MAX_ZIP_MEMBERS = 120
_MAX_ZIP_BYTES = 400 * 1024 * 1024
_NON_AA = re.compile(r"[^A-Za-z]")
_THREE_TO_ONE = {
    "ALA": "A",
    "ARG": "R",
    "ASN": "N",
    "ASP": "D",
    "CYS": "C",
    "GLN": "Q",
    "GLU": "E",
    "GLY": "G",
    "HIS": "H",
    "ILE": "I",
    "LEU": "L",
    "LYS": "K",
    "MET": "M",
    "MSE": "M",
    "PHE": "F",
    "PRO": "P",
    "SER": "S",
    "THR": "T",
    "TRP": "W",
    "TYR": "Y",
    "VAL": "V",
}


def structure_record_key(filename: str) -> str | None:
    """Sample id: the filename field before the first underscore.

    ``RL002_relaxed.cif`` and ``RL002.cif`` both belong to sample ``RL002``.
    """
    name = Path(filename).name
    if not name or name.startswith(".") or name.startswith("._"):
        return None
    lower = name.lower()
    stem = ""
    for suffix in STRUCTURE_SUFFIXES:
        if lower.endswith(suffix):
            stem = name[: -len(suffix)].strip()
            break
    if not stem:
        return None
    sample = stem.split("_", 1)[0].strip()
    return sample or None


def match_batch_structures(
    record_ids: list[str],
    named_files: list[tuple[str, Path]],
) -> dict[str, Path]:
    """Pair structure files to antibody sample ids.

    The sample id is the filename field before the first underscore. Matching is
    exact, then case-insensitive. Samples without a file are left out and should
    be folded. A file that matches no sample is an error.
    """
    if not named_files:
        return {}
    by_key: dict[str, list[tuple[str, Path]]] = {}
    for name, path in named_files:
        key = structure_record_key(name)
        if key is None:
            raise HTTPException(400, f"结构需为 .pdb / .cif / .mmcif：{Path(name).name}")
        by_key.setdefault(key, []).append((name, path))

    assigned: dict[str, Path] = {}
    used: set[str] = set()
    for record_id in record_ids:
        hits = by_key.get(record_id)
        matched_key = record_id if hits else None
        if hits is None:
            folded = [key for key in by_key if key.lower() == record_id.lower() and key not in used]
            if len(folded) > 1:
                raise HTTPException(400, f"结构文件名重复，无法对应 {record_id}")
            if len(folded) == 1:
                matched_key = folded[0]
                hits = by_key[matched_key]
        if not hits or matched_key is None:
            continue
        if len(hits) != 1:
            raise HTTPException(400, f"结构文件名重复，无法对应 {record_id}")
        assigned[record_id] = hits[0][1]
        used.add(matched_key)

    unused = [key for key in by_key if key not in used]
    if unused:
        names = ", ".join(Path(by_key[key][0][0]).name for key in unused[:8])
        raise HTTPException(
            400,
            "这些结构文件对不上 FASTA 样本名："
            f"{names}。样本名是文件名第一个 _ 之前的部分，需与表头 >样本名_H / >样本名_L 一致，"
            "例如 >RL002_H 对应 RL002_model.cif。",
        )
    return assigned


def materialize_structure_payloads(
    dest_dir: Path,
    payloads: list[tuple[str, bytes]],
) -> list[tuple[str, Path]]:
    """Write uploaded structure files or zip members into dest_dir."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    named: list[tuple[str, Path]] = []
    seen: set[str] = set()

    def store(original_name: str, content: bytes) -> None:
        base = Path(original_name).name
        key = structure_record_key(base)
        if key is None:
            raise HTTPException(400, f"结构需为 .pdb / .cif / .mmcif：{base}")
        if len(content) < 80:
            raise HTTPException(400, f"结构文件太小或为空：{base}")
        if len(content) > _MAX_STRUCTURE_BYTES:
            raise HTTPException(400, f"结构文件过大：{base}")
        token = key.lower()
        if token in seen:
            raise HTTPException(
                400,
                f"同一样本有多个结构文件：{key}。文件名第一个 _ 之前是样本名，每个样本只保留一个结构。",
            )
        seen.add(token)
        suffix = ".cif" if base.lower().endswith(".mmcif") else Path(base).suffix.lower()
        dest_name = f"{key}{suffix}"
        path = dest_dir / dest_name
        path.write_bytes(content)
        named.append((dest_name, path))

    for filename, content in payloads:
        base = Path(filename).name
        if base.lower().endswith(".zip"):
            named_before = len(named)
            _store_zip(base, content, store)
            if len(named) == named_before:
                raise HTTPException(400, f"zip 里没有 .pdb / .cif / .mmcif：{base}")
            continue
        store(base, content)
    return named


def _store_zip(zip_name: str, content: bytes, store) -> None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as exc:
        raise HTTPException(400, f"无法读取 zip：{zip_name}") from exc
    total = 0
    stored = 0
    for info in archive.infolist():
        if info.is_dir():
            continue
        member = info.filename.replace("\\", "/")
        if member.startswith("__MACOSX/") or "/__MACOSX/" in f"/{member}":
            continue
        base = Path(member).name
        if structure_record_key(base) is None:
            continue
        stored += 1
        if stored > _MAX_ZIP_MEMBERS:
            raise HTTPException(400, f"zip 内结构文件超过 {_MAX_ZIP_MEMBERS} 个")
        total += info.file_size
        if total > _MAX_ZIP_BYTES:
            raise HTTPException(400, "结构压缩包过大")
        store(base, archive.read(info))


def parse_antibody_samples(
    fasta_text: str,
    *,
    min_length: int = 70,
) -> list[tuple[str, dict[str, str]]]:
    """Group a batch FASTA into antibodies.

    ``>RL002_H`` / ``>RL002_L`` are the heavy and light chains of sample ``RL002``.
    A header without ``_`` is one heavy chain, and the whole header is the sample id.
    """
    text = (fasta_text or "").replace("\r", "").strip()
    if not text:
        raise HTTPException(400, "FASTA 无效：未解析到任何链")
    if ">" not in text:
        sequence = _NON_AA.sub("", text).upper()
        if len(sequence) < min_length:
            raise HTTPException(400, "FASTA 序列过短，需要完整可变区")
        return [("H", {"H": sequence})]

    records: list[tuple[str, str]] = []
    current = ""
    buffer: list[str] = []
    for line in text.split("\n"):
        value = line.strip()
        if not value:
            continue
        if value.startswith(">"):
            if buffer and current:
                sequence = _NON_AA.sub("", "".join(buffer)).upper()
                if sequence:
                    records.append((current, sequence))
            current = value[1:].split()[0]
            buffer = []
        else:
            buffer.append(value)
    if buffer and current:
        sequence = _NON_AA.sub("", "".join(buffer)).upper()
        if sequence:
            records.append((current, sequence))
    if not records:
        raise HTTPException(400, "FASTA 无效：未解析到任何链")

    samples: list[tuple[str, dict[str, str]]] = []
    index: dict[str, int] = {}
    too_short: list[str] = []
    for header, sequence in records:
        if "_" in header:
            sample, chain_field = header.split("_", 1)
            chain = chain_field.split("_", 1)[0].upper()
            if chain not in {"H", "L"}:
                raise HTTPException(400, f"链标记需为 H 或 L：>{header}")
        else:
            sample, chain = header, "H"
        sample = sample.strip()
        if not sample:
            raise HTTPException(400, f"样本名为空：>{header}")
        if len(sequence) < min_length:
            too_short.append(f"{sample}_{chain}")
            continue
        slot = index.get(sample.lower())
        if slot is None:
            index[sample.lower()] = len(samples)
            samples.append((sample, {}))
            slot = index[sample.lower()]
        chains = samples[slot][1]
        if chain in chains:
            raise HTTPException(400, f"样本 {samples[slot][0]} 的 {chain} 链重复")
        chains[chain] = sequence
    if too_short:
        raise HTTPException(400, "序列过短（需完整可变区）：" + ", ".join(too_short[:8]))
    missing_heavy = [sample_id for sample_id, chains in samples if "H" not in chains]
    if missing_heavy:
        raise HTTPException(400, "这些样本缺少重链 H：" + ", ".join(missing_heavy[:8]))
    return samples


def fasta_for_chains(chains: dict[str, str]) -> str:
    parts = [f">{chain}\n{chains[chain]}\n" for chain in ("H", "L") if chain in chains]
    return "".join(parts)


def assert_structure_sequences(sample_id: str, structure_path: Path, chains: dict[str, str]) -> None:
    """Reject a structure whose polymer sequences differ from the FASTA chains."""
    found = _structure_chain_sequences(structure_path)
    filename = structure_path.name
    if not found:
        raise HTTPException(400, f"样本 {sample_id} 的结构 {filename} 里没有蛋白链")
    problems: list[str] = []
    for chain_id, expected in chains.items():
        actual = found.get(chain_id)
        if actual is None:
            owners = [name for name, seq in found.items() if seq == expected]
            if not owners:
                available = ", ".join(f"{name}({len(seq)} aa)" for name, seq in found.items())
                problems.append(f"{chain_id} 链在结构中没有同名链，也没有相同序列（结构链 {available}）")
            continue
        if actual != expected:
            problems.append(_sequence_mismatch(chain_id, expected, actual))
    if problems:
        raise HTTPException(400, f"样本 {sample_id} 与 {filename} 序列不一致：" + "；".join(problems))


def _sequence_mismatch(chain_id: str, expected: str, actual: str) -> str:
    if len(expected) != len(actual):
        return f"{chain_id} 链长度不一致（FASTA {len(expected)}，结构 {len(actual)}）"
    for index, (left, right) in enumerate(zip(expected, actual), start=1):
        if left != right:
            return f"{chain_id} 链第 {index} 位不一致（FASTA {left}，结构 {right}）"
    return f"{chain_id} 链序列不一致"


def _structure_chain_sequences(path: Path) -> dict[str, str]:
    import gemmi

    try:
        structure = gemmi.read_structure(str(path))
    except Exception as exc:
        raise HTTPException(400, f"无法读取结构 {path.name}：{exc}") from exc
    if len(structure) == 0:
        return {}
    sequences: dict[str, str] = {}
    for chain in structure[0]:
        letters: list[str] = []
        seen: set[tuple[int, str]] = set()
        for residue in chain:
            key = (int(residue.seqid.num), str(residue.seqid.icode).strip())
            if key in seen:
                continue
            amino = _THREE_TO_ONE.get(residue.name.upper())
            if amino is None:
                continue
            seen.add(key)
            letters.append(amino)
        if letters:
            sequences[chain.name] = "".join(letters)
    return sequences
