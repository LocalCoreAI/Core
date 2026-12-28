# Set up Core

Download **Core-Setup-0.1.0-alpha.1-x64.exe** and **SHA256SUMS.txt** from the [private prerelease](https://github.com/jeremymhayes/Core/releases/tag/v0.1.0-alpha.1). The ZIP is only for developers. Compare the installer's SHA-256 hash with the matching line before opening it. The build is unsigned.

Close any running copy of Core. Back up the entire `%LOCALAPPDATA%\Core` profile before upgrading. Run Setup under your regular Windows account. The application installs separately in `%LOCALAPPDATA%\Programs\Core`.

## Connect a model

- **Existing server** — Start your trusted model provider first. In Settings → Models, select its adapter, loopback address and model. The default PolyStrata address is `http://127.0.0.1:8080/v1`. The generic OpenAI-compatible adapter supports text streaming.
- **Managed server** — Core looks for a separate pinned PolyStrata poly.18 Windows HIP installation in `%USERPROFILE%\AI Harness\PolyStrata\terminal`. Automatic startup requires the expected server and engine hashes, a matching profile and both GGUF shards. Core leaves existing servers on port 8080 alone. If verification fails, use a trusted external server.
- **Browse saved chats** — Run `Core.exe --no-engine` to skip managed startup. This does not disconnect a running external provider.

The test machine used Swift Qwen4 35B A3B IQ4_XS under the legacy Qwen4 API identifiers. Other machines need their own provider configuration. Hardware requirements depend on the model.

## Repair or uninstall

Run the installed executable with `--check-install`. A zero exit code means the service rejected an unauthenticated request and the isolated worker and native client passed their checks in a temporary profile. Model availability is a separate check. To repair missing files, close Core and rerun Setup. Windows Installed apps removes the application and leaves profiles, models and backups intact.

## Alpha limits

- One running instance per profile. Existing data may be upgraded. Restore a backup before downgrading. A new profile can import a local Barnum database if present.
- Updates are manual. Windows may display a publisher warning.
- The live checks used an existing server. Managed startup from a cold installation, other PCs, assistive technology, microphone and OCR still need testing.
- Review candidate code and test evidence. Passing checks only cover the cases that ran.
