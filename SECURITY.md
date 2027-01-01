# Alpha and data handling

Core stores chats, attachments, preferences and backups under `%LOCALAPPDATA%\Core`. Those files are plaintext. Deleting an item may leave older copies in backups and exports. Keep backups private.

The service uses a per-session token and listens on loopback. Its offline mode limits the service's network access. An external model server, connector or other process can have its own network policy. Review the provider and tool permissions before submitting confidential documents. The isolated Python worker uses WebAssembly. Inspect outputs before using them.

While no model is connected, Core asks a few usual ports on this PC whether a model program is running there. It connects only after you press Connect, and it does not search other computers.

**Services on the internet.** Core uses one only after you sign in or save a key and choose it. Then your messages, attached files and pictures, memories that fit, and in a Core chat the files and command output it reads go to that service under its own terms. Pilot sends what it reads on the screen. ChatGPT sign-in opens the browser, and Core never sees your password. Sign-ins, keys and the secrets of connectors are stored in the profile, encrypted for your Windows account. Another program under the same account could still read them. On macOS and Linux only file permissions protect them.

**Connectors.** An MCP server gets what the model sends it and can answer with untrusted text. One that runs as a command is a program with all rights of your account, so add only those you trust. By default Core asks before a tool that does not say it only reads. That claim comes from the server itself. Offline mode blocks remote connectors.

**Plugins and skills** are instructions for the model, and can bring connectors. Read them before you install them.

**Pictures and video.** ComfyUI and Stable Diffusion WebUI get your description on this PC. OpenAI gets it only if you chose it. Results are kept in the profile without encryption.

Web search is on in new profiles. Turn it off in Settings → Agents & tools. While it is on, search words that the model writes go to DuckDuckGo, or to Marginalia Search when DuckDuckGo does not answer. They can include details from your message or an attached image. Pages load from your internet connection, so those sites see your IP address. Core sends no cookies and identifies itself as Core. It opens HTTPS pages on public addresses only and checks every redirect. Core opens pages that came from a search, an earlier reply or your message without asking. Any other address needs your approval, because text on a page could try to make the model send information out. Page text is untrusted and can still mislead the model, so check important claims at the source.

The Core space works on your real files. Thread never changes them.

- **Reading.** Core reads files in its folder and elsewhere on the PC without asking. Files and folders that usually hold keys or passwords ask first. That list goes by name and cannot catch everything.
- **Changing.** With Edit files, Core changes files in its folder without asking. Files outside it, the `.git` folder and startup folders ask first. With Full access, files that usually hold secrets still ask, and so do the commands named below. Core never edits its own data folder with its file tools.
- **Commands.** They run in PowerShell with your Windows account, without isolation. A command you allow can read, change, delete or send anything you can. Every level except Full access asks each time, unless you allowed that exact command for the chat. Read only runs none. Full access still asks before commands that look like they publish, delete outside the folder, discard uncommitted work, change Windows settings, run downloaded code, stop programs that the command did not start itself or name a file with secrets. That is pattern matching, a second look and not a sandbox: a script can do the same without being noticed.
- **Second reading.** Core reads its own changes again when your request mentions security or asks for a double check. The reader gets the request and the changed files as text and has no tools, so it cannot read, change or run anything.
- **Keys in output.** Core covers known key formats and the values of environment variables named like secrets before command output is saved or sent to the model. Other secrets are not recognized.
- **Backups.** Before Core changes a file, it keeps a copy in `core-backups` in the profile for 30 days, as plaintext. Undo uses it. Before a command that may write, Core copies the files in the chat's folder into the same place, up to 200 MB, and deletes the copies of unchanged files when the reply ends or, after a crash, with the next Core request. Files that usually hold secrets are not copied for this. What a command does outside the folder or in generated folders is not covered.
- **Looking at pages.** Core can open HTML files of the chat's folder and servers on your PC in an invisible browser with an empty profile. It never uses your tabs, passwords or sign-ins, and a page opened this way cannot reach the internet or your network. Servers need your permission once per chat, unless the chat has full access.
- **Programs in the background** need the same permission as any command. Core does not copy files that they change later, so Undo cannot bring those back.

Text in files, command output and web pages is untrusted and can try to steer the model. Use Full access only for folders and tasks where you accept that.

## Pilot

Pilot (beta) controls the real mouse and keyboard with your Windows account. It is not isolated and it makes mistakes. Watch it while it works. Esc, the stop button or a spoken "stop" ends it, and it waits when you move the mouse yourself.

- **What it sees.** While the island is open, Pilot reads the window in front: its text, its controls and, when needed, a picture. It copies the screen many times a second to notice changes and keeps none of those copies. What it reads goes to the model server you chose, so use Pilot only with a server you trust. Core does not write it to its database.
- **When it asks.** Your request counts as permission for what it needs, including using apps and sending what you asked for. Pilot asks before clicking buttons that delete, pay, buy, uninstall and the like, and before sending when you never spoke of it. Set **Asks: every step** in the island to approve each step.
- **What the check cannot do.** It goes by the words on the control. It also knows common words such as delete, buy and pay in about fifteen other languages. An unusual label in any language, an icon without a name or a word that is not on the list can get past it.
- **What it refuses.** Password fields, known password managers and password pages of browsers, command lines, the registry, Task Manager and Core itself. That is a list of names and cannot catch everything.
- **Text on the screen is untrusted.** A web page or message can try to steer the model. Do not use Pilot with banking, payments or accounts you cannot afford to lose control of.
- **Voice.** Speech is recognized on this PC. Other people or a video in the room can be heard as well. Steps that ask first need a click, not a spoken yes.
- **Log.** `pilot.log` in the profile lists the time, app, kind of step and result. It leaves out what you said unless you turn on **Log: with words**.

If you choose a model file, Core runs it with llama.cpp. When you press Get, it downloads one fixed llama.cpp release from GitHub and checks it against a SHA-256 value built into Core. You can choose your own `llama-server.exe` instead. Core cannot check that one, so take it from a source you trust. The server listens only on 127.0.0.1, with a key that is new at every start.

If you turn on automatic updates, the desktop app contacts GitHub over HTTPS, separately from the service and its offline mode. GitHub receives your IP address and the Core version. Core only accepts Setup files from this repository's releases and checks each one against the SHA-256 published by GitHub, once after downloading and again before running it. Updates are not signed with a separate key, so they are only as trustworthy as this repository's GitHub account.

Attached files are read on this computer by a separate process with memory and time limits. It never runs macros, scripts or links in a file. Core keeps the extracted text, not the file, and leaves your original untouched. Text in a file is untrusted, like a web page, and cannot grant permissions. While web search is on, the model could put words from a file into a search, so turn it off for confidential files.

Core's voice comes from Windows and speaks on this computer. In a spoken conversation the microphone is on while Core listens and off while it answers.

Dictation runs on this computer. The sound stays in memory and is dropped after each phrase. Speech recognition is an optional 0.5 GB download from the sherpa-onnx releases on GitHub, checked against SHA-256 values built into Core.

Memories are plaintext in the same database as the chats. Core refuses text that looks like a password, key, card or identity number, but the check cannot catch everything. Deleting a memory removes it from later chats. The message it came from, backups and exports keep it. With automatic memory, the model you use reads a Thread chat again when it has been quiet for a moment and proposes facts. Core keeps only those that quote your own words. Turn memory off in Settings → Projects & memory.

An export from ChatGPT or Claude is only read on this computer, and its chats are stored like all others.

Images you attach are read on this computer. Core stores a reduced copy without the original file’s hidden details, such as location, in the same plaintext database as the chat. Image support is an optional 0.9 GB download from Hugging Face. Core starts it only when you press Download, and uses the file only if its SHA-256 matches the one built into Core. Text inside an image is untrusted, like text on a web page.

`crash.log` in the profile lists crashes of Core: the time, the version and the places in the code. It leaves out messages, because they can hold words from a chat. Core sends nothing by itself.

## Report a security problem

Use [private reporting on GitHub](https://github.com/LocalCoreAI/Core/security/advisories/new), not a public issue. Say what is affected, how to repeat it and what an attacker gains. Leave out profiles, tokens, private prompts and raw exports. Only the newest version gets fixes. Core is an unsigned alpha and has not had an independent security audit.
