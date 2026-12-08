# switch-recomp-kit (`nxport`)

> [!NOTE]
> Zero-dependency Python 3.10+ CLI toolkit to accelerate porting **Nintendo Switch (AArch64)** games to **Android (NCE / ARM64)** and **PC / Static Recompilation**, built around the [`dnfduel-android` / SwitchGamesRecomp](https://github.com/EkoSaputro14/dnfduel-android) runtime.
>
> **Legal Notice**: Contains **no Nintendo Switch games, copyrighted binaries, or console decryption keys**. You must provide your own game dumps and `prod.keys` (`title.keys` if required).

---

## Command Reference (`nxport`)

| Command | Purpose |
|---|---|
| `nxport env` | Checks readiness of Android SDK, NDK, Build Tools, JDK, Vulkan headers, CMake/Ninja, host C++ compiler, `nxunpack`, `libspirvharness.so`, `.NET`, and `adb`. |
| `nxport probe <target>` | Analyzes `exefs/`, `NSO0` binaries, or `.nsp`/`.xci` containers (decrypting ExeFS with `prod.keys`): detects Title ID, Build ID, Engine (`ue4`, `unity`, `generic`), GPU API (`NVN` / OpenGL), and audits `NX_HLE` & IPC service coverage against the runtime. |
| `nxport unpack <files>` | Decrypts and extracts `.nsp`/`.xci`/Update/DLC natively from PC (`--mode exefs`, `--mode update` BKTR overlay + Base dependency diagnostics, `--mode dlc`, or `--mode full`). |
| `nxport new <slug>` | Scaffolds a complete standalone (`--output`) or multi-game (`--workspace`) port project (`game.cpp` UE4/Generic POSIX bridge, Android `Launcher.java` + DLC/Mods/Graphics UI, JNI Importer, `AndroidManifest.xml`, generic `CMakeLists.txt`, and GitHub Actions workflow). |
| `nxport build <dir>` | Hybrid APK builder (`--mode nce` default or `--mode recomp`), compiling native libraries, Java/DEX, signing with keystore, and `--install` via ADB. |
| `nxport recomp <exefs> <out>` | Runs the static AArch64 → C++ recompiler (`recomp/`) on `main` & `sdk` and writes coverage `report.txt`. |
| `nxport doctor [dir]` | Diagnoses live ADB devices or offline `nx.log` files: missing `NX_HLE`/IPC stubs, missing assets, crash PC disassembly via `llvm-mc`, NVN/FPS metrics, and `trace_draws` resolution audits. |

---

## Installation

1. Clone both this toolkit and the core runtime repository side-by-side (or point `NXPORT_RUNTIME_DIR` to the runtime path):
   ```bash
   git clone https://github.com/EkoSaputro14/dnfduel-android.git
   git clone https://github.com/EkoSaputro14/switch-recomp-kit.git
   cd switch-recomp-kit
   ```
2. Install into Python / PATH:
   ```bash
   # Editable install (recommended)
   pip install -e .

   # Or symlink the zero-dependency wrapper directly:
   ln -sf "$(pwd)/bin/nxport" ~/.local/bin/nxport
   ```
3. Optionally configure `NXPORT_RUNTIME_DIR` if the runtime repo is not in a sibling `../dnfduel-android` directory:
   ```bash
   export NXPORT_RUNTIME_DIR=/path/to/dnfduel-android
   ```

---

## End-to-End Porting Workflow

```bash
# 1. Verify Android NDK, SDK, Vulkan headers, CMake/Ninja, ADB, and host C++ compiler
nxport env

# 2. Probe a Switch dump (.nsp/.xci) or extracted exefs/ + romfs/
nxport probe /path/to/game.nsp --keys /path/to/prod.keys --json probe.json

# 3. Unpack ExeFS, standalone Update overlay, DLCs, or merged full Base+Update
nxport unpack /path/to/update.nsp --mode update --out ./out_update --keys /path/to/prod.keys
nxport unpack /path/to/base.nsp /path/to/update.nsp --mode full --out ./out_full --keys /path/to/prod.keys

# 4. Scaffold a new standalone Android port project
nxport new mygame --title "My Switch Game" \
  --exefs /path/to/game.nsp --romfs ./out_full/romfs \
  --keys /path/to/prod.keys --output ../mygame-android

# 5. Build, sign, and install NCE APK directly to a connected Android device
nxport build ../mygame-android --mode nce --install

# 6. Diagnose boot, IPC gaps, crash PCs, FPS, and draw targets live via ADB
nxport doctor ../mygame-android --launch --trace-draws --screenshot screen.png
```

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## License

MIT License — see [LICENSE](LICENSE). Built on the [SwitchGamesRecomp](https://github.com/BelmanteGu/SuperMarioWonderRecomp) architecture used in [dnfduel-android](https://github.com/EkoSaputro14/dnfduel-android).
