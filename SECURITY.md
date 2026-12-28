# Alpha and data handling

Core stores chats, attachments, preferences and backups under `%LOCALAPPDATA%\Core`. Those files are plaintext. Deleting an item may leave older copies in backups and exports. Keep backups private.

The service uses a per-session token and listens on loopback. Its offline mode limits the service's network access. An external model server, connector or other process can have its own network policy. Review the provider and tool permissions before submitting confidential documents. The isolated Python worker uses WebAssembly. Inspect outputs before using them.

If you turn on automatic updates, the desktop app contacts GitHub over HTTPS, separately from the service and its offline mode. GitHub receives your IP address and the Core version. Core only accepts Setup files from this repository's releases and checks each one against the SHA-256 published by GitHub, once after downloading and again before running it. Updates are not signed with a separate key, so they are only as trustworthy as this repository's GitHub account.

Report sensitive issues directly to the repository owner. Do not upload profiles, tokens, private prompts, diagnostic dumps or raw exports to an issue. The application is an unsigned alpha and has not had an independent security audit.
