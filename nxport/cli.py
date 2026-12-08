"""CLI entrypoint for switch-recomp-kit (`nxport`)."""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

from . import DEFAULT_RUNTIME_DIR, __version__
from .builder import build_android_apk, discover_toolchain, format_env_report, run_recomp
from .doctor import run_doctor
from .nso_inspect import format_probe_report, probe_target
from .scaffold import scaffold_game
from .unpack import unpack_containers


def _runtime_from_args(val: Optional[str]) -> Path:
    if val:
        return Path(val).expanduser().resolve()
    env_val = os.environ.get("NXPORT_RUNTIME_DIR")
    if env_val:
        return Path(env_val).expanduser().resolve()
    return DEFAULT_RUNTIME_DIR


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="nxport",
        description="Switch-to-Android/PC porting & recompilation toolkit (Hybrid NCE + Static Recomp)",
    )
    p.add_argument("--version", action="version", version=f"nxport {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    # env
    pe = sub.add_parser("env", help="Check local Android SDK/NDK, JDK, Vulkan, and runtime readiness")
    pe.add_argument("--runtime", help="Path to upstream runtime repo")

    # probe
    pp = sub.add_parser("probe", help="Inspect NSO0/flat binary, main.npdm, or NSP/XCI and analyze HLE/IPC gaps")
    pp.add_argument("target", help="Path to exefs dir, main NSO/bin file, or .nsp/.xci file")
    pp.add_argument("--romfs", help="Optional extracted romfs directory to detect engine sentinel/project name")
    pp.add_argument("--keys", help="Path to prod.keys (auto-detected next to NSP/XCI if omitted)")
    pp.add_argument("--title-keys", help="Optional path to title.keys")
    pp.add_argument("--runtime", help="Path to runtime repo (for NX_HLE & IPC service coverage check)")
    pp.add_argument("--json", dest="json_out", help="Write structured JSON report to file")

    # unpack
    pu = sub.add_parser("unpack", help="Decrypt and extract Switch .nsp/.xci/Update/DLC using prod.keys")
    pu.add_argument("targets", nargs="+", help="One or more .nsp/.xci files or folders")
    pu.add_argument("--out", required=True, help="Destination output directory")
    pu.add_argument("--mode", choices=("exefs", "update", "dlc", "full"), default="exefs")
    pu.add_argument("--keys", help="Path to prod.keys (auto-detected next to NSP/XCI if omitted)")
    pu.add_argument("--title-keys", help="Optional path to title.keys")
    pu.add_argument("--title", help="Optional hex Title ID filter (e.g. 0100380017D3E000)")
    pu.add_argument("--runtime", help="Path to runtime repo containing nximport")

    # new
    pn = sub.add_parser("new", help="Scaffold a new game port (standalone repo or workspace)")
    pn.add_argument("slug", help="Lowercase CMake/target identifier (e.g. mygame)")
    pn.add_argument("--title", required=True, help="Display name & Android /sdcard/<Title> data folder")
    pn.add_argument("--exefs", help="Extracted exefs dir or .nsp/.xci file (auto-detects Title/Build ID/Engine)")
    pn.add_argument("--romfs", help="Extracted romfs directory (auto-detects sentinel path / UE4 project)")
    pn.add_argument("--keys", help="Path to prod.keys when --exefs points to an .nsp/.xci")
    pn.add_argument("--title-keys", help="Optional title.keys when --exefs points to an .nsp/.xci")
    pn.add_argument("--output", help="Create a standalone port repo at this directory")
    pn.add_argument("--workspace", help="Add games/<slug> inside an existing SwitchGamesRecomp workspace")
    pn.add_argument("--package", help="Android application package (default: io.github.<slug>recomp)")
    pn.add_argument("--engine", choices=("auto", "ue4", "unity", "generic"), default="auto")
    pn.add_argument("--title-id", help="Hex Title ID override (e.g. 0100380017D3E000)")
    pn.add_argument("--build-id", help="16-char Build ID override (empty string for any version)")
    pn.add_argument("--romfs-sentinel", help="Relative file inside romfs to verify extraction readiness")
    pn.add_argument("--runtime", help="Path to core SwitchGamesRecomp runtime repo")

    # build
    pb = sub.add_parser("build", help="Build and sign Android APK (NCE or Static Recomp)")
    pb.add_argument("project_dir", nargs="?", default=".", help="Port repository directory (default: .)")
    pb.add_argument("--game", help="Game slug under games/ (auto-detected if single)")
    pb.add_argument("--mode", choices=("nce", "recomp"), default="nce")
    pb.add_argument("--release", action="store_true", help="Define NX_RELEASE (disable nx.log and file triggers)")
    pb.add_argument("--install", action="store_true", help="Run adb install -r after signing APK")
    pb.add_argument("--spirv-harness", help="Override path to libspirvharness.so")
    pb.add_argument("--keystore", help="Override keystore path for apksigner")
    pb.add_argument("--out", help="Output APK file path")
    pb.add_argument("-j", "--jobs", type=int, help="Parallel build jobs")

    # recomp
    pr = sub.add_parser("recomp", help="Run AArch64 -> C++ static recompiler on ExeFS NSOs")
    pr.add_argument("exefs_dir", help="Directory containing main / sdk NSO files")
    pr.add_argument("out_gen_dir", help="Destination output directory (e.g. private/<slug>/gen)")
    pr.add_argument("--modules", help="Comma-separated modules to recompile (default: auto main,sdk)")
    pr.add_argument("--base-main", default="0x4000000000")
    pr.add_argument("--base-sdk", default="0x4010000000")
    pr.add_argument("--runtime", help="Path to runtime repo containing recomp/")

    # doctor
    pd = sub.add_parser("doctor", help="Diagnose ADB device or offline nx.log (IPC, crashes, FPS, trace_draws)")
    pd.add_argument("project_dir", nargs="?", help="Optional port repo to infer package & data_dir")
    pd.add_argument("--game", help="Game slug under games/")
    pd.add_argument("--package", help="Android package name (if outside project_dir)")
    pd.add_argument("--data-dir", help="/sdcard/<data_dir> folder name")
    pd.add_argument("--log", help="Analyze an offline nx.log file instead of pulling via ADB")
    pd.add_argument("--launch", action="store_true", help="Force-stop, clear logcat, and start NativeActivity")
    pd.add_argument("--trace-draws", action="store_true", help="Trigger 1-frame draw-call trace dump before pulling log")
    pd.add_argument("--screenshot", help="Capture device screencap to local PNG path")
    pd.add_argument("--main-bin", help="Decompressed flat main.bin for automatic crash PC disassembly")
    pd.add_argument("--wait", type=float, default=10.0, help="Seconds to wait after --launch (default: 10)")
    pd.add_argument("--verbose", action="store_true", help="Include UE4 config probe missing files")

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.cmd == "env":
            tc = discover_toolchain()
            print(format_env_report(tc, _runtime_from_args(args.runtime)))
            return 0

        if args.cmd == "probe":
            rt = _runtime_from_args(args.runtime)
            target_p = Path(args.target).expanduser().resolve()
            romfs_p = Path(args.romfs).expanduser().resolve() if args.romfs else None
            keys_p = Path(args.keys).expanduser().resolve() if args.keys else None
            tkeys_p = Path(args.title_keys).expanduser().resolve() if args.title_keys else None

            needs_unpack = (target_p.is_file() and target_p.suffix.lower() in (".nsp", ".xci")) or (
                target_p.is_dir()
                and not (target_p / "main").is_file()
                and any(c.suffix.lower() in (".nsp", ".xci") for c in target_p.iterdir() if c.is_file())
            )
            if needs_unpack:
                with tempfile.TemporaryDirectory(prefix="nxport_probe_") as td:
                    log_out = unpack_containers(
                        [target_p], Path(td), mode="exefs", keys=keys_p, title_keys=tkeys_p, runtime_dir=rt
                    )
                    if log_out:
                        print(log_out)
                    rep = probe_target(Path(td) / "exefs", rt, romfs_dir=romfs_p)
                    rep.target = str(target_p)
            else:
                rep = probe_target(target_p, rt, romfs_dir=romfs_p)
            print(format_probe_report(rep))
            if args.json_out:
                out_p = Path(args.json_out).expanduser().resolve()
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(dataclasses.asdict(rep), indent=2), "utf-8")
                print(f"\nJSON written: {out_p}")
            return 0

        if args.cmd == "unpack":
            rt = _runtime_from_args(args.runtime)
            log_out = unpack_containers(
                [Path(t).expanduser().resolve() for t in args.targets],
                Path(args.out).expanduser().resolve(),
                mode=args.mode,
                keys=Path(args.keys).expanduser().resolve() if args.keys else None,
                title_keys=Path(args.title_keys).expanduser().resolve() if args.title_keys else None,
                title_id=args.title,
                runtime_dir=rt,
            )
            if log_out:
                print(log_out)
            print(f"[OK] Unpacked ({args.mode}) -> {Path(args.out).expanduser().resolve()}")
            return 0

        if args.cmd == "new":
            rt = _runtime_from_args(args.runtime)
            if not args.output and not args.workspace:
                parser.error("`nxport new` requires either --output <dir> or --workspace <dir>")
            out_d = scaffold_game(
                slug=args.slug,
                title=args.title,
                runtime_dir=rt,
                output_dir=Path(args.output).expanduser().resolve() if args.output else None,
                workspace_dir=Path(args.workspace).expanduser().resolve() if args.workspace else None,
                exefs_dir=Path(args.exefs).expanduser().resolve() if args.exefs else None,
                romfs_dir=Path(args.romfs).expanduser().resolve() if args.romfs else None,
                keys_path=Path(args.keys).expanduser().resolve() if args.keys else None,
                title_keys_path=Path(args.title_keys).expanduser().resolve() if args.title_keys else None,
                package=args.package,
                engine=args.engine,
                title_id=args.title_id,
                build_id=args.build_id,
                romfs_sentinel=args.romfs_sentinel,
            )
            print(f"[OK] Scaffolded '{args.slug}' at {out_d}")
            return 0

        if args.cmd == "build":
            apk = build_android_apk(
                Path(args.project_dir).expanduser().resolve(),
                game=args.game,
                mode=args.mode,
                release=args.release,
                install=args.install,
                spirv_harness=Path(args.spirv_harness).expanduser().resolve() if args.spirv_harness else None,
                keystore=Path(args.keystore).expanduser().resolve() if args.keystore else None,
                out_apk=Path(args.out).expanduser().resolve() if args.out else None,
                jobs=args.jobs,
            )
            print(f"\n[OK] Built verified APK: {apk}")
            return 0

        if args.cmd == "recomp":
            rt = _runtime_from_args(args.runtime)
            mods = [m.strip() for m in args.modules.split(",") if m.strip()] if args.modules else None
            res = run_recomp(
                Path(args.exefs_dir).expanduser().resolve(),
                Path(args.out_gen_dir).expanduser().resolve(),
                runtime_dir=rt,
                modules=mods,
                base_main=args.base_main,
                base_sdk=args.base_sdk,
            )
            for mod, summary in res.items():
                print(f"[OK] {mod}: {summary}")
            return 0

        if args.cmd == "doctor":
            out = run_doctor(
                project_dir=Path(args.project_dir).expanduser().resolve() if args.project_dir else None,
                game=args.game,
                package=args.package,
                data_dir=args.data_dir,
                log_path=Path(args.log).expanduser().resolve() if args.log else None,
                launch=args.launch,
                trace_draws=args.trace_draws,
                screenshot=Path(args.screenshot).expanduser().resolve() if args.screenshot else None,
                main_bin=Path(args.main_bin).expanduser().resolve() if args.main_bin else None,
                wait_sec=args.wait,
                verbose=args.verbose,
            )
            print(out)
            return 0

    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 1
