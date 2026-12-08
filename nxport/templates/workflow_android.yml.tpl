name: Build __TITLE__ Android APK

on:
  push:
    branches: [ main ]
  workflow_dispatch:

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up JDK 17
        uses: actions/setup-java@v4
        with:
          distribution: temurin
          java-version: '17'

      - name: Set up .NET 10
        uses: actions/setup-dotnet@v4
        with:
          dotnet-version: '10.0.x'

      - name: Install Android NDK 28.2 and Build Tools 35
        run: |
          yes | "$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" \
            "ndk;28.2.13676358" \
            "build-tools;35.0.0" \
            "platforms;android-35"

      - name: Fetch Vulkan Headers and libopus 1.5.2
        run: |
          git clone --depth 1 https://github.com/KhronosGroup/Vulkan-Headers.git /tmp/vulkan-headers
          ln -s /tmp/vulkan-headers/include /tmp/vulkan-headers/Include
          mkdir -p private/third_party/ryubing
          curl -sSL https://downloads.xiph.org/releases/opus/opus-1.5.2.tar.gz | tar -xz -C private/third_party
          curl -sSL https://codeberg.org/Software_arch/Ryubing/archive/a82350bb77.tar.gz | tar -xz -C private/third_party/ryubing --strip-components=1

      - name: Build libspirvharness.so
        run: |
          NDK="$ANDROID_HOME/ndk/28.2.13676358"
          export PATH="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin:$PATH"
          OUT="private/build/spirv_harness_android___SLUG__"
          dotnet publish tools/maxwell/spirv_harness/SpirvHarness.csproj -c Release -r linux-bionic-arm64 \
            -p:NxBuildDir=spirv_harness_android___SLUG__ -p:PublishAot=true -p:NativeLib=Shared -p:OutputType=Library \
            -p:DisableUnsupportedError=true -p:PublishAotUsingRuntimePack=true \
            -p:CppCompilerAndLinker=aarch64-linux-android29-clang -p:ObjCopyName=llvm-objcopy \
            -p:StripSymbols=true -o "$OUT/publish"
          cp "$OUT/publish/spirv_harness.so" "$OUT/libspirvharness.so"

      - name: Configure and Build Native Libraries
        env:
          VULKAN_SDK: /tmp/vulkan-headers
        run: |
          NDK="$ANDROID_HOME/ndk/28.2.13676358"
          cmake -S . -B build-android -G Ninja \
            -DCMAKE_BUILD_TYPE=Release \
            -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" \
            -DANDROID_ABI=arm64-v8a \
            -DANDROID_PLATFORM=android-29 \
            -DANDROID_STL=c++_static \
            -DNX_GAME=__SLUG__ \
            -DNX_NCE=ON \
            -DNX_RELEASE=OFF
          cmake --build build-android --target __SLUG__ __SLUG__import hook_impl main_hook file_redirect_hook gsl_alloc_hook

      - name: Package and Sign APK
        run: |
          NDK="$ANDROID_HOME/ndk/28.2.13676358"
          STRIP="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip"
          BT="$ANDROID_HOME/build-tools/35.0.0"
          JAR="$ANDROID_HOME/platforms/android-35/android.jar"
          OUT="out-apk"
          mkdir -p "$OUT/lib/arm64-v8a" "$OUT/classes" "$OUT/dex"

          "$STRIP" --strip-unneeded -o "$OUT/lib/arm64-v8a/lib__SLUG__.so" build-android/lib__SLUG__.so
          "$STRIP" --strip-unneeded -o "$OUT/lib/arm64-v8a/lib__SLUG__import.so" build-android/lib__SLUG__import.so
          "$STRIP" --strip-unneeded -o "$OUT/lib/arm64-v8a/libspirvharness.so" private/build/spirv_harness_android___SLUG__/libspirvharness.so
          for h in libhook_impl.so libmain_hook.so libfile_redirect_hook.so libgsl_alloc_hook.so; do
            "$STRIP" --strip-unneeded -o "$OUT/lib/arm64-v8a/$h" "build-android/adrenotools/src/hook/$h"
          done

          "$BT/aapt2" compile --dir android/res -o "$OUT/res.zip"
          "$BT/aapt2" link -o "$OUT/base.apk" -I "$JAR" --manifest games/__SLUG__/AndroidManifest.xml "$OUT/res.zip"

          find games/__SLUG__/java -name '*.java' > "$OUT/sources.txt"
          javac -encoding UTF-8 -source 1.8 -target 1.8 -Xlint:-options -bootclasspath "$JAR" -d "$OUT/classes" @"$OUT/sources.txt"
          find "$OUT/classes" -name '*.class' > "$OUT/classes.txt"
          "$BT/d8" --release --min-api 29 --lib "$JAR" --output "$OUT/dex" @"$OUT/classes.txt"

          cp "$OUT/dex/classes.dex" "$OUT/classes.dex"
          (cd "$OUT" && zip -q -9 base.apk classes.dex && zip -q -r -9 base.apk lib)

          "$BT/zipalign" -f -p 4 "$OUT/base.apk" "$OUT/aligned.apk"
          if [ -n "${{ secrets.DEBUG_KEYSTORE_B64 }}" ]; then
            echo "${{ secrets.DEBUG_KEYSTORE_B64 }}" | base64 -d > debug.keystore
          else
            keytool -genkeypair -v -keystore debug.keystore -storepass android -alias androiddebugkey -keypass android -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Android Debug,O=Android,C=US"
          fi
          "$BT/apksigner" sign --ks debug.keystore --ks-pass pass:android --key-pass pass:android --out "$OUT/__SLUG__.apk" "$OUT/aligned.apk"
          "$BT/apksigner" verify "$OUT/__SLUG__.apk"

      - name: Upload APK Artifact
        uses: actions/upload-artifact@v4
        with:
          name: __SLUG__-android-apk
          path: out-apk/__SLUG__.apk
