# Alpha and data handling

Core stores chats, attachments, preferences and backups under `%LOCALAPPDATA%\Core`. Those files are plaintext. Deleting an item may leave older copies in backups and exports. Keep backups private.

The service uses a per-session token and listens on loopback. Its offline mode limits the service's network access. An external model server, connector or other process can have its own network policy. Review the provider and tool permissions before submitting confidential documents. The isolated Python worker uses WebAssembly. Inspect outputs before using them.

Web search is off until you turn it on, and Core asks how it may be used the first time. While it is on, search words that the model writes go to DuckDuckGo, or to Marginalia Search when DuckDuckGo does not answer. They can include details from your message or an attached image. Pages load from your internet connection, so those sites see your IP address. Core sends no cookies and identifies itself as Core. It opens HTTPS pages on public addresses only and checks every redirect. With Search freely, Core opens pages that came from a search, an earlier reply or your message without asking. Any other address needs your approval, because text on a page could try to make the model send information out. Page text is untrusted and can still mislead the model, so check important claims at the source.

If you turn on automatic updates, the desktop app contacts GitHub over HTTPS, separately from the service and its offline mode. GitHub receives your IP address and the Core version. Core only accepts Setup files from this repository's releases and checks each one against the SHA-256 published by GitHub, once after downloading and again before running it. Updates are not signed with a separate key, so they are only as trustworthy as this repository's GitHub account.

Report sensitive issues directly to the repository owner. Do not upload profiles, tokens, private prompts, diagnostic dumps or raw exports to an issue. The application is an unsigned alpha and has not had an independent security audit.

Attached files are read on this computer by a separate process with memory and time limits. It never runs macros, scripts or links in a file. Core keeps the extracted text, not the file, and leaves your original untouched. Text in a file is untrusted, like a web page, and cannot grant permissions. If Web is on, the model could still put words from a file into a search, so turn Web off for confidential files.

Dictation runs on this computer. The sound stays in memory and is dropped after each phrase. Speech recognition is an optional 0.5 GB download from the sherpa-onnx releases on GitHub, checked against SHA-256 values built into Core.

Memories are plaintext in the same database as the chats. Core refuses text that looks like a password, key, card or identity number, but the check cannot catch everything. Deleting a memory removes it from later chats. The message it came from, backups and exports keep it. Turn memory off in Settings → Projects & memory.

Images you attach are read on this computer. Core stores a reduced copy without the original file’s hidden details, such as location, in the same plaintext database as the chat. Image support is an optional 0.9 GB download from Hugging Face. Core starts it only when you press Download, and uses the file only if its SHA-256 matches the one built into Core. Text inside an image is untrusted, like text on a web page.
