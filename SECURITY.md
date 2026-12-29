# Alpha and data handling

Core stores chats, attachments, preferences and backups under `%LOCALAPPDATA%\Core`. Those files are plaintext. Deleting an item may leave older copies in backups and exports. Keep backups private.

The service uses a per-session token and listens on loopback. Its offline mode limits the service's network access. An external model server, connector or other process can have its own network policy. Review the provider and tool permissions before submitting confidential documents. The isolated Python worker uses WebAssembly. Inspect outputs before using them.

Web search is on in new profiles. Turn it off in Settings → Agents & tools. While it is on, search words that the model writes go to DuckDuckGo, or to Marginalia Search when DuckDuckGo does not answer. They can include details from your message or an attached image. Pages load from your internet connection, so those sites see your IP address. Core sends no cookies and identifies itself as Core. It opens HTTPS pages on public addresses only and checks every redirect. Core opens pages that came from a search, an earlier reply or your message without asking. Any other address needs your approval, because text on a page could try to make the model send information out. Page text is untrusted and can still mislead the model, so check important claims at the source.

The Core space works on your real files. Thread never changes them.

- **Reading.** Core reads files in its folder and elsewhere on the PC without asking. Files and folders that usually hold keys or passwords ask first. That list goes by name and cannot catch everything.
- **Changing.** With Edit files, Core changes files in its folder without asking. Files outside it, the `.git` folder and startup folders ask first. With Full access, files that usually hold secrets still ask, and so do the commands named below. Core never edits its own data folder with its file tools.
- **Commands.** They run in PowerShell with your Windows account, without isolation. A command you allow can read, change, delete or send anything you can. Every level except Full access asks each time, unless you allowed that exact command for the chat. Read only runs none. Full access still asks before commands that look like they publish, delete outside the folder, discard uncommitted work, change Windows settings, run downloaded code, stop programs that the command did not start itself or name a file with secrets. That is pattern matching, a second look and not a sandbox: a script can do the same without being noticed.
- **Second reading.** Core reads its own changes again when your request mentions security or asks for a double check. The reader gets the request and the changed files as text and has no tools, so it cannot read, change or run anything.
- **Keys in output.** Core covers known key formats and the values of environment variables named like secrets before command output is saved or sent to the model. Other secrets are not recognized.
- **Backups.** Before Core changes a file, it keeps a copy in `core-backups` in the profile for 30 days, as plaintext. Undo uses it. Before a command that may write, Core copies the files in the chat's folder into the same place, up to 200 MB, and deletes the copies of unchanged files when the reply ends or, after a crash, with the next Core request. Files that usually hold secrets are not copied for this. What a command does outside the folder or in generated folders is not covered.

Text in files, command output and web pages is untrusted and can try to steer the model. Use Full access only for folders and tasks where you accept that.

If you turn on automatic updates, the desktop app contacts GitHub over HTTPS, separately from the service and its offline mode. GitHub receives your IP address and the Core version. Core only accepts Setup files from this repository's releases and checks each one against the SHA-256 published by GitHub, once after downloading and again before running it. Updates are not signed with a separate key, so they are only as trustworthy as this repository's GitHub account.

Report sensitive issues directly to the repository owner. Do not upload profiles, tokens, private prompts, diagnostic dumps or raw exports to an issue. The application is an unsigned alpha and has not had an independent security audit.

Attached files are read on this computer by a separate process with memory and time limits. It never runs macros, scripts or links in a file. Core keeps the extracted text, not the file, and leaves your original untouched. Text in a file is untrusted, like a web page, and cannot grant permissions. While web search is on, the model could put words from a file into a search, so turn it off for confidential files.

Dictation runs on this computer. The sound stays in memory and is dropped after each phrase. Speech recognition is an optional 0.5 GB download from the sherpa-onnx releases on GitHub, checked against SHA-256 values built into Core.

Memories are plaintext in the same database as the chats. Core refuses text that looks like a password, key, card or identity number, but the check cannot catch everything. Deleting a memory removes it from later chats. The message it came from, backups and exports keep it. Turn memory off in Settings → Projects & memory.

Images you attach are read on this computer. Core stores a reduced copy without the original file’s hidden details, such as location, in the same plaintext database as the chat. Image support is an optional 0.9 GB download from Hugging Face. Core starts it only when you press Download, and uses the file only if its SHA-256 matches the one built into Core. Text inside an image is untrusted, like text on a web page.
