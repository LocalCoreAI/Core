# Windows build

Use Windows x64 with Visual Studio C++ Build Tools, the Windows SDK including rc.exe, Rust 1.100.1 MSVC, PowerShell 7 and Inno Setup 6.7.3. Use a developer shell. The checked-in lockfile pins Rust dependencies.

1. Download **Core-Runtime-win-x64.zip** from the [Alpha 1 release](https://github.com/jeremymhayes/Core/releases/tag/v0.1.0-alpha.1). It contains the Python runtime, WASI distribution, Wasmtime and third-party notices. It contains no model weights.
2. Run the following from the repository root with a fresh output directory. Supply the path to ISCC.exe if it is outside PATH.

```powershell
.\Build.ps1 -RuntimeZip "$HOME\Downloads\Core-Runtime-win-x64.zip" -ISCC "ISCC.exe" -Output .\dist
```

The script verifies the runtime kit, builds the native executable, assembles the application, runs a temporary installation check and compiles Setup. Use -Offline with a populated Cargo cache. Keep the complete output folder together if using the unpacked app.

## Tests

- Native tests use `cargo test --release --locked`. For the synthetic product frames, set CORE_SCREENSHOTS to an empty directory, CORE_DATA and LOCALAPPDATA to temporary directories in the test shell, leave CORE_SESSION unset and append `-- --include-ignored`. Frames are raw BGRA with dimensions in their filenames.
- Use a dedicated Python 3.14 environment with the packages in both requirements files and pytest. Extract the kit's isolation directory at the repository root for WASI tests. Run `python -m pytest -q tests` with a temporary CORE_DATA, LOCALAPPDATA and WORKBENCH_DB. Keep tests that access real data disabled. CORE_LIVE opts into local provider trials.
- Run `node docs/charts.mjs` to regenerate the two SVG charts from the CSV files.

The Rust app starts runtime.py as an isolated child process. The service owns the local database lock and creates a random authenticated loopback endpoint. The desktop and service share a lifetime. The inference server is a separate dependency.
