# Release notes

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
