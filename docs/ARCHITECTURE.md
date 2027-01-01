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
- `core_rules.py` counts the rules of a request and of the documents it names. From 16 on, Core lets the model think the whole program through before the first code, up to 24,576 tokens that all steps until then share, and does not take a second draft of the same code for a loop. Once the work is done it reads the code against each rule and tries cases that are likely to fail.
- `core_programs.py` keeps programs running between steps and replies, in a Windows job that ends with Core. Undo does not cover files that they change.
- `core_browser.py` opens pages for `view_page` in a Chromium browser of this PC, without a window and with an empty profile. Requests are filtered, and names and addresses other than this PC lead nowhere. The model gets a picture if it can see, and the last one is shown under the reply.
- `core_git.py` is the Git page. Only the user calls it. Looking never starts hooks or outside diff programs, a commit runs the hooks of the project.
- Words that the user sends during a reply (`/api/generations/{id}/say`) join the request between two steps (`Turn.hear`).
- `core_files.py` compares the folder before and after a command. It copies files first unless the command only reads, and hands the originals of changed files to undo. Looking and copying have time limits, so files in a very large folder can end up listed without a copy.
- `core_agent.py` runs one task: think, call tools, ask for approval, continue. It reports each step as a tool run, and `steps.rs` turns those into the timeline.
- `core_context.py` keeps the request under a token limit. It first clears old tool results, then asks the model for a summary. Your requests, changed files and commands are kept as an exact list by plain code. The state is saved in the `core_context` table, and the chat on screen stays complete.

## One reply in Thread

1. **Prepare** (`harness.py`). Core collects the chat, earlier tool results (`recall.py`), matching memories (`memory.py`) and file text (`documents.py`), and fits them into the context. Core's system prompt (`persona.py`) starts the request, the user's instructions follow, and the assistant's name, the user's name, today's date and the personality (`identity.py`) close it. Each message also carries the time it was sent. `core_prompt` in the settings turns all of this off.
2. **Choose tools** (`tool_routing.py`). A few small tools are always offered: calculator, memory, and web and file tools when they apply. The set stays the same during a chat, because a change would discard the engine's prompt cache.
3. **Think and act** (`agent.py`). Thinking, tool rounds and the final answer have separate limits. Short everyday questions get a small thinking limit. A guard (`reasoning.py`) stops thinking that repeats itself, or an answer that repeats a symbol, line or passage, and asks for the answer from the notes so far.
4. **Finish**. A cut-off answer is continued. A dropped connection is retried once if nothing was shown yet.
5. **Check** (`checks.py`). Plain code, not the model, recomputes equations, compares conclusions with the answer's own tables, and looks for versions and issue numbers in the sources that were read. Only a finding starts a short second request, which may return exact edits. The reply says what was checked, corrected or left open. Nothing is marked as checked unless the check ran. `identity.py` compares claims about today with the PC's clock and corrects them, also in Core chats. Plain questions about the date or time never reach the model.

## Model servers

PolyStrata has its own adapter (`backend/providers.py`). Ollama, LM Studio, llama.cpp and others share one (`backend/llama.py`). It asks each server in its own way which models can use tools, see images or skip thinking, and how large the context is. Ollama names the context only for a loaded model, so Core loads the model with a tiny request first. Without any answer, Core counts on 4,096 tokens. `/api/provider/find` looks for servers on this PC.

Services on the internet are in `backend/cloud.py`: ChatGPT sign-in, and API keys for OpenAI, Claude, Gemini and compatible services. Keys and sign-ins are kept by `backend/vault.py`. `backend/starter.py` suggests a first model by graphics memory.

## Memory

`learn.py` waits until a Thread chat is quiet, then asks the model for at most three lasting facts, each with a quote. Code decides what stays: the quote must be the user's, and secrets, private matters and passing states are dropped. `memory.py` ranks by words, topic, age and use, and only what fits the question is sent. Memories the user wrote are never replaced.

## Add-ons

`connectors.py` speaks MCP with programs and remote servers, including their sign-in. Their tools join the ordinary tool list with the permission `mcp`. With more than 16, only those that fit the request are offered. `plugins.py` installs skills and connectors, and gives the model `use_skill`.

## Pictures, video and voice

`create.py` finds ComfyUI and Stable Diffusion WebUI on their usual ports and sends them a workflow. **Create image** skips the chat model. `voice.py` cuts a growing reply into sentences and passes them to `voice_worker.py`, a small process that uses the Windows voices. `studio.rs` runs the conversation: listen, stop the microphone, send, wait until it is quiet, listen again.

## Tools

A tool is one `Tool(...)` value: name, description, argument type, result type and handler, listed in `tools.py`. Permission, limits, parallel use and approval are fields on it. A tool can be installed, available, offered, called, and succeeded or failed. The reply details show each state.

Web results are sent once and referred to by number afterwards. A page is downloaded once in ten minutes, and passages already sent are not sent again. Each source keeps its address, author and date when the page gives them.

## Pilot

`Core.exe --pilot` is a second process without a window. It speaks JSON lines with the service (`backend/pilot.py`).

- **Eyes** (`desktop/src/pilot/eyes.rs`, `reader.rs`): the screen is copied about 40 times a second to see when it is quiet and whether a step had an effect. The model does not get that stream. For each step it gets the names of the window's controls from UI Automation, with Windows text recognition where a window names little. It gets one picture when it asks, when it is stuck, or when the user chose pictures.
- **Hands** (`hands.rs`): real mouse and keyboard input. **Watch** (`watch.rs`) sees Esc and the user's own mouse, and draws the frame around the screen.
- **Browsers and apps made with Chromium** (Discord and others): the page lives in a window of its own inside the frame, and UI Automation gives its controls only when that window is asked. Icons without a name are described by the words beside them.
- **Care** (`Flight.careful`): before the first text that Enter may send, and before "done", the model checks the place and the task against the screen. It says what it sees in one sentence. The first needless question is sent back to it. An icon that was just switched on is not clicked again.
- **Models**: Pilot is built and tested with Qwen 4 in PolyStrata. With an OpenAI-compatible endpoint it uses that model if it can call tools (`backend/llama.py`). llama.cpp also passes pictures.
- **Rules** (`backend/pilot_rules.py`): checked in the service against the control that is really under the pointer, not against what the model says about it. The task is the yes for what it needs. Deleting, paying, uninstalling and the like always ask, sending asks when the user never spoke of it, and command lines, system tools and password managers are refused. “Asks: every step” asks before each one.

- **Voice**: the dictation model listens from phrase to phrase (`POST /api/speech/record?live=true`), and the app passes each phrase to `POST /api/pilot/say`. That is a new task, a change, an answer or a stop. New words end a thought that began without them. A spoken order may have short pauses. After 0.4 seconds of silence the app passes it on as a draft. Pilot reads the window and thinks about it, and may open an app it names, but does nothing else. The order is over after 1 second of silence, or 1.9 when it sounds unfinished. If the words are the same, the step is ready. If not, the model gets the whole sentence and thinks again. A single "stop" or "yes" does not wait. "No" or "wait" at the start of a sentence holds the hands until it is over. Risky steps need a click, because a video in the room can say yes as well.
- **Speed**: steps run without model thinking, because a change between thinking and none makes the engine read everything again. Opening the island prepares the instructions in the engine. A task that begins with “open” and the exact name of an app opens it before the model is asked. A picture is smaller when the words of the window are known anyway. What the model reads only grows at the end, so the engine goes on from the last step instead of reading everything again. After the first full screen of a window, only its changes are sent, and the numbers of the controls stay the same. Old screens go all at once when there are too many.
- **Several steps in one answer** (`do_steps`): after each step the service reads the window and finds the next control by the number the model saw or by its words. It stops at the first missing control, missing expected words, click without effect, new window or new word from the user. When the model named words that prove the result, and they are new and not its own typing, the task ends without another answer. The idea is from [openSkydive](https://github.com/ThinkFlowLab/openSkydive) (Apache 2.0). No code of it is used.
- **What shows for a moment** (`flash.rs`): the eyes get up to forty pictures a second, the model about one. The recorder compares the window only when it stands still, and keeps places and times of what lit up and went back, not the pictures. The step `watch` waits for the end of it, and `click_lit` clicks the places in order. The model is told about both only when the task speaks of a game.
- **Full windows**: at most 170 controls are passed on. When there are more, fields, switches and buttons stay, and repeated or scrolled content in the middle goes. Before it types, the helper checks that the keyboard is not on a button, a link or the like.
- **Whole pages**: `read_page` takes the text of the largest document in the window through its UI Automation text pattern, up to 400,000 characters, and gives the model 7,000 at a time or the lines around a search. It is marked as data.
- **New lines**: in a message box they are Shift+Enter, because Enter would send.
- **Equal names**: up to 24 buttons and links that share a name get the words of their row or card as value. `type_text` with `find` reads the whole box, changes one part that occurs once, and writes it anew. On a slider, it clicks the place of the value and corrects itself up to three times.
- **Typing**: the helper waits up to 1.2 s until the text box that was clicked has the keyboard, writes, and compares letters and digits with the box. A gap leads to one slower second try, then to an error before Enter. Apps that do not tell what is in a box are typed into without this check.
- **Early steps**: while the user speaks, the app passes on the part of the sentence that is surely over. Pilot may then open or switch apps, scroll, look, or click a tab, link or field. `may_begin` decides that.
- **The island and the mouse**: the island lies over the tabs of a browser. The helper moves it aside before it checks what is under a place and clicks there.
- **Reading ahead**: when the island opens, or two words of an order are there, the service reads the window and lets the model answer one sentence about it. That stays at the start of the conversation, so the engine has read the instructions and the screen before the task arrives. It is read again when the window changed.
- **Pictures**: only when the model asks. A trial with a picture at every step was worse (21 of 24 test tasks instead of 24): the model then looked at the picture alone and took wrong control numbers. `vision/strata-vision-hip.exe`, if the build has it, reads them on an AMD card (`tools/build_gpu_reader.py`).
- **Ending**: `finish` needs a proof. If its quotes are really on the screen, Pilot ends; otherwise it has to look once more.
- **Log**: `pilot.log` in the profile has one line for each step: time, app, tool, outcome and the reason of a failure. It has no words that were typed by Pilot or on the screen. What the user said is in it only when “Log: with words” is on in the island. That is off at first, and answers to questions stay out.

Pilot and chats share one model, so only one of them runs at a time. Nothing seen or typed reaches the database.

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

`speech.py` starts `speech_worker.py`, which records with the Windows sound interface (without a chosen device, a real microphone comes before a webcam), splits speech at pauses (Silero VAD) and recognises it with Parakeet TDT 0.6B v2 on the processor. The text joins the draft only at the end. Your word list changes spelling only where the same letters or a listed form were heard, and Core shows each change.

## Resources

The chat model is the only one on the graphics card. Speech, scans, files and images use the processor. A helper registers as a `Part` in `resources.py`: how much memory it needs, how to stop it, and how long it may idle. Core checks free memory before starting one, stops it after five idle minutes, and sooner when memory runs low. `GET /api/resources` reports each one. Future helpers can use the same class.

## Data

One SQLite database (`store.py`) with numbered migrations. Core copies the database before it upgrades it.

## Running a model file

`backend/own_engine.py` starts `llama-server` for a GGUF file. The setting holds a fixed address that means "the engine Core runs", and `Manager.route` replaces it with the real port and key, which are new at every start. The key goes through the environment, not the command line. A Windows job object ends the server together with Core, also after a crash. `facts()` reads only the first values of a file, to refuse wrong files in plain words and to know the longest context. If the part for images does not fit, the model starts without it. The version Core downloads is fixed in the source with its SHA-256.

## What the engine remembers

PolyStrata goes on from where a prompt and the last one part. `tuned()` in `backend/engine_profiles.py` starts it with a small budget in RAM for chats that are waiting (`KEEPING`), so chats, side requests and Pilot do not push each other out. The options that write chats to disk are never used. A chat is named with a question at its own end (`title_inside` in `backend/app.py`), with the same tools and thinking level, because any other request would start from its first word.

Pilot stays in one mode, without thinking: a switch would make the engine read everything since the last switch again. When a task ends and more than about 7,000 tokens have gathered, `Memory.trim` drops the old screens, and Pilot reads the short form at once, so that the next task starts from there.
