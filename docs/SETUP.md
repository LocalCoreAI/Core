# Set up Core

Download **Core-Setup-0.1.0-alpha.7-x64.exe** and its **.sha256** file from the [release page](https://github.com/jeremymhayes/Core/releases/tag/v0.1.0-alpha.7). Compare the installer's SHA-256 hash with the matching line before opening it. The build is unsigned.

Close any running copy of Core. Back up the entire `%LOCALAPPDATA%\Core` profile before upgrading. Run Setup under your regular Windows account. The application installs separately in `%LOCALAPPDATA%\Programs\Core`.

## Connect a model

- **Existing server** — Start your trusted model provider first. In Settings → Models, select its adapter, loopback address and model. The default PolyStrata address is `http://127.0.0.1:8080/v1`. The generic OpenAI-compatible adapter supports text streaming.
- **Managed server** — Core looks for a separate pinned PolyStrata poly.18 Windows HIP installation in `%USERPROFILE%\AI Harness\PolyStrata\terminal`. Automatic startup requires the expected server and engine hashes, a matching profile and both GGUF shards. Core leaves existing servers on port 8080 alone. If verification fails, use a trusted external server.
- **Browse saved chats** — Run `Core.exe --no-engine` to skip managed startup. This does not disconnect a running external provider.

The test machine used Swift Qwen4 35B A3B IQ4_XS under the legacy Qwen4 API identifiers. Other machines need their own provider configuration. Hardware requirements depend on the model.

## Optional downloads

Core offers these the first time you need them, shows the size and checks the file before use. Nothing is downloaded by itself.

- **Images**: 0.9 GB, for the managed Qwen 4 model. Attach an image and press Download.
- **Dictation**: 0.5 GB. Press the microphone, or open Settings → Voice.

PDF, Office and text files need no download. Scanned pages use the text recognition languages installed in Windows.

## Updates

Alpha 1 and Alpha 2 have no updater, so install this version once by hand. After that, Core can update itself.

- Core asks once on Home. Nothing is contacted before you choose **Turn on**. Change it later in **Settings → About**.
- When on, Core checks this repository's releases when it opens and every six hours. New versions download in the background to `%LOCALAPPDATA%\Core\updates`. This also runs in Offline mode.
- **Restart and update** closes Core, runs Setup without a window and reopens Core. Drafts are kept. The button waits while a reply, task or lab run is active. The same commands are in **Ctrl+K**.
- **Check now** works with automatic updates off. It downloads a new version if there is one.
- A file that does not match the checksum published by GitHub is deleted and never run.
- Only copies installed with Setup can update. Unpacked builds cannot.

If an update fails, Core keeps the old version and says so in **Settings → About**. You can always install by hand.

## Repair or uninstall

Run the installed executable with `--check-install`. A zero exit code means the service rejected an unauthenticated request and the isolated worker and native client passed their checks in a temporary profile. Model availability is a separate check. To repair missing files, close Core and rerun Setup. Windows Installed apps removes the application and leaves profiles, models and backups intact.

## Alpha limits

- One running instance per profile. Existing data may be upgraded. Restore a backup before downgrading. A new profile can import a local Barnum database if present.
- The app and installer are unsigned. Windows may display a publisher warning.
- The live checks used an existing server. Managed startup from a cold installation, other PCs, assistive technology, other microphones and OCR still need testing.
- Review candidate code and test evidence. Passing checks only cover the cases that ran.
