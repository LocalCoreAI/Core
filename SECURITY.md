# Private alpha and data handling

Core stores chats, attachments, preferences and backups under `%LOCALAPPDATA%\Core`. Those files are plaintext. Deleting an item may leave older copies in backups and exports. Keep backups private.

The service uses a per-session token and listens on loopback. Its offline mode limits the service's network access. An external model server, connector or other process can have its own network policy. Review the provider and tool permissions before submitting confidential documents. The isolated Python worker uses WebAssembly. Inspect outputs before using them.

Report sensitive issues directly to the repository owner. Do not upload profiles, tokens, private prompts, diagnostic dumps or raw exports to an issue. The application is an unsigned alpha and has not had an independent security audit.
