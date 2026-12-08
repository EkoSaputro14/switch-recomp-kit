"""Scaffold new Switch-to-Android/PC ports into a standalone repo or multi-game workspace."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Dict, Optional

from . import TEMPLATES_DIR
from .nso_inspect import probe_target
from .unpack import unpack_containers

CORE_COPY_DIRS = ("android", "docs", "recomp", "runtime", "tests", "third_party", "tools")
CORE_COPY_FILES = ("CMakeLists.txt", "LICENSE", "THIRD_PARTY_NOTICES.md", ".gitignore", "dev.ps1")


def _render(tpl_name: str, subs: Dict[str, str]) -> str:
    text = (TEMPLATES_DIR / tpl_name).read_text("utf-8")
    for k, v in subs.items():
        text = text.replace(k, v)
    return text


def _pkg_mangle(pkg: str) -> str:
    return pkg.replace("_", "_1").replace(".", "_")


def _patch_cmake_lists(cmake_path: Path, default_slug: Optional[str] = None) -> None:
    text = cmake_path.read_text("utf-8")
    if default_slug:
        text = re.sub(
            r'set\(NX_GAME\s+"[^"]+"\s+CACHE STRING',
            f'set(NX_GAME "{default_slug}" CACHE STRING',
            text,
            count=1,
        )
    old_block = (
        'if(ANDROID AND NX_GAME STREQUAL "dnfduel")\n'
        '    add_library(dnfduelimport SHARED games/dnfduel/import/dnfduel_import_jni.cpp\n'
        '        "${NX_IMPORTER_DIR}/nximport.cpp" "${NX_IMPORTER_DIR}/nxcrypto.cpp")\n'
        '    target_include_directories(dnfduelimport PRIVATE "${NX_IMPORTER_DIR}" games/dnfduel/import)\n'
        '    target_compile_options(dnfduelimport PRIVATE -O2 -fvisibility=hidden -march=armv8-a+crypto)\n'
        '    target_link_libraries(dnfduelimport PRIVATE log dl)\n'
        '    target_link_options(dnfduelimport PRIVATE -Wl,-z,max-page-size=16384)\n'
        'endif()'
    )
    generic_block = (
        'set(NX_GAME_IMPORT_JNI "${NX_GAME_DIR}/import/${NX_GAME}_import_jni.cpp")\n'
        'if(ANDROID AND EXISTS "${NX_GAME_IMPORT_JNI}")\n'
        '    add_library(${NX_GAME}import SHARED "${NX_GAME_IMPORT_JNI}"\n'
        '        "${NX_IMPORTER_DIR}/nximport.cpp" "${NX_IMPORTER_DIR}/nxcrypto.cpp")\n'
        '    target_include_directories(${NX_GAME}import PRIVATE "${NX_IMPORTER_DIR}" "${NX_GAME_DIR}/import")\n'
        '    target_compile_options(${NX_GAME}import PRIVATE -O2 -fvisibility=hidden -march=armv8-a+crypto)\n'
        '    target_link_libraries(${NX_GAME}import PRIVATE log dl)\n'
        '    target_link_options(${NX_GAME}import PRIVATE -Wl,-z,max-page-size=16384)\n'
        'endif()'
    )
    if old_block in text:
        text = text.replace(old_block, generic_block, 1)
    cmake_path.write_text(text, "utf-8")


def _rewrite_java_sources(
    src_java_dir: Path,
    dst_java_dir: Path,
    slug: str,
    title: str,
    package: str,
    build_id: str,
    romfs_sentinel: str,
) -> None:
    if dst_java_dir.exists():
        shutil.rmtree(dst_java_dir)
    dst_java_dir.mkdir(parents=True, exist_ok=True)

    for src in sorted(src_java_dir.glob("*.java")):
        text = src.read_text("utf-8")
        text = text.replace("io.github.dnfduelrecomp", package)
        text = text.replace("dnfduel_import_jni.cpp", f"{slug}_import_jni.cpp")
        text = text.replace("libdnfduel.so", f"lib{slug}.so")
        text = text.replace("dnfduelimport", f"{slug}import")
        text = text.replace("dnfduel-log.txt", f"{slug}-log.txt")
        text = text.replace('"dnfduel:V"', f'"{slug}:V"')
        text = text.replace('"dnfduel"', f'"{slug}"')
        text = text.replace("DNFDuel-saves-", f"{slug}-saves-")
        text = text.replace("dnfduel", slug)
        text = text.replace("7E3B875A3F823346", build_id or "")

        if romfs_sentinel:
            text = text.replace("RED/Content/Paks/pakchunk0-Switch.pak", romfs_sentinel)
        else:
            text = text.replace(
                'if (!new File(romfs, "RED/Content/Paks/pakchunk0-Switch.pak").canRead())\n'
                '            missing.add("extract/romfs/RED/Content/Paks/pakchunk0-Switch.pak");',
                'if (!romfs.isDirectory() || romfs.list() == null || romfs.list().length == 0)\n'
                '            missing.add("extract/romfs");',
            )
            text = text.replace(
                'if (out[1] == null && new File(dir, "RED/Content/Paks/pakchunk0-Switch.pak").isFile()) out[1] = dir;',
                'if (out[1] == null && dir.getName().equalsIgnoreCase("romfs") && dir.list() != null && dir.list().length > 0) out[1] = dir;',
            )
            text = text.replace(
                'File romfsPak = new File(romfsDir, "RED/Content/Paks/pakchunk0-Switch.pak");\n'
                '        File mainFile = new File(exefsDir, "main");\n'
                '        File spirvTsv = new File(data, "spirv/results.tsv");\n'
                '        if (!spirvTsv.canRead() && romfsPak.canRead() && mainFile.canRead()) {',
                'boolean romfsReady = romfsDir.isDirectory() && romfsDir.list() != null && romfsDir.list().length > 0;\n'
                '        File mainFile = new File(exefsDir, "main");\n'
                '        File spirvTsv = new File(data, "spirv/results.tsv");\n'
                '        if (!spirvTsv.canRead() && romfsReady && mainFile.canRead()) {',
            )
            text = text.replace("romfs (RED/Content/Paks/pakchunk0-Switch.pak)", "romfs")

        text = text.replace("DNF Duel", title)
        (dst_java_dir / src.name).write_text(text, "utf-8")


def _ignore_copy(_src: str, names: list[str]) -> set[str]:
    return {n for n in names if n in ("__pycache__", ".git", ".pytest_cache")}


def scaffold_game(
    *,
    slug: str,
    title: str,
    runtime_dir: Path,
    output_dir: Optional[Path] = None,
    workspace_dir: Optional[Path] = None,
    exefs_dir: Optional[Path] = None,
    romfs_dir: Optional[Path] = None,
    keys_path: Optional[Path] = None,
    title_keys_path: Optional[Path] = None,
    package: Optional[str] = None,
    engine: str = "auto",
    title_id: Optional[str] = None,
    build_id: Optional[str] = None,
    sys_res_size: Optional[int] = None,
    romfs_sentinel: Optional[str] = None,
    ue4_project_prefix: Optional[str] = None,
) -> Path:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", slug):
        raise ValueError(f"Invalid slug '{slug}': must match [a-z][a-z0-9_]*")
    if bool(output_dir) == bool(workspace_dir):
        raise ValueError("Specify exactly one of output_dir or workspace_dir")

    probe = None
    if exefs_dir is not None:
        needs_unpack = (exefs_dir.is_file() and exefs_dir.suffix.lower() in (".nsp", ".xci")) or (
            exefs_dir.is_dir()
            and not (exefs_dir / "main").is_file()
            and any(c.suffix.lower() in (".nsp", ".xci") for c in exefs_dir.iterdir() if c.is_file())
        )
        if needs_unpack:
            with tempfile.TemporaryDirectory(prefix="nxport_new_") as td:
                unpack_containers(
                    [exefs_dir],
                    Path(td),
                    mode="exefs",
                    keys=keys_path,
                    title_keys=title_keys_path,
                    runtime_dir=runtime_dir,
                )
                probe = probe_target(Path(td) / "exefs", runtime_dir, romfs_dir=romfs_dir)
        else:
            probe = probe_target(exefs_dir, runtime_dir, romfs_dir=romfs_dir)

    resolved_tid = (title_id or (probe.title_id if probe else None) or "0100000000010000").upper().removeprefix("0X")
    resolved_bid = (build_id if build_id is not None else (probe.build_id if probe else "") or "").upper()
    resolved_sysres = sys_res_size if sys_res_size is not None else (probe.system_resource_size if probe else 0)
    resolved_engine = (probe.engine if probe else "generic") if engine == "auto" else engine
    resolved_gfx = ", ".join(probe.graphics_apis) if (probe and probe.graphics_apis) else "NVN"
    resolved_ue4_proj = ue4_project_prefix or (probe.ue4_project_prefix if probe else None) or "Game"
    resolved_sentinel = (
        romfs_sentinel
        if romfs_sentinel is not None
        else (probe.romfs_sentinel if probe and probe.romfs_sentinel else "")
    )
    resolved_pkg = package or f"io.github.{slug}recomp"

    root = output_dir if output_dir is not None else workspace_dir
    assert root is not None

    if output_dir is not None:
        if output_dir.exists() and any(output_dir.iterdir()):
            raise FileExistsError(f"Output directory is not empty: {output_dir}")
        output_dir.mkdir(parents=True, exist_ok=True)
        for d in CORE_COPY_DIRS:
            src_d = runtime_dir / d
            if src_d.is_dir():
                shutil.copytree(src_d, output_dir / d, ignore=_ignore_copy)
        for fn in CORE_COPY_FILES:
            src_f = runtime_dir / fn
            if src_f.is_file():
                shutil.copy2(src_f, output_dir / fn)
        _patch_cmake_lists(output_dir / "CMakeLists.txt", default_slug=slug)
    else:
        cmake_p = root / "CMakeLists.txt"
        if cmake_p.is_file():
            _patch_cmake_lists(cmake_p, default_slug=None)

    game_dir = root / "games" / slug
    if game_dir.exists():
        raise FileExistsError(f"Game directory already exists: {game_dir}")

    subs = {
        "__SLUG__": slug,
        "__TITLE__": title,
        "__PACKAGE__": resolved_pkg,
        "__PKG_MANGLED__": _pkg_mangle(resolved_pkg),
        "__TITLE_ID_HEX__": resolved_tid,
        "__PROGRAM_ID_LIT__": f"0x{resolved_tid}ull",
        "__BUILD_ID_RAW__": resolved_bid,
        "__BUILD_ID_DISPLAY__": resolved_bid or "ANY",
        "__MAIN_BUILD_ID_EXPR__": f'"{resolved_bid}"' if resolved_bid else "nullptr",
        "__SYS_RES_SIZE__": f"{resolved_sysres:#x}",
        "__ENGINE__": resolved_engine,
        "__GRAPHICS_API__": resolved_gfx,
        "__ROMFS_SENTINEL__": resolved_sentinel,
        "__UE4_PROJ_LOWER__": resolved_ue4_proj.lower(),
    }

    (game_dir / "import").mkdir(parents=True, exist_ok=True)
    game_tpl = "game_ue4.cpp.tpl" if resolved_engine == "ue4" else "game_generic.cpp.tpl"
    (game_dir / "game.cpp").write_text(_render(game_tpl, subs), "utf-8")
    (game_dir / "AndroidManifest.xml").write_text(_render("AndroidManifest.xml.tpl", subs), "utf-8")
    (game_dir / "import" / f"{slug}_import_jni.cpp").write_text(_render("import_jni.cpp.tpl", subs), "utf-8")
    (game_dir / "nxport.toml").write_text(_render("nxport.toml.tpl", subs), "utf-8")

    src_java = runtime_dir / "games" / "dnfduel" / "java" / "io" / "github" / "dnfduelrecomp"
    if not src_java.is_dir():
        raise FileNotFoundError(f"Upstream Java launcher template not found at {src_java}")
    dst_java = game_dir / "java" / Path(*resolved_pkg.split("."))
    _rewrite_java_sources(
        src_java,
        dst_java,
        slug=slug,
        title=title,
        package=resolved_pkg,
        build_id=resolved_bid,
        romfs_sentinel=resolved_sentinel,
    )

    wf_dir = root / ".github" / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    (wf_dir / f"build-{slug}.yml").write_text(_render("workflow_android.yml.tpl", subs), "utf-8")

    if output_dir is not None:
        (output_dir / "README.md").write_text(
            f"# {title} — Android / Recomp Port\n\n"
            f"Generated by `nxport` (`switch-recomp-kit`).\n\n"
            f"- **Title ID**: `{resolved_tid}`\n"
            f"- **Build ID**: `{resolved_bid or 'ANY'}`\n"
            f"- **Engine**: `{resolved_engine}` (`{resolved_gfx}`)\n\n"
            f"## Build APK Locally\n```bash\n"
            f"nxport build . --install\n"
            f"```\n",
            "utf-8",
        )

    return game_dir
