# Set up Core

Download **Core-Setup-0.1.0-alpha.11-x64.exe** and its **.sha256** file from the [release page](https://github.com/LocalCoreAI/Core/releases/tag/v0.1.0-alpha.11). Compare the installer's SHA-256 hash with the matching line before opening it. The build is unsigned.

Close any running copy of Core. Back up the entire `%LOCALAPPDATA%\Core` profile before upgrading. Run Setup under your regular Windows account. The application installs separately in `%LOCALAPPDATA%\Programs\Core`.

## Connect a model

Core does not include a model. It uses one from a program on the same PC, or runs a model file itself. If you have none yet, Ollama is the quickest way to start.

### Ollama

1. Install [Ollama](https://ollama.com/download/windows) and download a model that can use tools. Its [model list](https://ollama.com/search?c=tools) has a filter for tools.
2. In Ollama's settings, set the context length to at least 16,384. The Core space needs 8,192 or more, and Ollama's own default can be 4,096.
3. Open Core. The start page shows **Ollama** with a **Connect** button.
4. Choose the model at the top of the window. The first message takes longer, because Ollama loads the model then.

### LM Studio

1. Install [LM Studio](https://lmstudio.ai/download), download a model marked for tool use and load it with a context of at least 16,384.
2. Start its local server in the **Developer** tab.
3. Open Core and press **Connect** next to **LM Studio**.

### A model file, without another program (new, little tested)

1. Download a model in the GGUF format, for example from [Hugging Face](https://huggingface.co/models?library=gguf). A file somewhat smaller than your graphics memory runs fastest. A larger one also uses system RAM and is slower.
2. For images, put the model's `mmproj` file into the same folder. Keep only one there.
3. In Core, press **Choose a model file** on the start page, or **Choose…** in Settings → Models.
4. If llama.cpp is missing, press **Get**. Core downloads one fixed version (Vulkan, about 31 MB) from the llama.cpp page on GitHub, checks it and keeps it in its own data folder. If you have llama.cpp already, press **I have it** and choose `llama-server.exe`.

Core starts the model together with itself and closes it at the end. llama.cpp decides how much goes to the graphics card and leaves 1 GB free. The context starts at 32K, and you can change it in Settings → Models. To go back to another program, press **Change** next to **Server**.

### llama.cpp and others

Start `llama-server` with `--jinja` and `-c 16384` or more. Core looks at ports 8080, 11434, 1234, 1337, 5001 and 8000 on this PC. For any other address, press **Enter an address** on the start page or **Change** in Settings → Models, choose **Ollama, LM Studio, other** and enter an address on this PC that ends in `/v1`. Addresses on other computers are not accepted.

### PolyStrata

This is what Core is built and tested with, using Swift Qwen4 35B A3B IQ4_XS on a Radeon RX 9070 XT. Its default address is `http://127.0.0.1:8080/v1`. Core shows it with a **Connect** button when it runs on that port.

Core can also start PolyStrata by itself. This only works with the Windows HIP builds of poly.18 and poly.19, with a matching profile and both model files. Core looks in every folder below `%USERPROFILE%\Core` whose name starts with `PolyStrata` and takes the newest version it knows, so an update can lie next to the old one. Core checks the server and engine files before it runs them. With any other version, start PolyStrata yourself.

### What works with which server

| | PolyStrata with Qwen 4 | Ollama, LM Studio, llama.cpp |
| --- | --- | --- |
| Thread: chat and files | Yes | Yes |
| Thread: web search, calculator, Python | Yes | If the model can use tools |
| Core: work in a folder | Yes | If the model can use tools and has a context of 8,192 or more |
| Images | After the image download | If the model can see images |
| Pilot | Recommended | If the model can use tools. Little tested |
| Thinking levels | Yes | On or off with Ollama, depending on the model |
| Changing the context in Core | If Core started it | Only for a model file that Core runs. Otherwise in the other program |

How well it works depends mostly on the model. Small models often make mistakes with tools and in the Core space. Ollama and llama.cpp were each tested with one small model on the processor. LM Studio has automated tests with made-up answers, but no test with the real program yet. Please [report](https://github.com/LocalCoreAI/Core/issues/new) what does not work.

### If it does not connect

- **"Core cannot reach the model server":** the program is closed, or its server is off. In LM Studio, the server is a separate switch.
- **"Core needs a context of at least 8,192 tokens":** raise the context in the program that runs the model, then load the model again.
- **"This model does not say that it can use tools":** choose another model for the Core space. Thread still works.
- **"This llama.cpp is too old for this model":** new models need a new llama.cpp. Get one from [its releases](https://github.com/ggml-org/llama.cpp/releases), unpack it and choose its `llama-server.exe`.
- **"The model runs without images":** the `mmproj` file was made for another program. Look for one made for llama.cpp.
- **Answers are very slow:** the model does not fit on the graphics card. Try a smaller one.
- **Browse saved chats without a model:** run `Core.exe --no-engine`.

## Optional downloads

Core offers these the first time you need them, shows the size and checks the file before use. Nothing is downloaded by itself.

- **Images**: 0.9 GB, for the managed Qwen 4 model. Attach an image and press Download.
- **Dictation**: 0.5 GB. Press the microphone, or open Settings → Voice. Speaking to Pilot uses it too.

PDF, Office and text files need no download. Scanned pages use the text recognition languages installed in Windows.

## Services on the internet

Open **Settings → Models**. Choose **Continue with ChatGPT** to use your plan, or pick a service under **API key** and paste a key from your account there. You can go back to a model on your PC at any time.

## Pictures and video

1. Install [ComfyUI](https://www.comfy.org/download) and start it with its usual address, 127.0.0.1:8188. Stable Diffusion WebUI also works for pictures, if you start it with `--api`.
2. In ComfyUI, load a template and let it get its models. Core knows Z-Image Turbo and ordinary checkpoints for pictures, and Wan 2.2 5B for video.
3. In Core, open **Settings → Images & video** and choose what to use. For any other model, export its workflow with **File → Export (API)** and add that file.
4. In Thread, press **+** and choose **Create image** or **Create video**.

Picture models need graphics memory. If yours is full, close the chat model first.

## Talk with Core

Press the headphones in Thread. The first time, Core offers the speech download (0.5 GB). Speak, pause, and Core answers out loud. **Interrupt** cuts an answer short. **End**, Esc or saying "goodbye" ends the conversation. Choose the voice under **Settings → Voice**.

## Connectors, plugins and skills

Open **Settings → Connectors & plugins**. Paste the address of an MCP server, its command such as `npx -y some-server`, or the JSON from its instructions. Some need Node.js or uv. Plugins and skills come from a folder, a ZIP or a Markdown file.

## Pilot (beta)

1. Load a model that can call tools. Pilot is built and tested with Qwen 4 in PolyStrata.
2. Press **Ctrl+3** or the Pilot button. Core becomes a small island at the top of the screen.
3. Type a task, or press the microphone and speak. Start with something small, such as "Open Notepad and write a shopping list".
4. Press **Esc** to stop. The arrow in the island shows the steps and options.

If Pilot hears nothing, choose the microphone under **Mic** in the island. If it is slow, close games and other programs that use the graphics card. [What Pilot can see and do](../SECURITY.md#pilot)

## Updates

Alpha 9 and older cannot find this version, because Core moved to a new address on GitHub. Install it once by hand. Your chats and settings stay. After that, Core can update itself.

- Core asks once on Home. Nothing is contacted before you choose **Turn on**. Change it later in **Settings → About**.
- When on, Core checks this repository's releases when it opens and every six hours. New versions download in the background to `%LOCALAPPDATA%\Core\updates`. This also runs in Offline mode.
- **Restart and update** closes Core, runs Setup without a window and reopens Core. Drafts are kept. The button waits while a reply, task or lab run is active. The same commands are in **Ctrl+K**.
- **Check now** works with automatic updates off. It downloads a new version if there is one.
- A file that does not match the checksum published by GitHub is deleted and never run.
- Only copies installed with Setup can update. Unpacked builds cannot.

If an update fails, Core keeps the old version and says so in **Settings → About**. You can always install by hand.

## Repair or uninstall

Run the installed executable with `--check-install`. A zero exit code means the service rejected an unauthenticated request and the isolated worker and native client passed their checks in a temporary profile. Model availability is a separate check. To repair missing files, close Core and rerun Setup. Windows Installed apps removes the application and leaves profiles, models and backups intact.

## Alpha limits

- One running instance per profile. Existing data may be upgraded. Restore a backup before downgrading. A new profile can import a local Barnum database if present.
- The app and installer are unsigned. Windows may display a publisher warning.
- Core has been tested on one PC. Other PCs and graphics cards, assistive technology, other microphones and OCR still need testing.
- Pilot is a beta. It has been tested on one PC with practice pages and a few apps. Its check for risky steps goes by known words, best in English.
- ChatGPT sign-in, API services, connectors, ComfyUI and spoken conversations were tested with stand-ins. Real ones can behave differently.
- On macOS and Linux, Core only runs from source and has not been tried by its maker.
- Review candidate code and test evidence. Passing checks only cover the cases that ran.
