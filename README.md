# switch-recomp-kit (`nxport`)

Toolkit CLI untuk mempercepat porting game **Nintendo Switch (AArch64)** ke **Android (NCE / ARM64)** maupun **PC / Static Recompilation** berbasis arsitektur [SwitchGamesRecomp](https://github.com/EkoSaputro14/dnfduel-android).

## Fitur Utama (`nxport`)

| Perintah | Fungsi |
|---|---|
| `nxport env` | Mengecek kesiapan Android SDK, NDK, Build Tools, JDK, Vulkan headers, CMake/Ninja, `nxunpack`, `libspirvharness.so`, dan `adb`. |
| `nxport probe <target>` | Menganalisis `exefs/`, `NSO0`, atau langsung `.nsp`/`.xci` (otomatis membongkar ExeFS pakai `prod.keys`): mendeteksi Title ID, Build ID, Engine, GPU API, serta celah `NX_HLE` & service IPC. |
| `nxport unpack <files>` | Mendekripsi dan mengekstrak `.nsp`/`.xci`/Update/DLC (`--mode exefs`, `--mode update`, `--mode dlc`, atau `--mode full`) langsung dari PC. |
| `nxport new <slug>` | Men-generate proyek port baru (`game.cpp` UEFI/UE4 atau Generic POSIX bridge, Launcher Android lengkap + DLC/Mods/Grafis UI, JNI Importer, `AndroidManifest.xml`, `CMakeLists.txt` generik, dan GitHub Actions CI workflow). Bisa standalone (`--output`) maupun multi-game (`--workspace`). |
| `nxport build <dir>` | Hybrid APK builder (`--mode nce` default atau `--mode recomp`), otomatis compile native libs, Java/DEX, signing keystore, dan `--install` via ADB. |
| `nxport recomp <exefs> <out>` | Menjalankan static AArch64 -> C++ recompiler (`recomp/`) pada `main` & `sdk` beserta ringkasan coverage `report.txt`. |
| `nxport doctor [dir]` | Diagnostik otomatis dari `adb` atau `nx.log` offline: celah IPC, missing files, crash stack + disassembly otomatis via `llvm-mc`, statistik FPS/NVN, dan audit resolusi `trace_draws`. |

## Quickstart

```bash
# 1. Cek toolchain lokal
nxport env

# 2. Audit ExeFS & RomFS game Switch yang sudah diekstrak
nxport probe /path/to/exefs --romfs /path/to/romfs --json probe.json

# 3. Buat repo port Android baru secara otomatis
nxport new mygame --title "My Switch Game" \
  --exefs /path/to/exefs --romfs /path/to/romfs \
  --output ~/proyek/mygame-android

# 4. Build, sign, dan install APK ke HP via ADB
nxport build ~/proyek/mygame-android --install

# 5. Debug crash, stub IPC, FPS, dan resolusi render live via ADB
nxport doctor ~/proyek/mygame-android --launch --trace-draws --screenshot screen.png
```

## Lisensi
MIT
