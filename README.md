<div align="center">

<img src="docs/images/core.png" alt="" width="76">

# Core

**Local AI for Windows that answers questions and works on your code**

Runs with a model on your own PC. No account and no cloud model.

[Download Alpha 7](https://github.com/jeremymhayes/Core/releases/download/v0.1.0-alpha.7/Core-Setup-0.1.0-alpha.7-x64.exe) · [Setup guide](docs/SETUP.md) · [Release notes](CHANGELOG.md) · [Report a bug](https://github.com/jeremymhayes/Core/issues/new)

</div>

![Core fixing a bug: a plan, a failing test, the edited lines and the tests running again](docs/images/core-run.png)

> **Early alpha for Windows x64.** The build is unsigned, so Windows may show a warning. You need your own local model server. Core does not include a model. Back up your profile before you upgrade.

## Two spaces

| **Thread** answers | **Core** does the work |
| --- | --- |
| ![Thread with an empty message box](docs/images/home.png) | ![A finished Core task with its changed files, Undo and test result](docs/images/core-done.png) |
| Ask questions, read documents, search the web and calculate. Thread never changes your files. | Choose a folder and describe a task. Core reads the project, edits files, runs commands and tests the result. |

## What Core can do in a folder

- **Show every step.** A timeline lists the files it read, the lines it changed and each command with its output.
- **Ask first.** Choose Read only, Ask first, Edit files or Full access. By default, Core edits files in the folder and asks before it runs a command.
- **Undo.** Each reply lists its changed files. Undo puts them back, including most files changed by a command. [What Undo leaves out](CHANGELOG.md#known-limits)
- **Say what was tested.** A line under the reply tells you if tests passed, if the code only ran, or if nothing was checked. Ask for a double check and Core reads its changes a second time.

Commands run with your Windows account and are not isolated. Read them before you allow them. The Core space needs Qwen 4 with PolyStrata.

## What Thread can do

- **Files and images.** Drop in PDF, Word, Excel, PowerPoint, text, code or pictures. The reply says how much of a long file it read.
- **Web search.** Answers link their sources. It needs no account, and you can turn it off. [What it sends](SECURITY.md)
- **Dictation.** Press **Ctrl+D** and speak. Your voice stays on the PC.
- **Memory.** Core can remember facts between chats. You can see, change, export or delete them.
- **Code checks.** Python runs in an isolated worker, and [the test result](docs/images/verified.png) is shown apart from what the model says.

![An answer about an attached report that names the page and says how many pages were read](docs/images/files.png)

Core also has projects, scheduled tasks and a Performance Lab for testing your own model setup. **Ctrl+K** opens all commands.

## Get started

1. Download the [installer and its checksum](https://github.com/jeremymhayes/Core/releases/tag/v0.1.0-alpha.7) and run it under your normal Windows account.
2. Start your model server. In **Settings → Models**, check the address. The default is `http://127.0.0.1:8080/v1`.
3. Press **Ctrl+1** for Thread or **Ctrl+2** for Core.

Thread also works with other OpenAI-compatible servers on your PC. Image support (0.9 GB) and dictation (0.5 GB) are optional downloads. Core can keep itself up to date if you turn that on. [More about setup](docs/SETUP.md)

## Speed on one RX 9070 XT

![Median reading and writing speeds for three local engine profiles](docs/images/throughput.svg)

The everyday profile wrote **100.8 tokens/s** in short chats and **109.8 tokens/s** in agent follow-ups. These numbers measure the engine on one PC, not the quality of the answers. [How they were measured](docs/BENCHMARKS.md)

## Your data

Chats, memories and backups are stored on your PC as plain text, without encryption. Web search, update checks and optional downloads use the internet. A model server on your PC can still forward what it receives, so use one you trust. [Data and privacy](SECURITY.md)

## Build it yourself

The desktop app is written in Rust with Iced. A local Python service handles chats, models and tools. See the [build guide](docs/BUILD.md), [architecture](docs/ARCHITECTURE.md) and [known limits](docs/SETUP.md#alpha-limits).

<sub>The screenshots are drawn by the Alpha 7 app itself with made-up examples.</sub>
