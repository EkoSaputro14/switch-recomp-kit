"""Host-side Switch NSP/XCI/Update/DLC unpacker powered by nxi::run_import*."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from . import CACHE_DIR, DEFAULT_RUNTIME_DIR

NATIVE_SRC = Path(__file__).resolve().parent / "native" / "nxunpack.cpp"
KEY_NAMES_PROD = ("prod.keys", "keys.txt", "keys.dat")


def find_host_cxx() -> Optional[Path]:
    for name in ("g++", "clang++", "c++"):
        hit = shutil.which(name)
        if hit:
            return Path(hit)
    return None


def ensure_nxunpack(runtime_dir: Path = DEFAULT_RUNTIME_DIR) -> Path:
    imp_dir = runtime_dir / "android" / "wonder" / "importer"
    srcs = [NATIVE_SRC, imp_dir / "nximport.cpp", imp_dir / "nxcrypto.cpp"]
    for s in srcs:
        if not s.is_file():
            raise FileNotFoundError(f"Required unpacker source missing: {s}")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    bin_path = CACHE_DIR / "nxunpack"
    newest_src = max(s.stat().st_mtime for s in srcs)
    if bin_path.is_file() and bin_path.stat().st_mtime >= newest_src:
        return bin_path

    cxx = find_host_cxx()
    if not cxx:
        raise RuntimeError("No host C++ compiler (g++/clang++) found to compile nxunpack")

    tmp_bin = CACHE_DIR / "nxunpack.tmp"
    cmd = [
        str(cxx),
        "-std=c++17",
        "-O2",
        f"-I{imp_dir}",
        *(str(s) for s in srcs),
        "-o",
        str(tmp_bin),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to compile nxunpack:\n{proc.stderr or proc.stdout}")
    tmp_bin.replace(bin_path)
    return bin_path


def resolve_keys_for_inputs(
    files: Sequence[Path],
    keys: Optional[Path] = None,
    title_keys: Optional[Path] = None,
) -> Tuple[Path, Optional[Path]]:
    search_dirs: List[Path] = []
    for f in files:
        d = f if f.is_dir() else f.parent
        if d not in search_dirs:
            search_dirs.append(d)
    search_dirs.append(CACHE_DIR)

    resolved_prod = keys
    if resolved_prod is None:
        for d in search_dirs:
            for kn in KEY_NAMES_PROD:
                cand = d / kn
                if cand.is_file():
                    resolved_prod = cand
                    break
            if resolved_prod is not None:
                break
    if resolved_prod is None or not resolved_prod.is_file():
        raise FileNotFoundError(
            "prod.keys not found: pass --keys <prod.keys> or place prod.keys next to the NSP/XCI"
        )

    resolved_title = title_keys
    if resolved_title is None:
        for d in search_dirs:
            cand = d / "title.keys"
            if cand.is_file():
                resolved_title = cand
                break
    return resolved_prod, resolved_title


def expand_container_inputs(targets: Sequence[Path]) -> List[Path]:
    out: List[Path] = []
    for t in targets:
        if t.is_dir():
            for child in sorted(t.iterdir()):
                if child.is_file() and child.suffix.lower() in (".nsp", ".xci"):
                    out.append(child)
        elif t.is_file():
            out.append(t)
        else:
            raise FileNotFoundError(f"Container not found: {t}")
    if not out:
        raise ValueError("No .nsp or .xci files found in target(s)")
    return out


def unpack_containers(
    targets: Sequence[Path],
    out_dir: Path,
    *,
    mode: str = "exefs",
    keys: Optional[Path] = None,
    title_keys: Optional[Path] = None,
    title_id: Optional[str] = None,
    runtime_dir: Path = DEFAULT_RUNTIME_DIR,
) -> str:
    files = expand_container_inputs(targets)
    prod_keys, opt_title_keys = resolve_keys_for_inputs(files, keys=keys, title_keys=title_keys)
    bin_path = ensure_nxunpack(runtime_dir)

    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [str(bin_path), "--mode", mode, "--out", str(out_dir)]
    if title_id:
        cmd.extend(["--title", title_id])
    cmd.append(str(prod_keys))
    if opt_title_keys and opt_title_keys.is_file():
        cmd.append(str(opt_title_keys))
    cmd.extend(str(f) for f in files)

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(msg or f"nxunpack exited with code {proc.returncode}")
    return proc.stderr.strip()
