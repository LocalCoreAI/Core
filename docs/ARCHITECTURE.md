# How Core works

Core is one application. `Core.exe` (Rust, Iced) draws the window and starts `runtime.py`, a private Python service on a loopback port with a token for each session. The service talks to one local model server. Every helper below is started and stopped by Core.

## Thread and Core

A conversation has a kind. Thread chats go through the steps below. Core chats belong to a folder and go to `core_agent.py`, which has its own instructions, tools and loop.

A Core request runs in these stages. None of them is a fixed extra round of the model.

1. **Work.** The model calls tools until it says it is done. `core_evidence.py` keeps a ledger from the tool results: code changed, checks run since, test counts, failures and recoveries.
2. **Gate.** The ledger is compared with the claim. Failing tests, unchecked code and open plan steps go back once.
3. **Second reading** (`core_review.py`), when the request mentions security or asks for a double check (`Ledger.deserves_reading`). It once ran on all larger work, but repaired too little there for its time, see [Benchmarks](BENCHMARKS.md). A separate context without tools gets the request, the documents and facts, and the changed files with line numbers. It lists suspected defects. The author tests each one and fixes what is real. The list is shown in the details and never counts as a result. `PROMPT` must not mention folders or commands: the model then starts looking for them instead of reading.
4. **Report.** `WorkReport` holds the stage, the state of verification, tests, checks and limits. The app shows it as it is.

The working context, with the facts Core recorded, is saved after every step, so an interrupted request can go on.

- `core_tools.py` has the file and command tools, the access rules, backups and undo.
- `core_files.py` compares the folder before and after a command. It copies files first unless the command only reads, and hands the originals of changed files to undo. Looking and copying have time limits, so files in a very large folder can end up listed without a copy.
- `core_agent.py` runs one task: think, call tools, ask for approval, continue. It reports each step as a tool run, and `steps.rs` turns those into the timeline.
- `core_context.py` keeps the request under a token limit. It first clears old tool results, then asks the model for a summary. Your requests, changed files and commands are kept as an exact list by plain code. The state is saved in the `core_context` table, and the chat on screen stays complete.

## One reply in Thread

1. **Prepare** (`harness.py`). Core collects the chat, earlier tool results (`recall.py`), matching memories (`memory.py`) and file text (`documents.py`), and fits them into the context. Core's system prompt (`persona.py`) starts the request, the user's instructions follow, and the assistant's name, the user's name, today's date and the personality (`identity.py`) close it. Each message also carries the time it was sent. `core_prompt` in the settings turns all of this off.
2. **Choose tools** (`tool_routing.py`). A few small tools are always offered: calculator, memory, and web and file tools when they apply. The set stays the same during a chat, because a change would discard the engine's prompt cache.
3. **Think and act** (`agent.py`). Thinking, tool rounds and the final answer have separate limits. Short everyday questions get a small thinking limit. A guard (`reasoning.py`) stops thinking that repeats itself, or an answer that repeats a symbol, line or passage, and asks for the answer from the notes so far.
4. **Finish**. A cut-off answer is continued. A dropped connection is retried once if nothing was shown yet.
5. **Check** (`checks.py`). Plain code, not the model, recomputes equations, compares conclusions with the answer's own tables, and looks for versions and issue numbers in the sources that were read. Only a finding starts a short second request, which may return exact edits. The reply says what was checked, corrected or left open. Nothing is marked as checked unless the check ran. `identity.py` compares claims about today with the PC's clock and corrects them, also in Core chats. Plain questions about the date or time never reach the model.

## Tools

A tool is one `Tool(...)` value: name, description, argument type, result type and handler, listed in `tools.py`. Permission, limits, parallel use and approval are fields on it. A tool can be installed, available, offered, called, and succeeded or failed. The reply details show each state.

Web results are sent once and referred to by number afterwards. A page is downloaded once in ten minutes, and passages already sent are not sent again. Each source keeps its address, author and date when the page gives them.

## Files

`file_worker.py` reads one file in a separate process limited to 1.5 GB and 60 seconds of processor time. It handles text, Markdown, code, JSON, CSV, Word, Excel, PowerPoint and PDF. Scanned PDF pages go through Windows text recognition, and WAV recordings through speech recognition. Core stores the text with its pages, sheets or times.

A short file goes to the model whole. From a long file, Core sends the best passages (BM25 ranking, no extra model), tells the model it has only seen parts, and offers tools to search, read a page range or query a table. The reply says how much of each file was read.

## Memory

| Kind | Where | Reaches the model |
| --- | --- | --- |
| This chat | messages | always, trimmed to fit |
| Earlier chats | messages | when the model searches them with `recall` |
| Memories and preferences | `memories` table, optional project | up to 8 entries or 1,500 characters that match the message |
| Project files | `knowledge` table | matching passages |
| Task state | workspace of the reply | during that task |

Each memory has its origin, date and previous text. Core detects duplicates and near-duplicates. Memories are added with the user's message as data, not to the system instructions.

## Speech

`speech.py` starts `speech_worker.py`, which records with the Windows sound interface, splits speech at pauses (Silero VAD) and recognises it with Parakeet TDT 0.6B v2 on the processor. The text joins the draft only at the end. Your word list changes spelling only where the same letters or a listed form were heard, and Core shows each change.

## Resources

The chat model is the only one on the graphics card. Speech, scans, files and images use the processor. A helper registers as a `Part` in `resources.py`: how much memory it needs, how to stop it, and how long it may idle. Core checks free memory before starting one, stops it after five idle minutes, and sooner when memory runs low. `GET /api/resources` reports each one. Future helpers can use the same class.

## Data

One SQLite database (`store.py`) with numbered migrations. Core copies the database before it upgrades it.
