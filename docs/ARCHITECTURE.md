# How Core works

Core is one application. `Core.exe` (Rust, Iced) draws the window and starts `runtime.py`, a private Python service on a loopback port with a token for each session. The service talks to one local model server. Every helper below is started and stopped by Core.

## One reply

1. **Prepare** (`harness.py`). Core collects the chat, earlier tool results (`recall.py`), matching memories (`memory.py`) and file text (`documents.py`), and fits them into the context.
2. **Choose tools** (`tool_routing.py`). A few small tools are always offered: calculator, memory, and web and file tools when they apply. The set stays the same during a chat, because a change would discard the engine's prompt cache.
3. **Think and act** (`agent.py`). Thinking, tool rounds and the final answer have separate limits. Short everyday questions get a small thinking limit. A guard (`reasoning.py`) stops thinking that repeats itself, or an answer that repeats a symbol, line or passage, and asks for the answer from the notes so far.
4. **Finish**. A cut-off answer is continued. A dropped connection is retried once if nothing was shown yet.
5. **Check** (`checks.py`). Plain code, not the model, recomputes equations, compares conclusions with the answer's own tables, and looks for versions and issue numbers in the sources that were read. Only a finding starts a short second request, which may return exact edits. The reply says what was checked, corrected or left open. Nothing is marked as checked unless the check ran.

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
