"""Switch ExeFS / NSO0 / NPDM inspector and runtime HLE/IPC gap analyzer."""

from __future__ import annotations

import collections
import dataclasses
import os
import re
import struct
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

try:
    import lz4.block as _lz4_block  # type: ignore
except ImportError:
    _lz4_block = None

MODULE_ORDER = ("rtld", "main", "sdk") + tuple(f"subsdk{i}" for i in range(10))
MW_RE = re.compile(rb"SDK MW\+([\x21-\x7e]+?)\+([\x21-\x7e]+)")
NX_HLE_RE = re.compile(r'NX_HLE\(\s*"([^"]+)"')
IPC_SVC_RE = re.compile(r'(?:ServiceRegistrar\s+\w+\s*\(\s*"([^"]+)"|register_service\s*\(\s*"([^"]+)")')

DT_NULL = 0
DT_PLTRELSZ = 2
DT_STRTAB = 5
DT_SYMTAB = 6
DT_RELA = 7
DT_RELASZ = 8
DT_JMPREL = 23


def lz4_block_decompress(src: bytes, expected_size: int) -> bytes:
    """Decompress a raw LZ4 block with stdlib Python (no external deps required)."""
    if _lz4_block is not None:
        return _lz4_block.decompress(src, uncompressed_size=expected_size)
    out = bytearray()
    pos = 0
    n = len(src)
    while pos < n:
        tok = src[pos]
        pos += 1
        lit_len = tok >> 4
        if lit_len == 15:
            while pos < n:
                b = src[pos]
                pos += 1
                lit_len += b
                if b != 255:
                    break
        if lit_len:
            out.extend(src[pos : pos + lit_len])
            pos += lit_len
        if pos >= n:
            break
        offset = src[pos] | (src[pos + 1] << 8)
        pos += 2
        if offset == 0 or offset > len(out):
            raise ValueError(f"Invalid LZ4 match offset {offset} at out={len(out)}")
        match_len = (tok & 0x0F) + 4
        if (tok & 0x0F) == 15:
            while pos < n:
                b = src[pos]
                pos += 1
                match_len += b
                if b != 255:
                    break
        for _ in range(match_len):
            out.append(out[-offset])
    if len(out) != expected_size:
        raise ValueError(f"LZ4 size mismatch: got {len(out)}, expected {expected_size}")
    return bytes(out)


@dataclasses.dataclass
class ModuleInfo:
    name: str
    kind: str  # "nso" or "flat"
    image_size: int
    build_id: str
    imports: Set[str]
    exports: Set[str]
    middleware: List[Tuple[str, str]]
    engine_hints: Set[str]


@dataclasses.dataclass
class NpdmInfo:
    program_id: Optional[int]
    title_name: str
    system_resource_size: int
    main_thread_stack_size: int
    sac_services: List[str]


@dataclasses.dataclass
class RuntimeCaps:
    hle_symbols: Set[str]
    ipc_services: Set[str]


@dataclasses.dataclass
class ProbeReport:
    target: str
    title_id: Optional[str]
    build_id: Optional[str]
    title_name: str
    system_resource_size: int
    engine: str
    ue4_project_prefix: Optional[str]
    romfs_sentinel: Optional[str]
    graphics_apis: List[str]
    middleware: List[Tuple[str, str]]
    modules: List[Dict[str, object]]
    sac_services: List[str]
    ipc_covered: List[str]
    ipc_missing: List[str]
    nx_imports_total: int
    nx_imports_covered: int
    nx_imports_sdk: int
    nx_imports_missing: List[str]
    notes: List[str]


def _parse_mod0_symbols(image: bytes) -> Tuple[Set[str], Set[str]]:
    if len(image) < 16:
        return set(), set()
    mod0_off = struct.unpack_from("<I", image, 4)[0]
    if mod0_off + 28 > len(image) or image[mod0_off : mod0_off + 4] != b"MOD0":
        return set(), set()
    dyn_rel = struct.unpack_from("<i", image, mod0_off + 4)[0]
    dyn_va = mod0_off + dyn_rel
    if dyn_va < 0 or dyn_va + 16 > len(image):
        return set(), set()

    tags: Dict[int, int] = {}
    off = dyn_va
    while off + 16 <= len(image):
        tag, val = struct.unpack_from("<qq", image, off)
        off += 16
        if tag == DT_NULL:
            break
        tags[tag] = val

    strtab = tags.get(DT_STRTAB)
    symtab = tags.get(DT_SYMTAB)
    if strtab is None or symtab is None or symtab >= strtab or strtab >= len(image):
        return set(), set()

    imports: Set[str] = set()
    exports: Set[str] = set()
    cur = symtab
    while cur + 24 <= strtab:
        st_name, _st_info, _st_other, st_shndx, _st_val, _st_sz = struct.unpack_from("<IBBHQQ", image, cur)
        cur += 24
        if st_name == 0 or strtab + st_name >= len(image):
            continue
        end = image.find(b"\x00", strtab + st_name)
        if end < 0:
            continue
        name = image[strtab + st_name : end].decode("utf-8", "ignore")
        if not name:
            continue
        if st_shndx == 0:
            imports.add(name)
        else:
            exports.add(name)
    return imports, exports


def load_module(path: Path) -> ModuleInfo:
    raw = path.read_bytes()
    name = path.stem if path.suffix in (".nso", ".bin") else path.name
    if len(raw) >= 0x100 and raw[:4] == b"NSO0":
        flags = struct.unpack_from("<I", raw, 0x0C)[0]
        build_id = raw[0x40:0x48].hex().upper()
        segs = [
            struct.unpack_from("<III", raw, 0x10),
            struct.unpack_from("<III", raw, 0x20),
            struct.unpack_from("<III", raw, 0x30),
        ]
        comp_sizes = struct.unpack_from("<III", raw, 0x60)
        bss_size = struct.unpack_from("<I", raw, 0x3C)[0]
        total = max((moff + msz for _f, moff, msz in segs), default=0) + bss_size
        image = bytearray(total)
        for i, (foff, moff, msz) in enumerate(segs):
            if msz == 0:
                continue
            if flags & (1 << i):
                csize = comp_sizes[i]
                blob = lz4_block_decompress(raw[foff : foff + csize], msz)
            else:
                blob = raw[foff : foff + msz]
            image[moff : moff + msz] = blob
        kind = "nso"
        flat = bytes(image)
    else:
        kind = "flat"
        build_id = ""
        flat = raw

    imports, exports = _parse_mod0_symbols(flat)
    mw = sorted({(v.decode("ascii", "ignore"), l.decode("ascii", "ignore")) for v, l in MW_RE.findall(flat)})
    hints: Set[str] = set()
    for needle, tag in (
        (b"FEngineLoop", "ue4"),
        (b"r.ScreenPercentage", "ue4"),
        (b"UnrealEngine", "ue4"),
        (b"RED/Content/", "red_ue4"),
        (b"UREDScreenPercentageManager", "arcsys_screen_pct"),
        (b"il2cpp_", "unity"),
        (b"UnityPlayer", "unity"),
        (b"libil2cpp", "unity"),
        (b"cri_ware", "criware"),
        (b"nn::aoc::CountAddOnContent", "aoc"),
        (b"CountAddOnContent", "aoc"),
    ):
        if needle in flat:
            hints.add(tag)
    if any(s.startswith("nvn") for s in imports):
        hints.add("nvn")
    if any(re.match(r"vk[A-Z]", s) for s in imports):
        hints.add("vulkan")
    if any(re.match(r"(egl|gl)[A-Z]", s) for s in imports):
        hints.add("opengl")

    return ModuleInfo(
        name=name,
        kind=kind,
        image_size=len(flat),
        build_id=build_id,
        imports=imports,
        exports=exports,
        middleware=mw,
        engine_hints=hints,
    )


def parse_npdm(path: Path) -> NpdmInfo:
    raw = path.read_bytes()
    sys_res = 0
    stack_sz = 0
    title = ""
    meta = raw.find(b"META")
    if meta >= 0 and meta + 0x30 <= len(raw):
        sys_res = struct.unpack_from("<I", raw, meta + 0x14)[0]
        stack_sz = struct.unpack_from("<I", raw, meta + 0x1C)[0]
        title_raw = raw[meta + 0x20 : meta + 0x30].split(b"\x00", 1)[0]
        title = title_raw.decode("utf-8", "ignore").strip()

    pid: Optional[int] = None
    sac_services: List[str] = []
    aci = raw.find(b"ACI0")
    if aci >= 0 and aci + 0x40 <= len(raw):
        pid = struct.unpack_from("<Q", raw, aci + 0x10)[0]
        sac_off, sac_sz = struct.unpack_from("<II", raw, aci + 0x28)
        sac_start = aci + sac_off
        sac_end = min(len(raw), sac_start + sac_sz)
        pos = sac_start
        seen: Set[str] = set()
        while pos < sac_end:
            ctrl = raw[pos]
            pos += 1
            slen = (ctrl & 0x7F) + 1
            if pos + slen > sac_end:
                break
            is_server = bool(ctrl & 0x80)
            sname = raw[pos : pos + slen].decode("ascii", "ignore")
            pos += slen
            if not is_server and sname and all(32 < ord(c) < 127 for c in sname) and sname not in seen:
                seen.add(sname)
                sac_services.append(sname)

    return NpdmInfo(
        program_id=pid,
        title_name=title,
        system_resource_size=sys_res,
        main_thread_stack_size=stack_sz,
        sac_services=sorted(sac_services),
    )


def scan_runtime_capabilities(runtime_dir: Path) -> RuntimeCaps:
    hle: Set[str] = set()
    svcs: Set[str] = set()
    src_dir = runtime_dir / "runtime" / "src"
    if not src_dir.is_dir():
        return RuntimeCaps(hle, svcs)
    for root, _dirs, files in os.walk(src_dir):
        for fn in files:
            if not fn.endswith((".cpp", ".h", ".c")):
                continue
            text = (Path(root) / fn).read_text("utf-8", "ignore")
            hle.update(NX_HLE_RE.findall(text))
            for m in IPC_SVC_RE.findall(text):
                svc = m[0] or m[1]
                if svc:
                    svcs.add(svc)
    return RuntimeCaps(hle, svcs)


def _symbol_group(sym: str) -> str:
    if sym.startswith("_ZN2nn"):
        m = re.match(r"_ZN2nn(\d+)", sym)
        if m:
            n = int(m.group(1))
            return "nn::" + sym[len(m.group(0)) : len(m.group(0)) + n]
        return "nn"
    if sym.startswith("_ZN2nv"):
        return "nv::"
    if sym.startswith("nvn"):
        return "nvn"
    if re.match(r"vk[A-Z]", sym):
        return "vulkan"
    if re.match(r"(egl|gl)[A-Z]", sym):
        return "opengl"
    if sym.startswith("_Z"):
        return "c++"
    return "libc"


def _detect_romfs_info(romfs_dir: Optional[Path], engine_hints: Set[str]) -> Tuple[Optional[str], Optional[str]]:
    if romfs_dir and romfs_dir.is_dir():
        paks = list(romfs_dir.glob("*/Content/Paks/pakchunk0-Switch.pak"))
        if paks:
            rel = paks[0].relative_to(romfs_dir).as_posix()
            proj = rel.split("/", 1)[0]
            return proj, rel
        paks_any = list(romfs_dir.rglob("*.pak"))
        if paks_any:
            rel = paks_any[0].relative_to(romfs_dir).as_posix()
            proj = rel.split("/", 1)[0]
            return proj, rel
        if (romfs_dir / "Data" / "global-metadata.dat").is_file():
            return None, "Data/global-metadata.dat"
        if (romfs_dir / "Data" / "boot.config").is_file():
            return None, "Data/boot.config"
    if "red_ue4" in engine_hints:
        return "RED", "RED/Content/Paks/pakchunk0-Switch.pak"
    return None, None


def probe_target(target: Path, runtime_dir: Path, romfs_dir: Optional[Path] = None) -> ProbeReport:
    mod_paths: List[Path] = []
    npdm_path: Optional[Path] = None
    if target.is_dir():
        for entry in sorted(target.iterdir()):
            if entry.name == "main.npdm" and entry.is_file():
                npdm_path = entry
            elif entry.is_file() and (entry.stem in MODULE_ORDER or entry.name in MODULE_ORDER):
                mod_paths.append(entry)
    elif target.is_file():
        mod_paths.append(target)
        cand = target.parent / "main.npdm"
        if cand.is_file():
            npdm_path = cand
    else:
        raise FileNotFoundError(f"Target not found: {target}")

    mod_paths.sort(
        key=lambda p: MODULE_ORDER.index(p.stem if p.stem in MODULE_ORDER else p.name)
        if (p.stem in MODULE_ORDER or p.name in MODULE_ORDER)
        else 99
    )

    npdm = parse_npdm(npdm_path) if npdm_path else None
    loaded = [load_module(p) for p in mod_paths]
    if not loaded:
        raise ValueError(f"No NSO/BIN modules found in {target}")

    all_hints: Set[str] = set()
    all_mw: Set[Tuple[str, str]] = set()
    sdk_exports: Set[str] = set()
    game_imports: Set[str] = set()

    for m in loaded:
        all_hints.update(m.engine_hints)
        all_mw.update(m.middleware)
        if m.name in ("sdk", "subsdk0", "subsdk1", "subsdk2", "subsdk3"):
            sdk_exports.update(m.exports)
        if not m.name.startswith(("rtld", "sdk")):
            game_imports.update(m.imports)

    if not game_imports:
        game_imports.update(*(m.imports for m in loaded))

    ue4_proj, romfs_sentinel = _detect_romfs_info(romfs_dir, all_hints)

    if "ue4" in all_hints or "red_ue4" in all_hints or (romfs_sentinel and romfs_sentinel.endswith(".pak")):
        engine = "ue4"
    elif "unity" in all_hints or (romfs_sentinel and "global-metadata.dat" in romfs_sentinel):
        engine = "unity"
    else:
        engine = "generic"

    gfx: List[str] = []
    if "nvn" in all_hints:
        gfx.append("NVN")
    if "vulkan" in all_hints:
        gfx.append("Vulkan")
    if "opengl" in all_hints:
        gfx.append("OpenGL")

    caps = scan_runtime_capabilities(runtime_dir)

    nx_imports = {
        s
        for s in game_imports
        if _symbol_group(s) in ("nn", "nv::", "nvn", "vulkan", "opengl") or _symbol_group(s).startswith("nn::")
    }
    nx_covered = {s for s in nx_imports if s in caps.hle_symbols}
    nx_sdk = {s for s in nx_imports if s not in nx_covered and s in sdk_exports}
    nx_missing = sorted(s for s in nx_imports if s not in nx_covered and s not in nx_sdk)

    sac = npdm.sac_services if npdm else []
    ipc_cov = [s for s in sac if s in caps.ipc_services]
    ipc_mis = [s for s in sac if s not in caps.ipc_services]

    main_mod = next((m for m in loaded if m.name == "main"), loaded[0])
    tid_str = f"{npdm.program_id:016X}" if (npdm and npdm.program_id is not None) else None

    notes: List[str] = []
    if "arcsys_screen_pct" in all_hints:
        notes.append("Contains UREDScreenPercentageManager: check dynamic resolution clamp overrides in game.cpp.")
    if "subsdk" in " ".join(m.name for m in loaded):
        notes.append("Multi-module ExeFS (subsdk present): ensure runtime loads all subsdk* modules cleanly.")
    if "aoc" in all_hints:
        notes.append("Uses nn::aoc AddOnContent: generated Launcher includes built-in DLC (.nsp) importer.")
    if "OpenGL" in gfx and "NVN" not in gfx and "Vulkan" not in gfx:
        notes.append("OpenGL graphics detected: SwitchGamesRecomp runtime primarily targets NVN/Vulkan.")

    return ProbeReport(
        target=str(target),
        title_id=tid_str,
        build_id=main_mod.build_id or None,
        title_name=npdm.title_name if npdm else "",
        system_resource_size=npdm.system_resource_size if npdm else 0,
        engine=engine,
        ue4_project_prefix=ue4_proj,
        romfs_sentinel=romfs_sentinel,
        graphics_apis=gfx,
        middleware=sorted(all_mw),
        modules=[
            {
                "name": m.name,
                "kind": m.kind,
                "size": m.image_size,
                "build_id": m.build_id,
                "imports": len(m.imports),
                "exports": len(m.exports),
            }
            for m in loaded
        ],
        sac_services=sac,
        ipc_covered=ipc_cov,
        ipc_missing=ipc_mis,
        nx_imports_total=len(nx_imports),
        nx_imports_covered=len(nx_covered),
        nx_imports_sdk=len(nx_sdk),
        nx_imports_missing=nx_missing,
        notes=notes,
    )


def format_probe_report(r: ProbeReport) -> str:
    lines: List[str] = []
    lines.append(f"=== nxport probe: {r.target} ===")
    lines.append(f"Title ID      : {r.title_id or 'unknown'}")
    lines.append(f"Build ID      : {r.build_id or 'unknown'}")
    if r.title_name:
        lines.append(f"NPDM Name     : {r.title_name}")
    lines.append(f"SysResSize    : {r.system_resource_size:#x}")
    lines.append(f"Engine        : {r.engine}" + (f" (project: {r.ue4_project_prefix})" if r.ue4_project_prefix else ""))
    if r.romfs_sentinel:
        lines.append(f"RomFS Sentinel: {r.romfs_sentinel}")
    lines.append(f"Graphics API  : {', '.join(r.graphics_apis) or 'none detected'}")

    lines.append("\nModules:")
    for m in r.modules:
        lines.append(
            f"  {str(m['name']):10s} {str(m['kind']):5s} size={int(m['size']):#10x} "
            f"imports={int(m['imports']):5d} exports={int(m['exports']):5d} "
            f"bid={m['build_id'] or '-'}"
        )

    if r.middleware:
        lines.append("\nSDK / Middleware:")
        for vendor, lib in r.middleware[:25]:
            lines.append(f"  {vendor:14s} {lib}")
        if len(r.middleware) > 25:
            lines.append(f"  ... (+{len(r.middleware) - 25} more)")

    if r.sac_services:
        lines.append(f"\nIPC Services (main.npdm SAC): {len(r.ipc_covered)}/{len(r.sac_services)} implemented in runtime")
        if r.ipc_missing:
            lines.append(f"  Missing/stubbed ({len(r.ipc_missing)}): {', '.join(r.ipc_missing)}")

    lines.append(
        f"\nSwitch API Symbols ({r.nx_imports_total} imported by game): "
        f"{r.nx_imports_covered} runtime NX_HLE hooks, "
        f"{r.nx_imports_sdk} resolved by sdk/subsdk, "
        f"{len(r.nx_imports_missing)} unresolved"
    )
    if r.nx_imports_missing:
        by_ns = collections.Counter(_symbol_group(s) for s in r.nx_imports_missing)
        lines.append("  Unresolved breakdown: " + ", ".join(f"{ns}={cnt}" for ns, cnt in by_ns.most_common()))
        for s in r.nx_imports_missing[:30]:
            lines.append(f"    - {s}")
        if len(r.nx_imports_missing) > 30:
            lines.append(f"    ... (+{len(r.nx_imports_missing) - 30} more)")

    if r.notes:
        lines.append("\nNotes:")
        for n in r.notes:
            lines.append(f"  * {n}")

    return "\n".join(lines)
