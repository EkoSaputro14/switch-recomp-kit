"""Automated ADB & nx.log runtime diagnostic analyzer (IPC gaps, crashes, NVN perf, draw traces)."""

from __future__ import annotations

import collections
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .builder import discover_toolchain, resolve_game_slug

RE_IPC_UNIMPL = re.compile(r"ipc:\s+(\S+)\s+cmd\s+(\d+)\s+not implemented")
RE_IPC_NOSVC = re.compile(r"no implementation for service '([^']+)'")
RE_MOUNT = re.compile(r"fs:\s+mounted\s+(.+)")
RE_BUILD = re.compile(r"^\S+:\s+main build\s+\S+\s+.*", re.MULTILINE)
RE_OPEN_NOTFOUND = re.compile(r"fs:\s+OpenFile\(([^)]+)\)\s+not found")
RE_FPS = re.compile(
    r"nvn/vk:\s+per frame over \d+:\s+([\d.]+)\s+fps,\s+[\d.]+\s+submits,\s+replay\s+([\d.]+)\s+ms,\s+"
    r"submit \(encode\)\s+([\d.]+)\s+ms,\s+fence wait\s+([\d.]+)\s+ms,\s+other\s+[\d.]+\s+ms,\s+present\s+([\d.]+)\s+ms"
)
RE_AUDIO = re.compile(r"audio:\s+mix out:.*?(\d+)\s+dropped,\s+(\d+)\s+underruns")
RE_TD_TGT = re.compile(r"^td:.*\btgt\s+(\d+x\d+)", re.MULTILINE)
RE_TD_VP = re.compile(r"^td:.*\bvp\s+(\d+\s+\d+\s+\d+\s+\d+)", re.MULTILINE)
RE_CRASH = re.compile(r"(SIGSEGV|SIGILL|SIGABRT|SIGBUS|AbortImpl|VK_ERROR_\w+|abort|fatal)", re.IGNORECASE)
RE_MAIN_OFF = re.compile(r"\bmain\+0x([0-9a-fA-F]+)\b")

UE4_NOISE_PATTERNS = (
    "/Engine/Config/",
    "/Platforms/Switch/Config/",
    "/Plugins/",
    "/Saved/Config/",
    "Shippable",
    "NotForLicensees",
    "NoRedist",
)


def _infer_project_info(project_dir: Path, game: Optional[str]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    slug, meta = resolve_game_slug(project_dir, game)
    pkg = meta.get("package")
    data_dir = meta.get("data_dir")
    if not pkg or not data_dir:
        manifest = project_dir / "games" / slug / "AndroidManifest.xml"
        if manifest.is_file():
            m = re.search(r'package="([^"]+)"', manifest.read_text("utf-8", "ignore"))
            if m:
                pkg = pkg or m.group(1)
        launcher_files = list((project_dir / "games" / slug / "java").rglob("Launcher.java"))
        if launcher_files:
            lt = launcher_files[0].read_text("utf-8", "ignore")
            dm = re.search(r'static final String DATA\s*=\s*"([^"]+)"', lt)
            if dm:
                data_dir = data_dir or dm.group(1)
    return slug, pkg, data_dir


def _disasm_around(main_bin: Path, off: int, radius: int = 5) -> List[str]:
    tc = discover_toolchain()
    if not tc.llvm_mc or not main_bin.is_file():
        return []
    start = max(0, off - radius * 4)
    end = off + (radius + 1) * 4
    blob = main_bin.read_bytes()[start:end]
    if not blob:
        return []
    hex_in = " ".join(f"0x{b:02x}" for b in blob)
    proc = subprocess.run(
        [str(tc.llvm_mc), "--disassemble", "--triple=aarch64"],
        input=hex_in.encode(),
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    insns = [l.strip() for l in proc.stdout.decode("utf-8", "ignore").splitlines() if l.strip() and not l.strip().startswith(".")]
    out: List[str] = []
    for idx, line in enumerate(insns):
        pc = start + idx * 4
        marker = " <--" if pc == off else ""
        out.append(f"    main+0x{pc:x}: {line}{marker}")
    return out


def analyze_log_text(
    nx_log: str,
    *,
    logcat: str = "",
    main_bin: Optional[Path] = None,
    verbose: bool = False,
) -> str:
    lines_out: List[str] = ["=== nxport doctor report ==="]

    build_m = RE_BUILD.search(nx_log)
    if build_m:
        lines_out.append(f"Build        : {build_m.group(0).strip()}")

    mounts = sorted(set(RE_MOUNT.findall(nx_log)))
    if mounts:
        lines_out.append(f"Mounts ({len(mounts)}):")
        for m in mounts[:12]:
            lines_out.append(f"  - {m}")

    nosvc = collections.Counter(RE_IPC_NOSVC.findall(nx_log))
    unimpl = collections.Counter(RE_IPC_UNIMPL.findall(nx_log))
    if nosvc or unimpl:
        lines_out.append("\nIPC Gaps:")
        for svc, cnt in nosvc.most_common():
            lines_out.append(f"  [NO_SVC] {svc} ({cnt}x)")
        for (svc, cmd), cnt in unimpl.most_common(15):
            lines_out.append(f"  [STUB]   {svc} cmd {cmd} ({cnt}x)")

    fps_rows = RE_FPS.findall(nx_log)
    if fps_rows:
        fps_v = [float(r[0]) for r in fps_rows]
        rep_v = [float(r[1]) for r in fps_rows]
        sub_v = [float(r[2]) for r in fps_rows]
        fnc_v = [float(r[3]) for r in fps_rows]
        prs_v = [float(r[4]) for r in fps_rows]
        lines_out.append(f"\nPerformance ({len(fps_rows)} samples of 60 frames):")
        lines_out.append(f"  FPS       : avg {sum(fps_v)/len(fps_v):.1f} | min {min(fps_v):.1f} | max {max(fps_v):.1f}")
        lines_out.append(
            f"  Timings   : replay {sum(rep_v)/len(rep_v):.2f} ms | submit {sum(sub_v)/len(sub_v):.2f} ms | "
            f"fence_wait {sum(fnc_v)/len(fnc_v):.2f} ms | present {sum(prs_v)/len(prs_v):.2f} ms"
        )

    aud_rows = RE_AUDIO.findall(nx_log)
    if aud_rows:
        drops = sum(int(r[0]) for r in aud_rows)
        underruns = sum(int(r[1]) for r in aud_rows)
        lines_out.append(f"  Audio     : dropped={drops}, underruns={underruns} ({len(aud_rows)} reports)")

    tgts = collections.Counter(RE_TD_TGT.findall(nx_log))
    vps = collections.Counter(RE_TD_VP.findall(nx_log))
    if tgts or vps:
        lines_out.append("\nDraw Trace (resolution audit):")
        if tgts:
            lines_out.append("  Targets   : " + ", ".join(f"{k} ({v}x)" for k, v in tgts.most_common(10)))
            low_res = [k for k in tgts if int(k.split("x")[1]) <= 360 and int(k.split("x")[0]) >= 320]
            if low_res:
                lines_out.append(f"  [WARN] Low-res scene render targets detected: {', '.join(low_res)}")
        if vps:
            lines_out.append("  Viewports : " + ", ".join(f"{k} ({v}x)" for k, v in vps.most_common(8)))

    missing_files = collections.Counter(RE_OPEN_NOTFOUND.findall(nx_log))
    if not verbose:
        filtered = collections.Counter(
            {k: v for k, v in missing_files.items() if not any(p in k for p in UE4_NOISE_PATTERNS)}
        )
    else:
        filtered = missing_files
    if filtered:
        lines_out.append(f"\nMissing File Opens (top {min(15, len(filtered))} of {len(filtered)}):")
        for p, cnt in filtered.most_common(15):
            lines_out.append(f"  {cnt:4d}x {p}")

    combined = nx_log + ("\n--- logcat ---\n" + logcat if logcat else "")
    crash_lines = [l.strip() for l in combined.splitlines() if RE_CRASH.search(l)]
    if crash_lines:
        lines_out.append(f"\nErrors / Crash Indicators ({len(crash_lines)}):")
        seen_off: set[int] = set()
        for cl in crash_lines[-20:]:
            lines_out.append(f"  ! {cl}")
            if main_bin:
                for m in RE_MAIN_OFF.finditer(cl):
                    off = int(m.group(1), 16)
                    if off not in seen_off:
                        seen_off.add(off)
                        dis = _disasm_around(main_bin, off)
                        if dis:
                            lines_out.extend(dis)
    else:
        lines_out.append("\nErrors / Crash Indicators: none detected")

    return "\n".join(lines_out)


def run_doctor(
    *,
    project_dir: Optional[Path] = None,
    game: Optional[str] = None,
    package: Optional[str] = None,
    data_dir: Optional[str] = None,
    log_path: Optional[Path] = None,
    launch: bool = False,
    trace_draws: bool = False,
    screenshot: Optional[Path] = None,
    main_bin: Optional[Path] = None,
    wait_sec: float = 10.0,
    verbose: bool = False,
) -> str:
    if log_path is not None:
        return analyze_log_text(log_path.read_text("utf-8", "ignore"), main_bin=main_bin, verbose=verbose)

    slug = game
    inferred_pkg = package
    inferred_data = data_dir
    if project_dir is not None and project_dir.is_dir():
        s, p, d = _infer_project_info(project_dir, game)
        slug = slug or s
        inferred_pkg = inferred_pkg or p
        inferred_data = inferred_data or d

    if not inferred_data:
        raise ValueError("Specify --data-dir or pass <project_dir> with nxport.toml / Launcher.java")

    tc = discover_toolchain()
    if not tc.adb:
        raise RuntimeError("adb not found (use --log <path> for offline analysis)")

    if launch:
        if not inferred_pkg:
            raise ValueError("--launch requires --package or a valid <project_dir>")
        subprocess.run([str(tc.adb), "shell", "am", "force-stop", inferred_pkg], check=False)
        subprocess.run([str(tc.adb), "shell", "logcat", "-c"], check=False)
        subprocess.run(
            [str(tc.adb), "shell", "am", "start", "-n", f"{inferred_pkg}/android.app.NativeActivity"],
            check=True,
        )
        time.sleep(wait_sec)

    if trace_draws:
        subprocess.run(
            [str(tc.adb), "shell", f'echo 1 > "/sdcard/{inferred_data}/trace_draws"'],
            check=False,
        )
        time.sleep(1.5)

    if screenshot is not None:
        remote_png = "/data/local/tmp/nxport_doctor_cap.png"
        subprocess.run([str(tc.adb), "shell", "screencap", "-p", remote_png], check=True)
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([str(tc.adb), "pull", remote_png, str(screenshot)], check=True)
        subprocess.run([str(tc.adb), "shell", "rm", "-f", remote_png], check=False)

    with tempfile.TemporaryDirectory() as td:
        local_nx = Path(td) / "nx.log"
        res = subprocess.run(
            [str(tc.adb), "pull", f"/sdcard/{inferred_data}/nx.log", str(local_nx)],
            capture_output=True,
            text=True,
        )
        nx_text = local_nx.read_text("utf-8", "ignore") if res.returncode == 0 and local_nx.is_file() else ""

    lc_tags = ["DEBUG:V", "AndroidRuntime:E", "nximport:V"]
    if slug:
        lc_tags.insert(0, f"{slug}:V")
    lc_proc = subprocess.run(
        [str(tc.adb), "shell", "logcat", "-d", "-t", "500", "-s", *lc_tags],
        capture_output=True,
        text=True,
        check=False,
    )
    return analyze_log_text(nx_text, logcat=lc_proc.stdout, main_bin=main_bin, verbose=verbose)
