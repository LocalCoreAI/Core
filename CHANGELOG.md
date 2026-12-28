# Release notes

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
