<div align="center">

<img src="docs/images/core.png" alt="" width="76">

# Core

**A native Windows workspace for local AI**

Chat with a local model, bring documents into the conversation, and review code alongside the checks that ran.

[Download Core Alpha 6](https://github.com/jeremymhayes/Core/releases/download/v0.1.0-alpha.6/Core-Setup-0.1.0-alpha.6-x64.exe) · [Setup guide](docs/SETUP.md) · [Benchmarks](docs/BENCHMARKS.md) · [Report a bug](https://github.com/jeremymhayes/Core/issues/new)

</div>

![Core in dark mode with the chat composer, projects and local tasks](docs/images/home.png)

> **Alpha · Windows x64**  
> This build is unsigned. Back up your profile before upgrading. The installer includes the app, its local service and an isolated Python worker. Inference requires a separate local model server. No weights are included.

## Try it

1. Download the [setup executable and checksums](https://github.com/jeremymhayes/Core/releases/tag/v0.1.0-alpha.6). Run the installer under your normal Windows account.
2. Start your trusted local server. Open **Core → Settings → Models** and confirm the endpoint. The default is `http://127.0.0.1:8080/v1`.
3. Open a new chat with **Ctrl+N**. Attach a short document with **Ctrl+O**, then ask Core to identify open questions and quote the relevant lines.

Core then offers to keep itself up to date. It downloads new versions from GitHub in the background, and you choose when to restart. [How updates work](docs/SETUP.md#updates)

## Review the work

| Inspect a source | Review a change |
| --- | --- |
| ![Search inside a document](docs/images/reader.png) | ![Compare a candidate function to the last passing version](docs/images/changes.png) |
| Open an attachment and search within its text. | Compare files, review checks and export a workspace. |

**Projects and tasks.** Keep related conversations together and schedule work while Core is running. **Ctrl+K** opens commands. **Ctrl+.** opens context controls.

**Web search.** Press **Web** in the message box to let the model search and read pages, with sources linked in the reply. It is built in, needs no account and stays off until you turn it on. [What it sends](SECURITY.md)

**Files and images.** Drop PDF, Word, Excel, PowerPoint, text, code and pictures into the message box. Short files go to the model whole. From long ones Core picks the parts that fit your question, and the reply says how much it read.

**Dictation.** Press **Ctrl+D** and speak. Speech recognition runs on your processor after one 0.5 GB download, and nothing you say leaves the PC.

**Memory.** Core can remember facts and preferences between chats. You can see, change, export or delete them, or turn memory off.

**Code checks.** Run Python in the bundled WebAssembly worker. Review the recorded test result separately from the model’s explanation. [See the check view](docs/images/verified.png).

**Performance Lab.** Run temporary provider, agent and retrieval trials. Inspect latency and token counts, then export results locally. The UI images above come from the native renderer with synthetic examples.

## Performance on one RX 9070 XT

![Decode and prefill medians for three local engine profiles](docs/images/throughput.svg)

The everyday Swift profile measured **100.8 tokens/s** in short chat and **109.8 tokens/s** on agent follow-ups. These are engine measurements on one machine. The [benchmark notes](docs/BENCHMARKS.md) separate the 16-configuration sweep from tests run through Core itself.

## Before sharing data

Core uses a local SQLite profile. Chat history and backups are plaintext. A provider listening on localhost may still forward requests. Only use providers you trust. [Data and privacy](SECURITY.md)

## Development

The desktop uses Rust and Iced. A private Python service handles conversations, providers and tools. See the [architecture](docs/ARCHITECTURE.md), [Windows build guide](docs/BUILD.md), [alpha release notes](CHANGELOG.md) and [known limitations](docs/SETUP.md#alpha-limits).
