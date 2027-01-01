<div align="center">

<img src="docs/images/core.png" alt="" width="76">

# Core

**Local AI for Windows that answers questions, works on your code and uses your PC**

Runs with a model on your own PC, without an account. ChatGPT and other services are there if you choose them.

[![Tests](https://github.com/LocalCoreAI/Core/actions/workflows/tests.yml/badge.svg)](https://github.com/LocalCoreAI/Core/actions/workflows/tests.yml) [![Security](https://github.com/LocalCoreAI/Core/actions/workflows/security.yml/badge.svg)](https://github.com/LocalCoreAI/Core/actions/workflows/security.yml) [![License: AGPL 3.0](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)

[Download Alpha 11](https://github.com/LocalCoreAI/Core/releases/download/v0.1.0-alpha.11/Core-Setup-0.1.0-alpha.11-x64.exe) · [Setup guide](docs/SETUP.md) · [Release notes](CHANGELOG.md) · [Report a bug](https://github.com/LocalCoreAI/Core/issues/new)

</div>

![Core fixing a bug: a plan, a failing test, the edited lines and the tests running again](docs/images/core-run.png)

> **Early alpha for Windows x64, and a work in progress.** Things break and change between versions. The build is unsigned, so Windows may show a warning. Core does not include a model, but suggests one that fits your PC. [Connect a model](docs/SETUP.md#connect-a-model). Back up your profile before you upgrade.

## New: Pilot (beta)

**Say or type what you want, and the model does it with your mouse and keyboard.** Core shrinks to a small island at the top of the screen and shows each step while it works.

![The Pilot island: the steps of a task, a correction while the user speaks, and a question before a file is replaced](docs/images/pilot.png)

- **Works in your apps.** Pilot reads the window in front, then clicks, types and scrolls. It works in browsers, Discord and ordinary Windows apps.
- **Listens while it works.** Change your mind in the middle of a task, out loud or by typing. Esc or a spoken "stop" ends it.
- **Asks when it matters.** Your request counts as permission. Pilot asks before steps that are hard to take back, such as deleting or buying.
- **Has limits.** It does not type passwords, and it stays out of command lines, system tools and password managers.
- **Stays on your PC.** The model you run sees the screen as text, or as a picture when it needs one. Core does not save either.

**Pilot is early and makes mistakes.** It got 31 of 34 practice tasks right in the last long test, on made-up web pages with Qwen 4. It can click the wrong thing or say it is done too soon, so watch it and keep it away from anything important. It recognizes risky buttons by their words, best in English. [What Pilot can see and do](SECURITY.md#pilot)

Press **Ctrl+3** or the Pilot button to start. Qwen 4 with PolyStrata is recommended. Other models can work if they can use tools, but that is little tested.

## Two spaces

| **Thread** answers | **Core** does the work |
| --- | --- |
| ![Thread with an empty message box](docs/images/home.png) | ![A finished Core task with its changed files, Undo and test result](docs/images/core-done.png) |
| Ask questions, read documents, search the web and calculate. Thread never changes your files. | Choose a folder and describe a task. Core reads the project, edits files, runs commands and tests the result. |

## What Core can do in a folder

- **Show every step.** A timeline lists the files it read, the lines it changed and each command with its output.
- **Ask first.** Choose Read only, Ask first, Edit files or Full access. By default, Core edits files in the folder and asks before it runs a command.
- **Undo.** Each reply lists its changed files. Undo puts them back, including most files changed by a command. [What Undo leaves out](SECURITY.md)
- **Listen while it works.** Add to the task at any time. Servers keep running in the background, and you can stop them.
- **Look at web pages.** Core opens the page it builds in an invisible browser, clicks through it and shows you a picture.
- **Commit.** See what changed in Git, choose files and commit them, or switch the branch.
- **Say what was tested.** A line under the reply tells you if tests passed, if the code only ran, or if nothing was checked. Ask for a double check and Core reads its changes a second time.

Commands run with your Windows account and are not isolated. Read them before you allow them. The Core space needs a model that can use tools and a context of at least 8,192 tokens. It is built and tested with Qwen 4 in PolyStrata, and small models make more mistakes.

## What Thread can do

- **Files and images.** Drop in PDF, Word, Excel, PowerPoint, text, code or pictures. The reply says how much of a long file it read.
- **Web search.** Answers link their sources. It needs no account, and you can turn it off. [What it sends](SECURITY.md)
- **Dictation.** Press **Ctrl+D** and speak. Your voice stays on the PC.
- **Talk.** Press the headphones, speak, and Core answers out loud with a Windows voice. Any reply can be read aloud.
- **Pictures and video.** Choose **Create image** or **Create video** in the + menu. ComfyUI or Stable Diffusion WebUI makes them on your PC. OpenAI is an option with your own key.
- **Memory.** Core picks out lasting facts by itself after a chat, and uses the ones that fit the question. You can see, change, export or delete them.
- **Your old chats.** Bring them from a ChatGPT or Claude export under Settings → Privacy.
- **Code checks.** Python runs in an isolated worker, and [the test result](docs/images/verified.png) is shown apart from what the model says.

![An answer about an attached report that names the page and says how many pages were read](docs/images/files.png)

## Models and add-ons

- **On your PC:** Ollama, LM Studio, llama.cpp, PolyStrata, or a GGUF model file that Core runs itself.
- **Your ChatGPT plan or an API key:** sign in with ChatGPT, or use a key for OpenAI, Claude, Gemini and other services. Your messages then go to that service, and a key is billed by it.
- **Connectors:** add MCP servers by address or command, so the model can use your other apps. You decide for each one when it asks.
- **Plugins and skills:** install a folder, ZIP or Markdown file, or write a skill in Core.

ChatGPT sign-in, connectors, pictures, video and talking are new. They were tested with stand-ins, not yet with every real service.

Core also has projects, token usage counted on your PC and a Performance Lab for testing your own model setup. **Ctrl+K** opens all commands.

## Get started

1. Download the [installer and its checksum](https://github.com/LocalCoreAI/Core/releases/tag/v0.1.0-alpha.11) and run it under your normal Windows account.
2. Start a model on your PC, for example with Ollama, LM Studio, llama.cpp or PolyStrata. Core finds it and shows a **Connect** button. [Step by step](docs/SETUP.md#connect-a-model)
3. Press **Ctrl+1** for Thread, **Ctrl+2** for Core or **Ctrl+3** for Pilot.

You need Windows x64. How much memory and which graphics card you need depends on the model. So far Core has only been tested on one PC, so [tell me](https://github.com/LocalCoreAI/Core/issues/new) what breaks on yours. Image support for PolyStrata (0.9 GB) and dictation (0.5 GB) are optional downloads. Talking to Pilot needs dictation. Core can keep itself up to date if you turn that on. [More about setup](docs/SETUP.md)

## Speed on one RX 9070 XT

![Median reading and writing speeds for three local engine profiles](docs/images/throughput.svg)

The everyday profile wrote **100.8 tokens/s** in short chats and **109.8 tokens/s** in agent follow-ups. These numbers measure the engine on one PC, not the quality of the answers. [How they were measured](docs/BENCHMARKS.md)

## Your data

Chats, memories and backups are stored on your PC as plain text, without encryption. Web search, update checks, optional downloads, and the services and connectors you add use the internet. A model server on your PC can still forward what it receives, so use one you trust. [Data and privacy](SECURITY.md)

## Build it yourself

The desktop app is written in Rust with Iced. A local Python service handles chats, models and tools. There is an early way to run it from source on macOS and Linux, without Pilot and dictation. See the [build guide](docs/BUILD.md), [architecture](docs/ARCHITECTURE.md) and [known limits](docs/SETUP.md#alpha-limits).

## License

Core is free and open source under the [GNU AGPL 3.0](LICENSE). You may use, change and share it. If you publish a changed version, or offer one over a network, you must publish its source under the same license, [credit Core](NOTICE) and use another name. Versions up to Alpha 10 were under the MIT License. Third-party parts keep their own licenses, which Setup installs in the `notices` folder. Models have their own terms.

<sub>The screenshots are drawn by the app itself with made-up examples.</sub>
