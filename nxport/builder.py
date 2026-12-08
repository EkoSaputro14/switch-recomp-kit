"""Toolchain discovery, Hybrid Android APK builder (NCE & Recomp), and static NSO recompiler."""

from __future__ import annotations

import dataclasses
import glob
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import CACHE_DIR, DEFAULT_RUNTIME_DIR


@dataclasses.dataclass
class Toolchain:
    android_sdk: Optional[Path]
    ndk: Optional[Path]
    build_tools: Optional[Path]
    android_jar: Optional[Path]
    java_home: Optional[Path]
    javac: Optional[Path]
    keytool: Optional[Path]
    cmake: Optional[Path]
    ninja: Optional[Path]
    vulkan_sdk: Optional[Path]
    llvm_strip: Optional[Path]
    llvm_mc: Optional[Path]
    adb: Optional[Path]
    dotnet: Optional[Path]
    spirv_harness: Optional[Path]


def _pick_highest_ver(parent: Path, subdir_glob: str = "*") -> Optional[Path]:
    if not parent.is_dir():
        return None
    cands = [Path(p) for p in glob.glob(str(parent / subdir_glob)) if os.path.isdir(p)]
    if not cands:
        return None
    def ver_key(p: Path) -> Tuple[int, ...]:
        nums = [int(x) for x in re.findall(r"\d+", p.name)]
        return tuple(nums) if nums else (0,)
    return sorted(cands, key=ver_key)[-1]


def _find_vulkan_sdk() -> Optional[Path]:
    for cand in (
        os.environ.get("VULKAN_SDK"),
        os.environ.get("NX_VULKAN_SDK"),
        "/tmp/vulkan-headers",
        "/usr",
        "/usr/local",
    ):
        if not cand:
            continue
        p = Path(cand)
        if (p / "include" / "vulkan" / "vulkan.h").is_file() or (p / "Include" / "vulkan" / "vulkan.h").is_file():
            return p
    return None


def discover_toolchain(spirv_harness_override: Optional[Path] = None) -> Toolchain:
    sdk_env = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    android_sdk = Path(sdk_env) if sdk_env else (Path("/opt/android-sdk") if Path("/opt/android-sdk").is_dir() else None)
    if android_sdk is None:
        home_sdk = Path.home() / "Android" / "Sdk"
        if home_sdk.is_dir():
            android_sdk = home_sdk

    ndk_env = os.environ.get("ANDROID_NDK_HOME")
    ndk = Path(ndk_env) if ndk_env else (_pick_highest_ver(android_sdk / "ndk") if android_sdk else None)
    bt = _pick_highest_ver(android_sdk / "build-tools") if android_sdk else None
    plat = _pick_highest_ver(android_sdk / "platforms", "android-*") if android_sdk else None
    android_jar = (plat / "android.jar") if (plat and (plat / "android.jar").is_file()) else None

    jh_env = os.environ.get("JAVA_HOME")
    java_home = Path(jh_env) if jh_env else (Path("/opt/jdk17") if Path("/opt/jdk17").is_dir() else None)
    javac = (java_home / "bin" / "javac") if (java_home and (java_home / "bin" / "javac").is_file()) else (
        Path(shutil.which("javac")) if shutil.which("javac") else None
    )
    keytool = (java_home / "bin" / "keytool") if (java_home and (java_home / "bin" / "keytool").is_file()) else (
        Path(shutil.which("keytool")) if shutil.which("keytool") else None
    )

    llvm_strip = None
    if ndk:
        for host_tag in ("linux-x86_64", "darwin-x86_64", "darwin-arm64"):
            cand = ndk / "toolchains" / "llvm" / "prebuilt" / host_tag / "bin" / "llvm-strip"
            if cand.is_file():
                llvm_strip = cand
                break

    harness: Optional[Path] = None
    for cand in (
        spirv_harness_override,
        Path(os.environ["NXPORT_SPIRV_HARNESS"]) if os.environ.get("NXPORT_SPIRV_HARNESS") else None,
        CACHE_DIR / "libspirvharness.so",
    ):
        if cand and cand.is_file():
            harness = cand
            break

    return Toolchain(
        android_sdk=android_sdk,
        ndk=ndk,
        build_tools=bt,
        android_jar=android_jar,
        java_home=java_home,
        javac=javac,
        keytool=keytool,
        cmake=Path(shutil.which("cmake")) if shutil.which("cmake") else None,
        ninja=Path(shutil.which("ninja")) if shutil.which("ninja") else None,
        vulkan_sdk=_find_vulkan_sdk(),
        llvm_strip=llvm_strip,
        llvm_mc=Path(shutil.which("llvm-mc")) if shutil.which("llvm-mc") else None,
        adb=Path(shutil.which("adb")) if shutil.which("adb") else None,
        dotnet=Path(shutil.which("dotnet")) if shutil.which("dotnet") else None,
        spirv_harness=harness,
    )


def format_env_report(tc: Toolchain, runtime_dir: Path) -> str:
    def line(label: str, val: Optional[Path], note: str = "") -> str:
        status = str(val) if val else f"MISSING {note}".strip()
        mark = "[OK]  " if val else "[MISS]"
        return f"  {mark} {label:16s}: {status}"

    lines = [
        "=== nxport environment check ===",
        line("Runtime Repo", runtime_dir if runtime_dir.is_dir() else None, "(set NXPORT_RUNTIME_DIR)"),
        line("Android SDK", tc.android_sdk),
        line("Android NDK", tc.ndk),
        line("Build Tools", tc.build_tools),
        line("android.jar", tc.android_jar),
        line("javac", tc.javac),
        line("cmake", tc.cmake),
        line("ninja", tc.ninja),
        line("VULKAN_SDK", tc.vulkan_sdk),
        line("llvm-strip", tc.llvm_strip),
        line("llvm-mc", tc.llvm_mc, "(optional, crash disasm)"),
        line("adb", tc.adb),
        line("host C++", Path(shutil.which("g++") or shutil.which("clang++")) if (shutil.which("g++") or shutil.which("clang++")) else None, "(for nxport unpack)"),
        line("nxunpack", (CACHE_DIR / "nxunpack") if (CACHE_DIR / "nxunpack").is_file() else None, "(auto-built on first unpack)"),
        line("dotnet", tc.dotnet, "(optional, CI builds libspirvharness.so)"),
        line("spirvharness", tc.spirv_harness, "(place libspirvharness.so in ~/.cache/nxport/)"),
    ]
    return "\n".join(lines)


def _read_simple_toml(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text("utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def resolve_game_slug(project_dir: Path, requested: Optional[str]) -> Tuple[str, Dict[str, str]]:
    games_dir = project_dir / "games"
    if not games_dir.is_dir():
        raise FileNotFoundError(f"Not a SwitchGamesRecomp project directory (missing games/): {project_dir}")
    slug = requested
    if not slug:
        # Prefer explicit nxport.toml if only one game has it, or single folder under games/
        cands = sorted(p.name for p in games_dir.iterdir() if p.is_dir() and (p / "game.cpp").is_file())
        if len(cands) == 1:
            slug = cands[0]
        else:
            cm = (project_dir / "CMakeLists.txt").read_text("utf-8") if (project_dir / "CMakeLists.txt").is_file() else ""
            m = re.search(r'set\(NX_GAME\s+"([^"]+)"', cm)
            slug = m.group(1) if m and (games_dir / m.group(1)).is_dir() else (cands[0] if cands else None)
    if not slug or not (games_dir / slug / "game.cpp").is_file():
        raise FileNotFoundError(f"Game '{slug}' not found under {games_dir}")
    meta = _read_simple_toml(games_dir / slug / "nxport.toml")
    return slug, meta


def _run(cmd: List[str], cwd: Optional[Path] = None, env: Optional[Dict[str, str]] = None) -> None:
    print(f"+ {' '.join(cmd)}")
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def _ensure_debug_keystore(keystore: Optional[Path], keytool: Optional[Path]) -> Path:
    if keystore is not None:
        return keystore
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    default_ks = CACHE_DIR / "debug.keystore"
    if default_ks.is_file():
        return default_ks
    if not keytool or not keytool.is_file():
        raise RuntimeError("keytool not found to generate debug.keystore")
    _run(
        [
            str(keytool),
            "-genkeypair",
            "-v",
            "-keystore",
            str(default_ks),
            "-storepass",
            "android",
            "-alias",
            "androiddebugkey",
            "-keypass",
            "android",
            "-keyalg",
            "RSA",
            "-keysize",
            "2048",
            "-validity",
            "10000",
            "-dname",
            "CN=Android Debug,O=Android,C=US",
        ]
    )
    return default_ks


def build_android_apk(
    project_dir: Path,
    *,
    game: Optional[str] = None,
    mode: str = "nce",
    release: bool = False,
    install: bool = False,
    spirv_harness: Optional[Path] = None,
    keystore: Optional[Path] = None,
    out_apk: Optional[Path] = None,
    jobs: Optional[int] = None,
) -> Path:
    tc = discover_toolchain(spirv_harness_override=spirv_harness)
    for req_name, req_val in (
        ("Android NDK", tc.ndk),
        ("Build Tools", tc.build_tools),
        ("android.jar", tc.android_jar),
        ("javac", tc.javac),
        ("cmake", tc.cmake),
        ("ninja", tc.ninja),
        ("VULKAN_SDK", tc.vulkan_sdk),
        ("llvm-strip", tc.llvm_strip),
    ):
        if not req_val:
            raise RuntimeError(f"Missing required build tool: {req_name} (run `nxport env`)")

    assert tc.ndk and tc.build_tools and tc.android_jar and tc.javac and tc.cmake and tc.vulkan_sdk and tc.llvm_strip

    slug, _meta = resolve_game_slug(project_dir, game)
    game_dir = project_dir / "games" / slug
    build_dir = project_dir / "private" / f"build-{slug}-{mode}"
    pkg_dir = project_dir / "private" / f"out-apk-{slug}"
    final_apk = out_apk or (project_dir / "private" / f"{slug}-{mode}.apk")
    final_apk.parent.mkdir(parents=True, exist_ok=True)

    n_jobs = str(jobs or os.cpu_count() or 4)
    env = os.environ.copy()
    env["VULKAN_SDK"] = str(tc.vulkan_sdk)
    if tc.java_home:
        env["JAVA_HOME"] = str(tc.java_home)

    toolchain_cmake = tc.ndk / "build" / "cmake" / "android.toolchain.cmake"
    if not (build_dir / "build.ninja").is_file():
        _run(
            [
                str(tc.cmake),
                "-S",
                str(project_dir),
                "-B",
                str(build_dir),
                "-G",
                "Ninja",
                "-DCMAKE_BUILD_TYPE=Release",
                f"-DCMAKE_TOOLCHAIN_FILE={toolchain_cmake}",
                "-DANDROID_ABI=arm64-v8a",
                "-DANDROID_PLATFORM=android-29",
                "-DANDROID_STL=c++_static",
                f"-DNX_GAME={slug}",
                f"-DNX_NCE={'ON' if mode == 'nce' else 'OFF'}",
                f"-DNX_RELEASE={'ON' if release else 'OFF'}",
            ],
            env=env,
        )

    targets = [slug]
    import_jni = game_dir / "import" / f"{slug}_import_jni.cpp"
    if import_jni.is_file():
        targets.append(f"{slug}import")
    targets.extend(["hook_impl", "main_hook", "file_redirect_hook", "gsl_alloc_hook"])
    _run([str(tc.cmake), "--build", str(build_dir), "--target", *targets, f"-j{n_jobs}"], env=env)

    if pkg_dir.exists():
        shutil.rmtree(pkg_dir)
    lib_out = pkg_dir / "lib" / "arm64-v8a"
    (pkg_dir / "classes").mkdir(parents=True, exist_ok=True)
    (pkg_dir / "dex").mkdir(parents=True, exist_ok=True)
    lib_out.mkdir(parents=True, exist_ok=True)

    _run([str(tc.llvm_strip), "--strip-unneeded", "-o", str(lib_out / f"lib{slug}.so"), str(build_dir / f"lib{slug}.so")])
    if import_jni.is_file():
        _run(
            [
                str(tc.llvm_strip),
                "--strip-unneeded",
                "-o",
                str(lib_out / f"lib{slug}import.so"),
                str(build_dir / f"lib{slug}import.so"),
            ]
        )
    if tc.spirv_harness:
        shutil.copy2(tc.spirv_harness, lib_out / "libspirvharness.so")
    else:
        print("[WARN] libspirvharness.so not found; NVN runtime shader translation requires it on device.")

    for hook_name in ("libhook_impl.so", "libmain_hook.so", "libfile_redirect_hook.so", "libgsl_alloc_hook.so"):
        src_h = build_dir / "adrenotools" / "src" / "hook" / hook_name
        if src_h.is_file():
            _run([str(tc.llvm_strip), "--strip-unneeded", "-o", str(lib_out / hook_name), str(src_h)])

    aapt2 = tc.build_tools / "aapt2"
    d8 = tc.build_tools / "d8"
    zipalign = tc.build_tools / "zipalign"
    apksigner = tc.build_tools / "apksigner"

    res_dir = project_dir / "android" / "res"
    manifest = game_dir / "AndroidManifest.xml"
    _run([str(aapt2), "compile", "--dir", str(res_dir), "-o", str(pkg_dir / "res.zip")])
    _run(
        [
            str(aapt2),
            "link",
            "-o",
            str(pkg_dir / "base.apk"),
            "-I",
            str(tc.android_jar),
            "--manifest",
            str(manifest),
            str(pkg_dir / "res.zip"),
        ]
    )

    java_files = sorted(str(p) for p in (game_dir / "java").rglob("*.java"))
    if not java_files:
        raise RuntimeError(f"No Java files found under {game_dir / 'java'}")
    sources_txt = pkg_dir / "sources.txt"
    sources_txt.write_text("\n".join(java_files) + "\n", "utf-8")
    _run(
        [
            str(tc.javac),
            "-encoding",
            "UTF-8",
            "-source",
            "1.8",
            "-target",
            "1.8",
            "-Xlint:-options",
            "-bootclasspath",
            str(tc.android_jar),
            "-d",
            str(pkg_dir / "classes"),
            f"@{sources_txt}",
        ]
    )

    class_files = sorted(str(p) for p in (pkg_dir / "classes").rglob("*.class"))
    classes_txt = pkg_dir / "classes.txt"
    classes_txt.write_text("\n".join(class_files) + "\n", "utf-8")
    _run(
        [
            str(d8),
            "--release",
            "--min-api",
            "29",
            "--lib",
            str(tc.android_jar),
            "--output",
            str(pkg_dir / "dex"),
            f"@{classes_txt}",
        ]
    )

    shutil.copy2(pkg_dir / "dex" / "classes.dex", pkg_dir / "classes.dex")
    _run(["zip", "-q", "-9", "base.apk", "classes.dex"], cwd=pkg_dir)
    _run(["zip", "-q", "-r", "-9", "base.apk", "lib"], cwd=pkg_dir)

    _run([str(zipalign), "-f", "-p", "4", str(pkg_dir / "base.apk"), str(pkg_dir / "aligned.apk")])
    ks_path = _ensure_debug_keystore(keystore, tc.keytool)
    _run(
        [
            str(apksigner),
            "sign",
            "--ks",
            str(ks_path),
            "--ks-pass",
            "pass:android",
            "--key-pass",
            "pass:android",
            "--out",
            str(final_apk),
            str(pkg_dir / "aligned.apk"),
        ]
    )
    _run([str(apksigner), "verify", str(final_apk)])

    if install:
        if not tc.adb:
            raise RuntimeError("adb not found for --install")
        _run([str(tc.adb), "install", "-r", str(final_apk)])

    return final_apk


def run_recomp(
    exefs_dir: Path,
    out_gen_dir: Path,
    *,
    runtime_dir: Path = DEFAULT_RUNTIME_DIR,
    modules: Optional[List[str]] = None,
    base_main: str = "0x4000000000",
    base_sdk: str = "0x4010000000",
) -> Dict[str, str]:
    """Run static AArch64 -> C++ recompilation via `<runtime_dir>/recomp`."""
    if not (runtime_dir / "recomp" / "__main__.py").is_file():
        raise FileNotFoundError(f"Static recompiler package not found under {runtime_dir / 'recomp'}")
    mods = modules or [m for m in ("main", "sdk") if (exefs_dir / m).is_file()]
    if not mods:
        raise FileNotFoundError(f"No main/sdk NSO files found in {exefs_dir}")

    env = os.environ.copy()
    env["PYTHONPATH"] = f"{runtime_dir}:{env['PYTHONPATH']}" if env.get("PYTHONPATH") else str(runtime_dir)

    reports: Dict[str, str] = {}
    base_map = {"main": base_main, "sdk": base_sdk}
    for idx, mod in enumerate(mods):
        nso_file = exefs_dir / mod
        if not nso_file.is_file():
            raise FileNotFoundError(f"Module file not found: {nso_file}")
        mod_out = out_gen_dir / mod
        base_addr = base_map.get(mod, hex(int(base_sdk, 0) + 0x10000000 * idx))
        _run(
            [
                sys.executable,
                "-m",
                "recomp",
                str(nso_file),
                str(mod_out),
                "--name",
                mod,
                "--base",
                base_addr,
            ],
            env=env,
        )
        rpt = mod_out / "report.txt"
        reports[mod] = rpt.read_text("utf-8", "ignore").splitlines()[0] if rpt.is_file() else "done"
    return reports
