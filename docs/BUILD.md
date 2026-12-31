# Build Core

## macOS and Linux (early)

`tools/run.sh` makes a Python environment, builds the app and starts it. You need Rust and Python 3.14, and on Linux the packages for OpenSSL, Wayland and xkbcommon. Pilot, dictation, the isolated Python worker, automatic updates and a ready-made package are missing. GitHub builds the app and runs the service tests on both systems, but nobody has used it there for real yet. Reports and fixes are welcome.

What differs between systems is in `backend/system.py` and behind `cfg(windows)` in the app.

## Windows

Use Windows x64 with Visual Studio C++ Build Tools, the Windows SDK including rc.exe, Rust 1.100.1 MSVC, PowerShell 7 and Inno Setup 6.7.3. Use a developer shell. The checked-in lockfile pins Rust dependencies.

1. Download **Core-Runtime-win-x64.zip** from the [Alpha 1 release](https://github.com/LocalCoreAI/Core/releases/tag/v0.1.0-alpha.1). It contains the Python runtime, WASI distribution, Wasmtime and third-party notices. It contains no model weights.
2. Run the following from the repository root with a fresh output directory. Supply the path to ISCC.exe if it is outside PATH.

```powershell
.\Build.ps1 -RuntimeZip "$HOME\Downloads\Core-Runtime-win-x64.zip" -ISCC "ISCC.exe" -Output .\dist -VisionReader .\vision\strata-vision.exe -PdfReader .\pypdfium2-5.16.1-py3-none-win_amd64.whl
```

`-VisionReader` is the small program that reads images for the local engine. Build it from a PolyStrata checkout with `cmake -S terminal\tools\vision -B build -G Ninja -DCMAKE_BUILD_TYPE=Release` and `cmake --build build --target strata-vision`. The default is a portable AVX2 build with a static runtime. Without it, Setup still works but cannot add image support. The 0.9 GB image model is never in Setup. Core downloads it when asked and checks its SHA-256.

`-GpuVisionReader` is optional and reads images on a Radeon RX 9000 card, in 0.1 to 0.2 seconds in place of 1 to 3. Build it with `python tools\build_gpu_reader.py POLYSTRATA ROCM strata-vision-hip.exe`. It keeps 1.3 GB of graphics memory. Core uses it when the engine has its AMD libraries, and the engine goes back to the first reader when it cannot start.

`-PdfReader` is the unchanged `pypdfium2` 5.16.1 wheel for win_amd64 from PyPI. The script checks its SHA-256. Without it, Setup still works but cannot read PDF files. Speech recognition is never in Setup. Core downloads it when asked.

The script verifies the runtime kit, builds the native executable, assembles the application, runs a temporary installation check and compiles Setup. Use -Offline with a populated Cargo cache. Keep the complete output folder together if using the unpacked app.

## Publish a release

Installed copies look for a GitHub release that is not a draft, has a higher version than their own and includes the matching Setup file.

1. Set the version in `desktop/Cargo.toml`, `desktop/Core.rc` (text and FILEVERSION) and `backend/__init__.py`. Add a `CHANGELOG.md` section. A native test fails if they disagree. Use `X.Y.Z`, or `X.Y.Z-alpha.N`, `-beta.N` or `-rc.N`.
2. Run the tests and Build.ps1. Create a draft release tagged `vVERSION`, attach `Core-Setup-VERSION-x64.exe` with its unchanged name, then publish. Final versions are only offered other final versions.
3. The repository must be public for updates to work. Core sends no GitHub credentials.

To rehearse an update, build two versions with `--features update-test` and set CORE_UPDATE_URL to a local server that offers `/releases` in GitHub's format and files under `/files/`. Give the test installers a different AppId, name and shortcut so they cannot replace a real installation. Never publish a build with that feature.

## Tests

- Native tests use `cargo test --release --locked`. For the synthetic product frames, set CORE_SCREENSHOTS to an empty directory, CORE_DATA and LOCALAPPDATA to temporary directories in the test shell, leave CORE_SESSION unset and append `-- --include-ignored`. Frames are raw BGRA with dimensions in their filenames.
- Use a dedicated Python 3.14 environment with the packages in both requirements files and pytest. Extract the kit's isolation directory at the repository root for WASI tests. Run `python -m pytest -q tests` with a temporary CORE_DATA, LOCALAPPDATA and WORKBENCH_DB. Keep tests that access real data disabled. CORE_LIVE opts into local provider trials.
- The speech tests use a stand-in recogniser. To add the real one, set CORE_SPEECH to an installed `speech` folder and CORE_SPEECH_SAMPLE to a WAV file. `benchmarks/speech.py` compares speech models. `benchmarks/assistant.py` asks a running model a fixed set of questions and grades the answers by rule. [How Core works](ARCHITECTURE.md)
- Run `node docs/charts.mjs` to regenerate the two SVG charts from the CSV files.

The Rust app starts runtime.py as an isolated child process. The service owns the local database lock and creates a random authenticated loopback endpoint. The desktop and service share a lifetime. The inference server is a separate dependency.
- Build.ps1 sets CORE_RELEASE=1, so About says "Release". Every other build says "Preview". The build ID is a fingerprint of `desktop/src`, `backend`, `runtime.py` and the build files, so two builds with the same ID have the same code.
- `python benchmarks/behavior.py run` checks dates, tool claims, quoted output and the instruction about project promises with the real model. It starts its own engine, so close Core first. `validate` proves its rules without a model.
