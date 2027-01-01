# Release notes

## 0.1.0-alpha.11 · January 1, 2027

Much of what is new here was tested with stand-ins, not with every real service, model or account. Please report what breaks.

**Not tested for real yet:** pictures and video, connectors, GGUF files, API keys, and a spoken conversation with a real microphone. Pilot's more exact clicks on large screens have not been tried with a model. Nobody has used Core on macOS or Linux by hand.

### Added

**Use ChatGPT or another service.** Sign in with ChatGPT to use your plan, or save an API key for OpenAI, Claude, Gemini and others. Nothing goes to a service until you choose one. Keys are encrypted for your Windows account.

**Better at large tasks.** When a request has many rules, Core lets the model think the whole program through before the first line of code. For the best result on a large build choose the effort “Extra high”. It takes about one and a half times as long. Small tasks work as before.

**Git in the app.** The branch under the message box opens a page with everything that changed since the last commit. Look at each file, choose what belongs together, write a message and commit. You can also switch or make a branch. Files that may hold passwords or keys stay out unless you choose them. Core does not push.

**Say something while Core works.** Your message reaches it after the current step, and the work goes on with it.

**Core looks at the pages it builds.** It opens them in an invisible browser, reads errors, clicks and types to try them out, and shows you the last picture under its reply. This needs Edge, Chrome, Brave or Vivaldi.

**Programs in the background.** Core can start a server, go on working and read its output. You see what runs above the message box and can stop it there. Everything ends with the chat or when Core closes.

**Connectors, plugins and skills.** Add MCP servers by address, command or JSON, and decide for each when it asks. Install plugins from a folder or ZIP, or write your own skills.

**Pictures and video.** Create them in Thread through ComfyUI, Stable Diffusion WebUI or OpenAI. Other models work with your own ComfyUI workflow.

**Talk with Core.** Speak, and Core answers out loud. Every reply also has a read-aloud button.

**Memory that chooses.** Core picks out lasting facts after a chat, with your own words as proof, and recalls only those that fit.

**Your old chats.** Bring them from a ChatGPT or Claude export.

- **First model:** the start page suggests one that fits the graphics card, and Ollama can download it from there.
- **Crash log and problem reports:** Settings → About makes a report without words from your chats.
- **macOS and Linux:** Core can be built and run from source. This is early and untested by hand.

**Core can run a model file itself.** Choose a GGUF file on the start page or in Settings → Models, and no other program is needed. Core starts llama.cpp for it, closes it again and can change its context size. If llama.cpp is missing, Core gets one checked version from GitHub when you ask for it. This is new and has only been tested with a stand-in for llama.cpp so far, not with a real model.

### Changed

- **PolyStrata:** Core starts poly.19 as well as poly.18, and takes the newer one when both are installed.
- **New chat layout:** your messages are bubbles, replies use the full width, and the steps of Core are short lines that open when you want more.
- **License:** Core is now under the GNU AGPL 3.0 with credit required. Changed versions must stay open source. Alpha 10 and older stay under MIT.

### Improved

- **Pilot, faster:** it reads only what changed on the screen, and plays simple games without asking the model before each click.
- **Pilot, more exact:** it gets sharper pictures of large windows, a near miss lands on the button next to it, and it notices a missed click even when an ad moves on the page.
- **Pilot, better at reading and typing:** it puts loose letters on a page back together, and does not type the same text twice in typing games.
- **Pilot, listening:** something new you say comes before the old plan. It also recognizes common words for delete, buy, pay and send in about fifteen other languages.
- **Graphics memory with PolyStrata:** Core starts the engine again between two requests when a lot of memory has come free, when the card stays full, or when Windows has moved part of the model to slow memory. A running task goes on.
- **llama.cpp:** Core asks it for the exact size of a prompt instead of estimating it, can limit how long a model thinks, and offers the finer sampling settings. Chat names continue the chat, so the next message does not have to be read again.

## 0.1.0-alpha.10 · December 30, 2026

### Fixed

- **Updates:** Core moved to [LocalCoreAI](https://github.com/LocalCoreAI) on GitHub. The updater, the setup guide button and the links in Windows' app list now use the new address. Alpha 9 and older only accept files from the old one, so they say they are up to date. Install this version once by hand. Chats and settings stay.

### Changed

- **License:** Core is now under the MIT License, and Setup installs its text.

## 0.1.0-alpha.9 · December 30, 2026

### Added

**Pilot (beta): the model can use this PC with the mouse and keyboard.** It is a work in progress and makes mistakes, so watch it while it works.

- **Island:** the Pilot button or Ctrl+3 turns Core into a small island at the top of the screen. Type a task, or press the microphone and talk.
- **Change your mind:** add or correct something while it works, by voice or by typing. Esc or "stop" ends it.
- **Voice:** Pilot starts to think at your first pause and can take harmless steps, such as opening a tab, before the sentence is over. It knows the names of the apps in your Start menu.
- **Reading the screen:** it reads the real buttons, fields and switches of web pages, Discord and Windows apps, and can read whole pages at once. It takes a picture only when it needs one.
- **Mouse and typing:** it clicks, drags, scrolls to what it needs, sets sliders, changes single words in longer texts and checks what it typed where the app allows it.
- **Several steps in one go:** each one is checked before the next. The idea is from [openSkydive](https://github.com/ThinkFlowLab/openSkydive).
- **Short flashes:** it notices places that light up for a moment, which memory games need.
- **Checks:** it compares the place with your task before it sends, looks again at similar buttons, and quotes what is on the screen before it says it is done.
- **Permission:** your request counts as permission. Pilot asks with a button before steps such as deleting, buying or uninstalling, and before sending something you never spoke of. The check knows English words only.
- **Off limits:** password fields, saved passwords, password managers, command lines and system tools. Asked to sign in, it leaves that to you.
- **Fast starts:** it reads the instructions and the window ahead. After a task it shortens what it remembers, so later tasks start as fast as the first.
- **Pictures on the graphics card:** with a Radeon RX 9000 card and PolyStrata's ROCm engine, a picture is read in 0.1 to 0.2 seconds. This keeps about 1.3 GB of VRAM. Other cards read on the processor.
- **Log:** `pilot.log` in the profile lists the steps and how long they took. It has your words only if you turn on "Log: with words".
- **Models:** Qwen 4 with PolyStrata is recommended. Other models behind an OpenAI-compatible endpoint work if they can call tools, but are less tested.

Known limits: Pilot was tested on one PC. In the last long test it got 31 of 34 practice tasks right. It is slower while a game uses the graphics card.

**Core now works with Ollama, LM Studio and llama.cpp, not only with PolyStrata.**

- **Finds your model:** without a connected model, the start page lists the model programs that run on this PC, each with a Connect button. If none runs, it says what to do.
- **Tools and the Core space:** models that can use tools now get web search, the calculator and Python in Thread, and can work in the Core space. Before, they could only chat. Models that can see images get them.
- **Ollama:** the first message no longer fails because Ollama does not name its context size. Core asks for it after the model has loaded. Models that think can also answer without thinking.
- **Starts on a fresh Windows:** Core no longer needs the Microsoft Visual C++ package. Earlier versions could fail with "VCRUNTIME140.dll was not found".
- **Clearer messages** when a server is off, the context is too small or a model cannot use tools.
- **Setup guide** with steps for each program and a table of what works where.

Ollama and llama.cpp were each tested with one small model on the processor. LM Studio has not been tested with the real program yet.

### Improved

- **Dictation:** Core listened through the Windows default, which is often a webcam. A real microphone now comes first, and the island shows and changes which one listens. A microphone that sends nothing is reported.
- **One model at a time:** when another Core or PolyStrata still has the model loaded, Core waits for it. Before, a second copy ran without VRAM, several times slower, and filled the system RAM.
- **Changing chats is much faster:** the engine now keeps several chats, Core and Pilot in RAM at once. Going back to one, or opening a new chat, starts after about 0.3 seconds instead of 2 to 4 with Qwen 4. This takes up to about 1.4 GB of RAM, and the engine keeps less when little is free. Nothing is written to a file.
- **The second message of a chat starts sooner:** naming the chat in the sidebar no longer makes the engine read the chat again, and the name stays in the language you write in.
- **Sidebar:** a full-width Thread and Core switch and New chat stay at the top. Only the chats scroll. Dates, folders and pinned chats have clear headings, and the project list is easier to read. Search, Commands, Workspace and Archived chats are no longer buttons there.
- **Title bar:** a sidebar button, Back, Forward and the menus File, Edit, View and Help. The maximize button lights up under the mouse, and Close turns red.
- **Message box:** a ring shows how full the context is and turns red before it is full. Click it for the numbers and the limit. The project, the thinking level and Core's permissions open from the box itself. The options sheet with its four tabs is gone.
- **Start page:** a different greeting each time, from more than 250. The Core mark can be hovered, pulled and clicked. The starter buttons and the extra text are gone.
- **Settings:** Personal and Usage replace the profile page. Usage shows tokens and replies for each period and a bar for each of the last 30 days. Archived chats can be searched, opened, brought back and deleted there.
- **Reply details**, such as decode and prefill speed, open from the ⋯ menu of a chat. Values that were not measured are left out.
- Release notes in About show headings, lists and bold text.

### Removed

- Local tasks. Saved tasks stay in the database and do not run.

## 0.1.0-alpha.8 · December 29, 2026

### Improved

- Explicit requests such as "Use Python to compute …" now offer Python, also when the message asks for other things too. "How do I use Python …" and "without Python" still do not run anything.
- The calculator adds up series such as `sum(n**2 for n in range(2, 101, 2))` and knows whole division (`//`). When it cannot read something, it says what and why.
- In Core, a command that hands over a script shows what runs it and how long the script is. The opened step shows the whole command above its output. Finished commands always show their exit code.
- "Read 4 files" counts files. A file read in several parts counts once.
- Light theme: darker secondary text and lines, clear outlines around fields and lists, larger small print, and disabled controls that are easier to read. A test holds text to a contrast of 4.5 and outlines to 3 in both themes.
- You can read other chats, switch between Thread and Core and start a draft while a reply is being written. The sidebar names the chat that is being answered, says when it waits for your answer, and has buttons to go there or stop it. New messages still wait until the reply is done.
- When you name Python for a calculation, only Python is offered for it, not the calculator as well.
- In Core, normal output and the error stream of a command are kept and shown separately, each in the order it was printed.
- About names the build: Preview or Release, an ID that changes with any source file, the time and the commit. Copy puts it on the clipboard.
- The limits in Settings say that they belong to Thread, what Core uses and what each one means. Token totals say that they add up all requests.
- Recent connections show when something happened and what it was, in words.
- Searching Settings for "context" finds the engine's context window too.
- Core checks what a project promises before it calls something a bug.

### Fixed

- A page could stay pale when its window went to the background while the page was fading in.
- Passing commands no longer show PowerShell's "NativeCommandError" around ordinary output. Real errors stay as they are.
- Details named Core's work "Thread".
- The date check changed right answers such as "45 days from today is Friday, February 12, 2027" to today's date, because it read "today is" in the middle of the sentence.
- A reply that credits Python with a result from the calculator, or the other way round, now ends with a line that says what really ran. So does a reply that passes over a request for Python.
- With Date and time on, a reply that names the wrong day for "45 days from today" is put right from the PC's clock.
- Steps between dates in an explanation, such as "Dec 29 → 2 days → Dec 31", are checked against the calendar and put right, also for a day that you or a story made up. Core no longer draws the steps of a calculation unless you ask.
- A wrong weekday on the way, such as "Thursday + 4 days = Sunday", is put right as well.
- "45 days from today" goes by the day you name in your message, if you name one, and by the PC's clock otherwise.
- Search covers Thread and Core together. The number of matches, the list and Enter agree, matches in the archive are named, and the words stay when you switch to the archive.
- A reply in another chat that is ready, stopped or failed is named as such, with a button to go there. An empty chat no longer says "Preparing your request" for another one.
- In Core, corrections of names and dates now appear in Details and stay in the working context.
- Quoted output that mixes both streams, or that comes from output Core shortened, says so.
- Dark theme: clear outlines around fields and lists.
- Core judges a project by its own docs and tests. When you ask for an audit or a review, documented behavior is no longer called a bug because a common convention differs.
- Output that a reply quotes in another order gets the printed order back. When exact output was asked for, changed lines are put right too.

### Known limits

- The date and output checks go by patterns. Unusual wording can get past them, and a reply that you stop halfway is not checked.
- Core shows normal output and errors apart, and cannot tell in which order lines of the two were printed.
- Qwen sometimes sends errors to temporary files to keep them apart.
- Commands still run with your Windows account and are not isolated. The other limits of Alpha 7 apply too.

## 0.1.0-alpha.7 · December 29, 2026

### New

**Core is its own space**

- Thread and Core are now two separate places at the top of the sidebar, each with its own chats, screens, tools and instructions. **Ctrl+1** opens Thread and **Ctrl+2** opens Core.
- Core works in a folder you choose. It can list, find, search and read files, create and edit them, run PowerShell commands and search the web. Its chats are grouped by folder.
- A timeline shows each step while it happens: files read, the lines changed in a file, commands with their live output, searches, and a plan for longer work. When Core is done, the timeline folds into one line above the answer.
- Four access levels: Read only, Ask first, Edit files and Full access. New chats start with Edit files. Core then changes files in the folder by itself, and asks before it runs a command or changes anything outside.
- A request can be allowed once or always in that chat. Files that usually hold keys or passwords always ask first, also when Core only wants to read them.
- Each finished reply lists the files it changed. Undo puts them back, and leaves alone any file that changed again since. This includes files in the chat's folder that a command changed, created, moved or deleted, also when you stopped the command.
- Core keeps its context small. It clears old tool results first, then replaces earlier work with a summary and an exact list of your requests, changed files and commands. The message box shows how much is in use. You can set the limit or tidy up yourself.
- Core needs a model with tool support, which is Qwen 4 with PolyStrata.

**Core checks its own work**

- Mention security or ask Core to double-check, and it reads its code changes a second time before it says it is done. The reader has its own context: your request, the documents it names, the researched facts and the finished code, but not what the author thought. It lists what looks wrong. The author then has to test each point before it changes anything, because the reader can be wrong too. This needs no extra permission. Other work skips it: in our tests it took about 50 seconds more per task and repaired little. If this step fails or takes too long, you still get the finished reply.
- A line under the reply says what supports the result: checked by a second reading, its own tests pass, it only ran, not checked after the last change, or known problems remain. This comes from what ran, not from the model.
- Core does not accept "done" while tests fail, code changed after the last check, or the plan has open steps. It sends the work back once. A plan step cannot be ticked off when nothing was done.
- Syntax mistakes in Python, JSON and TOML show up the moment a file is written. When the same failure comes back three times, Core is told to question its assumption and gets more room to think.
- Facts found by research are kept for the whole task and handed to the second reading.
- In an existing project, Core starts with how it is built, its scripts, the Git branch and your uncommitted changes, which it is told to keep.
- Details and Copy log show the state of the work, uncached input, verification time and commands that ended with another exit code, apart from tools that failed.

**A system prompt that holds**

- Settings → Profile → System prompt sets the assistant's name, one of five personalities, and whether the model gets the date and time. Your profile name is passed on too. One switch turns all of it off, and then only your own instructions are sent.
- These facts now come last in the system prompt, where a local model follows them best, and each message carries the time it was sent. Before, the date was one line in the middle of a long prompt, and Qwen often named another day instead.
- Plain questions about today's date, weekday, month, year or the time are answered by the PC's clock without the model, in many more wordings and also when you have custom instructions. The answer is a readable sentence instead of a raw time stamp.
- When a finished reply still names another day as today, or answers "who are you" with another assistant's name, Core puts it right. In Thread, Details says so. Dates in stories, quotes, code, conditions and other time zones are left alone.

**Updates without an installer window**

- **Restart and update** closes Core, updates it out of sight and opens it again. Before, Setup showed its progress window. If an update cannot be installed, Core opens again too and says so in Settings → About.

**Answers you can skim**

- The model puts the answer first and uses tables, bar charts, arrows and trees made of text where they say more than sentences. Short questions still get a short answer.
- Checks, corrections, tool calls and timings are no longer next to the answer. Press **Details** under a reply to see them, or Copy log to take everything along.

### Changed

- Core uses the same colors as Thread.
- Full access also asks before a command stops a program that the same command did not start. In a test, Core ended its own service while it cleaned up.
- When a command runs into its time limit, Core is told that everything it started was stopped and how to find the part that hangs.
- Full access still asks before commands that publish, delete outside the folder, throw away uncommitted work, change Windows, run code straight from the web or touch files with keys.
- Core covers passwords and keys in command output, and marks text in files and pages that gives orders to an AI.
- Thread only answers. It no longer creates or edits files. It can still search the web, calculate, read your attachments and test code.
- Web search is built into Thread and Core, without a button in the message box. It is on for new profiles. Switch it in Settings → Agents & tools. A profile where the web was off stays off.
- The Thread and Core switch in the message box is gone. Chats from earlier versions are in Thread.
- Your profile gains fields for Core chats. Core copies the database before it upgrades. Alpha 6 cannot open the upgraded profile.

### Faster

- Core starts the Qwen 4 profiles up to 256K with different memory settings on AMD cards. Before, long tasks dropped from more than 100 to about 40 tokens per second and stayed there. The profile files of PolyStrata stay as they are, Core uses its own copy. The safety margin for video memory is unchanged, and so are the stored values and the model.

### Fixed

- The answer check no longer reports a wrong calculation when a root has a sign in front of it.
- Code inside a sentence is readable in light mode.
- **Carry on** works after a Core task was stopped, failed or was cut off by a crash, and goes on from its saved steps.
- Lines that Core already has and that did not change are not read again. Edits no longer fail because of invisible spaces at line ends.

### Known limits

- Commands run with your Windows account and are not isolated. Read a command before you allow it.
- The second reading uses the same model as the author, so both can miss the same thing.
- In our tests this version solves coding tasks as well as the first version of the Core space, not better, and it took longer on larger ones. See the benchmarks.
- Undo after a command covers files in the chat's folder. It leaves out generated folders such as `.git`, `node_modules`, `build` and `bin`, folders that were empty, and anything outside, such as installed programs or databases on a server. When the chat's folder is a whole drive or user profile, commands are not tracked.
- Files over 10 MB and files that may hold secrets are listed after a command, but marked "no undo". The same goes for files that Core could not copy in time in a very large folder.
- A file that you or another program saves while a command runs counts as changed by that command.
- Files that a command changes do not start a check of the work.

## 0.1.0-alpha.6 · December 28, 2026

### New

**Web search**

- Press **Web** in the message box and Core can search the web and read pages, with no extra app, account or key. The first time, choose Search freely or Ask each time. It stays off until then.
- Each paragraph or list ends with a small source bubble. Press it to open the page, or to choose when there are several.
- While Core works, it shows what it is searching for or reading. Afterwards a line says whether it searched and how many pages it opened.
- Pages that did not come from you or a search always ask first. A project can block web access.
- If DuckDuckGo does not answer, Core uses Marginalia Search for ten minutes.

**Images**

- Drop, paste or add up to eight images to a message and ask about them. PNG, JPEG, WebP, GIF and BMP work, also on their own without any text. Press one to see it full size.
- The local Qwen 4 model needs one extra 0.9 GB file. Core offers to download it the first time and reloads the model once. It runs on the processor and takes no video memory.

**Files**

- Drop or add PDF, Word, Excel, PowerPoint, CSV, text, code and WAV files, several at once and up to 60 MB each. Before, Core took text files up to 250 KB and Word files up to 1.9 MB.
- Core reads scanned PDF pages with Windows text recognition, up to 40 pages per file, and turns WAV recordings into text with times.
- Short files go to the model whole. From long ones it gets the parts that fit your question, and can search the file, read a page range or query a table.
- Answers name the page, sheet or section. The reply says how much of each file was read.
- Sent messages show their files. Press one to see the text Core read.

**Dictation**

- Press the microphone or **Ctrl+D** and speak as long as you like. The text appears while you talk and joins your draft when you press Done. Esc cancels. Nothing is sent by itself.
- Speech recognition runs on the processor after one 0.5 GB download, and nothing you say leaves the PC. It replaces Windows speech recognition.
- Settings → Voice has the microphone and your own word list. Core tells you when it changed a word to your spelling.

**Memory**

- Core can remember facts and preferences between chats, and look through earlier chats when you refer to them.
- See, change, export or delete everything in Settings → Projects & memory. Choose Automatic, When I ask or Off. New and updated profiles start with Automatic.
- Core notices duplicates and outdated entries, keeps the date and source of each one, and refuses text that looks like a password, key, card or identity number.

**Answer checks**

- Core recalculates the numbers in a reply, compares its conclusions with its own tables, checks units of energy, and looks for versions and issue numbers in the pages it read. If something does not fit, the model corrects it. The reply says what was checked, corrected or left open.

**Also new**

- Core says what it is about to do before longer work, such as “Let me compare both files first”.
- Links in replies open in your browser. Before, pressing one copied it.

### Changed

**Answers**

- The answer limit is now automatic: up to half of the context, 16,384 tokens at 32K and at most 32,768. It was 2,048 tokens including thinking, so long answers stopped in the middle. Set a fixed number in Settings → Advanced if you prefer. A number you had already chosen stays.
- Less thinking for the same or better answers. Everyday questions get a short thinking limit, and thinking that goes in circles is stopped. Hard questions may think for longer, and some thinking is always kept for the final answer.
- An answer that is cut off is continued by itself. A dropped connection to the model is tried once more if nothing was shown yet.
- A reply no longer ends after a line such as “I’ll look that up”. Core asks for the answer itself.
- The model takes what you say about your own computer and software as given, even if it has not heard of it.

**Tools**

- With Web on, a reply can use up to 14 tool calls instead of 6, and 9 rounds instead of 5. Lower limits that you chose stay.
- Core remembers the tools it used. Earlier searches, pages and code runs stay in the chat’s context, so it can explain an answer and build on it. Older results are shortened when space runs low.
- The calculator takes a whole calculation at once, with named steps, combinations and permutations. It answers 397.8 where it used to answer 1989/5.
- Web pages are downloaded once in ten minutes and their text is sent once, which leaves more room for the answer. Repeated searches and tool calls are not run again.
- With Web off, Core says when an answer may be out of date.

**App**

- Network access in Settings → Privacy now applies at once. Only configured services need a restart, and they stop as soon as you leave Connected.
- Turning Web on or off also sets network access. Configured services still need Connected.
- The + menu has Add image. Reading only the text of an image is now called Text from image.
- Settings → Voice, Projects & memory and Agents & tools have new controls, and their search and the Ctrl+K commands find them.
- Helper processes for speech, files and images start when needed, stop when idle or when memory runs low, and never use video memory.
- Chat exports name the images and files of a message. Chats with a very long file cannot be exported as one file. Use a database backup for those.
- Your profile gains tables for images, files and memories. Core copies the database before it upgrades. Alpha 5 cannot open the upgraded profile.

### Fixed

- A reply that starts repeating the same line, passage or symbol is stopped, and the model writes the answer again. Before, it could fill the chat with one line.
- When a reply has used all its tool calls, the model is told to answer. Before, it could end with an announcement or with noise.
- When thinking goes in circles before anything was looked up, the model can now still use its tools. Before, it had to answer without them and could claim a search that never ran.
- When you ask Core to remember something, it saves it. If a reply claims to have saved something without doing so, Core takes the claim back.
- A finished reply is no longer marked as failed when reading the graphics memory fails afterwards.
- Files can be added while Core names a new chat.
- The reader shows, searches and copies the whole text of a long file.

### Measured

On one PC with the same model and settings, 77 of 81 benchmark runs passed, up from 66. Eight of the eleven new passes are memory tasks. A passed run took 12.2 seconds instead of 14.2 and 442 thinking tokens instead of 918, but read more input, and the first text came after 4.2 seconds instead of 3.4. [Details and weak spots](docs/BENCHMARKS.md)

### Known limits

- Long research questions with calculations can still contain a wrong sentence. Check important conclusions. In the benchmark such a question passed 1 of 3 times.
- The answer checks cover numbers, comparisons and identifiers. They do not prove that an answer is right.
- Looking up a version and asking about a short document take a few seconds longer than in Alpha 5.
- Some sites refuse automated reading or need a full browser, including Reddit and many shops. Core then tries another source. It does not read PDFs from the web.
- Reading a photo takes a few seconds, and only the first question waits for it. Core saves a smaller copy without camera location or other hidden details.
- Dictation is for English. Unusual names may need an entry in your word list. It was tested with recorded and synthetic voices, not with many real microphones.
- MP3 and other compressed audio must be saved as WAV first.
- Core stores memories, images and file text unencrypted on this PC, like chats.

## 0.1.0-alpha.5 · December 28, 2026

### New

- **Context up to 1M tokens.** Choose 64K, 128K, 256K, 400K, 512K, 768K or 1M in Settings → Models. New profiles start at 400K. Large sizes wait in system RAM, so an empty context does not take video memory. If a size cannot load, Core uses 32K and says so.
- **Core personality.** Core tells the model who it is, what it can do in this chat and today’s date. Turn it off in Settings → Profile. Your own instructions come after it.
- **New message box.** It starts as one line and grows as you type. You can write the next message while a reply is running.

### Changed

- Settings fill the window, with two columns and larger text on wide screens, and new switches, buttons and motion that follow Reduce motion.
- Chat mode in settings now says it is the same switch as Thread and Core in the message box, and what each one gives the model.
- Core waits longer for the engine to read very long prompts.

### Fixed

- The message box outline follows the keyboard focus.
- Enter during a reply keeps your draft and says why it was not sent.

### Known limits

- 400K uses about 4.6 GB of system RAM and 1M about 5.8 GB while the model is loaded. Chats write more slowly as they grow.
- 768K and 1M use sparse attention, which can miss details in questions about a whole text. Neither has been tested with a full context.
- Profiles from an earlier version keep their saved context size.
- The app and installer are unsigned, so Windows may show a warning.
- Screen readers cannot read Core’s controls yet, and Tab only reaches the message box.

## 0.1.0-alpha.4 · December 27, 2026

### New

- **Core tries windowed Python programs before calling them done.** Programs that use tkinter run in a simulated window with simulated key presses. This finds crashes. It cannot judge how a program looks or plays.

### Fixed

- A program that needs a window, a terminal or keyboard input is no longer reported as broken because the isolated checker lacks one.
- Tests inside such a program now run without starting the program itself.
- Core no longer asks permission for a check that cannot run.
- Syntax errors are found without running code, so they need no approval.
- A correction that does not match the file gets one more attempt instead of being dropped.

### Changed

- Requests for games and windowed programs use tkinter unless you name another toolkit, and no longer add tests you did not ask for. Simple requests finish sooner.

### Known limits

- Only tkinter has a simulated window. Programs that use pygame, Qt, turtle or curses are marked as not run.
- Running a check still needs your approval.
- The app and installer are unsigned, so Windows may show a warning.
- Screen readers cannot read Core’s controls yet, and Tab only reaches the message box.

## 0.1.0-alpha.3 · December 27, 2026

### New

- **Core can update itself.** Turn it on when Core asks, or in Settings → About. Core checks GitHub when it opens and every six hours, downloads a new version in the background and verifies its checksum. Choose **Restart and update** when you are ready. Setup then runs and reopens Core.
- Updates are off until you choose. The choice is separate from Offline mode.

### Fixed

- The message box no longer turns black while typing with the default renderer.
- Create and Cancel stay visible in the project form.
- The title bar stays on the Review operation page.
- Chat groups use your local date and read Today, Yesterday, Previous 7 days or the month.

### Changed

- Neutral greys replace the mint accent. Green now means a passed check or an added line.
- Buttons use quiet fills instead of strong outlines, with a thinner focus ring.

### Also new since Alpha 1

- Python approvals show the submitted code, related files and tests, with a full-page view. Changed code needs a new approval.
- Requests that ask for no files no longer create a saved workspace.
- Context shows estimated use, cap and allocation separately.
- Settings search, the effort menu, local tasks and archived chats are easier to reach.

### Known limits

- Alpha 1 and Alpha 2 cannot update themselves. Install this version once with Setup.
- The app and installer are unsigned, so Windows may show a warning.
- Screen readers cannot read Core’s controls yet, and Tab only reaches the message box.

## 0.1.0-alpha.2 · December 27, 2026

Local test build. It was not published.

## 0.1.0-alpha.1 · December 27, 2026

First private Windows alpha under the Core name.

- Native chat, project organization, source previews and a task workspace with checks and revisions.
- Local Performance Lab with provider, direct, agent and retrieval tests.
- Per-user installer, uninstall support and an isolated installation self-test.
- Bundled Python service and WebAssembly worker. The optional managed integration now targets PolyStrata poly.18.
- Existing Core profile location retained. Back up the profile before first use.

See [setup and limitations](docs/SETUP.md).
