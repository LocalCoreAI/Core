"""Makes pictures and short videos with a program on this PC, or with an image service the person has a key for.

ComfyUI and Stable Diffusion WebUI are found by themselves. Any other ComfyUI model works through a workflow file."""
import asyncio
import base64
from contextlib import suppress
from copy import deepcopy
import json
import os
from pathlib import Path
import random
import re
from time import monotonic, time
from typing import Annotated, Literal
from uuid import UUID, uuid4

import httpx
from pydantic import Field

from . import network
from .contracts import AppError, Contract, ImageRef
from .images import LIMIT, inspect
from .tool_registry import Tool, ToolFailure, ToolLimits

COMFY, WEBUI = "http://127.0.0.1:8188", "http://127.0.0.1:7860"
OPENAI = "https://api.openai.com/v1"
MOVIES = {".mp4": b"ftyp", ".webm": b"\x1aE\xdf\xa3"}
MOVIE_LIMIT = 300_000_000
SHAPES = {"square": (1024, 1024), "wide": (1344, 768), "tall": (768, 1344)}
ASKS = re.compile(r"\b(?:draw|paint|sketch|illustrate)\b(?! (?:up|a conclusion|conclusions|attention))|\b(?:create|make|generate|design|render|produce|give me|show me)\b.{0,60}\b(?:image|picture|photo|illustration|logo|icon|wallpaper|poster|artwork|painting|drawing|video|animation|clip)s?\b", re.I)


class Maker(Contract):
    """Something that can make a picture or video now."""
    id: str
    name: str
    kind: Literal["image", "video"] = "image"
    remote: bool = False


class Saved(Contract):
    maker: Annotated[str, Field(max_length=300)] = ""          # empty: the first one found
    video: Annotated[str, Field(max_length=300)] = ""


class Wish(Contract):
    prompt: Annotated[str, Field(min_length=1, max_length=8000, description="What to show, in rich detail: subject, setting, style, light, mood.")]
    kind: Annotated[Literal["image", "video"], Field(description="A video takes many minutes. Only when the user asks for one.")] = "image"
    shape: Literal["square", "wide", "tall"] = "square"


class Made(Contract):
    result: str
    names: list[str] = Field(default_factory=list)


# Workflows for ComfyUI ----------------------------------------------------------------------------------------------

def node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}


def checkpoint(name, prompt, size, seed):
    old = not re.search(r"xl|sd3|flux|illustrious|pony", name, re.I)
    width, height = (round(side / 2 / 64) * 64 for side in size) if old else size
    return {"4": node("CheckpointLoaderSimple", ckpt_name=name), "5": node("EmptyLatentImage", width=width, height=height, batch_size=1),
            "6": node("CLIPTextEncode", clip=["4", 1], text=prompt), "7": node("CLIPTextEncode", clip=["4", 1], text="blurry, distorted, low quality, watermark"),
            "3": node("KSampler", seed=seed, steps=28, cfg=6.5, sampler_name="euler", scheduler="normal", denoise=1.0, model=["4", 0], positive=["6", 0], negative=["7", 0], latent_image=["5", 0]),
            "8": node("VAEDecode", samples=["3", 0], vae=["4", 2]), "9": node("SaveImage", filename_prefix="Core", images=["8", 0])}


def z_image(files, prompt, size, seed):
    model, text, vae = files
    return {"1": node("UNETLoader", unet_name=model, weight_dtype="default"), "2": node("CLIPLoader", clip_name=text, type="lumina2", device="default"), "3": node("VAELoader", vae_name=vae),
            "4": node("ModelSamplingAuraFlow", shift=3.0, model=["1", 0]), "5": node("CLIPTextEncode", clip=["2", 0], text=prompt), "6": node("ConditioningZeroOut", conditioning=["5", 0]),
            "7": node("EmptySD3LatentImage", width=size[0], height=size[1], batch_size=1),
            "8": node("KSampler", seed=seed, steps=8, cfg=1.0, sampler_name="res_multistep", scheduler="simple", denoise=1.0, model=["4", 0], positive=["5", 0], negative=["6", 0], latent_image=["7", 0]),
            "9": node("VAEDecode", samples=["8", 0], vae=["3", 0]), "10": node("SaveImage", filename_prefix="Core", images=["9", 0])}


def wan(files, prompt, size, seed):
    model, text, vae = files
    width, height = (704, 1280) if size[1] > size[0] else (1280, 704)
    return {"1": node("UNETLoader", unet_name=model, weight_dtype="default"), "2": node("CLIPLoader", clip_name=text, type="wan", device="default"), "3": node("VAELoader", vae_name=vae),
            "4": node("ModelSamplingSD3", shift=8.0, model=["1", 0]), "5": node("CLIPTextEncode", clip=["2", 0], text=prompt),
            "6": node("CLIPTextEncode", clip=["2", 0], text="static, blurry, low quality, distorted, watermark, text"),
            "7": node("Wan22ImageToVideoLatent", vae=["3", 0], width=width, height=height, length=121, batch_size=1),
            "8": node("KSampler", seed=seed, steps=20, cfg=5.0, sampler_name="uni_pc", scheduler="simple", denoise=1.0, model=["4", 0], positive=["5", 0], negative=["6", 0], latent_image=["7", 0]),
            "9": node("VAEDecode", samples=["8", 0], vae=["3", 0]), "10": node("CreateVideo", images=["9", 0], fps=24.0),
            "11": node("SaveVideo", video=["10", 0], filename_prefix="Core", format="auto", codec="auto"),
            "12": node("ImageFromBatch", image=["9", 0], batch_index=0, length=1), "13": node("PreviewImage", images=["12", 0])}


# Models that Core can run without a workflow file: how the main file looks, then its text reader and its decoder.
KNOWN = (("z-image", "Z-Image", "image", r"z[_-]?image", r"qwen_?3_?4b", r"^(?:.*[\\/])?ae\.", z_image), ("wan", "Wan 2.2", "video", r"wan2[._]2.*ti2v.*5b", r"umt5", r"wan2[._]2.*vae", wan))


def choices(info: dict, kind: str, field: str) -> list[str]:
    """What a list in ComfyUI offers. Newer versions write it as COMBO with options."""
    with suppress(KeyError, TypeError, IndexError):
        first, *rest = info[kind]["input"]["required"][field]
        found = first if isinstance(first, list) else rest[0]["options"]
        return [item for item in found if isinstance(item, str)]
    return []


def workflow(raw: bytes) -> dict:
    """Checks a file from the person: the API form of a workflow."""
    try:
        graph = json.loads(raw)
    except (ValueError, RecursionError):
        raise AppError("This is not a ComfyUI workflow.", 422) from None
    if isinstance(graph, dict) and isinstance(graph.get("nodes"), list):
        raise AppError("In ComfyUI choose File, then Export (API), and use that file. The normal workflow file has no complete values.", 422)
    if not isinstance(graph, dict) or not graph or not all(isinstance(n, dict) and isinstance(n.get("class_type"), str) and isinstance(n.get("inputs"), dict) for n in graph.values()):
        raise AppError("This is not a ComfyUI workflow in API form.", 422)
    if "%prompt%" not in json.dumps(graph) and wording(graph) is None:
        raise AppError("Core found no place for your words in this workflow. Write %prompt% where they belong, then export it again.", 422)
    return graph


def wording(graph: dict):
    """The node and field that hold the description: followed back from what the sampler wants to see."""
    def back(link, seen=()):
        if not isinstance(link, list) or not link or str(link[0]) in seen or str(link[0]) not in graph:
            return None
        key = str(link[0])
        inputs = graph[key]["inputs"]
        for name in ("text", "prompt", "t5xxl", "clip_l", "value", "string"):
            if isinstance(inputs.get(name), str):
                return key, name
        for name in ("text", "prompt", "positive", "conditioning", "conditioning_1", "guider"):
            if found := back(inputs.get(name), (*seen, key)):
                return found
        return None
    for item in graph.values():
        for name in ("positive", "guider", "conditioning"):
            if found := back(item["inputs"].get(name)):
                return found
    single = [(key, "text") for key, item in graph.items() if isinstance(item["inputs"].get("text"), str)]
    return single[0] if len(single) == 1 else None


def filled(graph: dict, prompt: str, seed: int) -> dict:
    graph = deepcopy(graph)
    marked = False

    def put(value):
        nonlocal marked
        if isinstance(value, str) and "%prompt%" in value:
            marked = True
            return value.replace("%prompt%", prompt)
        return value
    for item in graph.values():
        item["inputs"] = {key: seed if key in ("seed", "noise_seed") and type(value) is int else put(value) for key, value in item["inputs"].items()}
    if not marked and (place := wording(graph)):
        graph[place[0]]["inputs"][place[1]] = prompt
    return graph


# Making them ---------------------------------------------------------------------------------------------------------

class Studio:
    def __init__(self, store, client, vault):
        self.store, self.client, self.vault = store, client, vault
        self.workflows = store.path.parent/"workflows"
        self.media = store.path.parent/"media"
        self.info: tuple[float, dict] | None = None
        self.found: tuple[float, list[Maker]] | None = None
        self.lock = asyncio.Lock()

    def saved(self) -> Saved:
        with self.store.connection() as db:
            row = db.execute("SELECT document FROM preferences WHERE name='create'").fetchone()
        return Saved.model_validate_json(row[0]) if row else Saved()

    def save(self, value: Saved):
        with self.store.connection() as db:
            db.execute("INSERT OR REPLACE INTO preferences VALUES('create',?)", (value.model_dump_json(),))

    async def json(self, method, url, **options):
        reply = await self.client().request(method, url, **options)
        reply.raise_for_status()
        return reply.json()

    async def comfy(self) -> list[Maker]:
        try:
            info = await self.json("GET", COMFY + "/object_info", timeout=httpx.Timeout(15, connect=.6))
            if not isinstance(info, dict) or "KSampler" not in info:
                return []
        except (httpx.HTTPError, ValueError):
            return []
        self.info = (monotonic(), info)
        out = []
        with suppress(OSError):
            for path in sorted(self.workflows.glob("*.json")):
                raw = path.read_text("utf-8", "replace")
                video = re.search(r'"(?:SaveVideo|SaveWEBM|VHS_VideoCombine)"', raw)
                out.append(Maker(id="workflow:" + path.stem, name=path.stem, kind="video" if video else "image"))
        for key, name, kind, *_ in KNOWN:
            if self.files(info, key):
                out.append(Maker(id="comfy:" + key, name=name, kind=kind))
        out += [Maker(id="checkpoint:" + name, name=re.sub(r"\.(?:safetensors|ckpt)$", "", name)) for name in choices(info, "CheckpointLoaderSimple", "ckpt_name")[:40]
                if not re.search(r"video|svd|ltx|audio|upscal", name, re.I)]
        return out

    @staticmethod
    def files(info, key) -> tuple | None:
        *_, main, text, vae, _ = next(item for item in KNOWN if item[0] == key)
        picked = [next((name for name in choices(info, loader, field) if re.search(rule, name, re.I)), None)
                  for loader, field, rule in (("UNETLoader", "unet_name", main), ("CLIPLoader", "clip_name", text), ("VAELoader", "vae_name", vae))]
        return tuple(picked) if all(picked) else None

    async def webui(self) -> list[Maker]:
        with suppress(httpx.HTTPError, ValueError, TypeError, KeyError):
            models = await self.json("GET", WEBUI + "/sdapi/v1/sd-models", timeout=httpx.Timeout(5, connect=.6))
            return [Maker(id="webui:" + str(item["title"])[:200], name=str(item.get("model_name") or item["title"])[:80]) for item in models[:40]]
        return []

    async def service(self) -> list[Maker]:
        key = (self.vault.read().get("keys") or {}).get(OPENAI)
        if not key or network.offline():
            return []
        with suppress(httpx.HTTPError, ValueError, KeyError, TypeError):
            models = await self.json("GET", OPENAI + "/models", headers={"authorization": "Bearer " + key}, timeout=10)
            names = sorted((item["id"] for item in models["data"] if re.match(r"(?:chatgpt|gpt)-image", item["id"]) and not re.search(r"\d{4}-\d\d-\d\d$", item["id"])), key=lambda name: [int(n) for n in re.findall(r"\d+", name)], reverse=True)
            return [Maker(id="openai:" + name, name="OpenAI " + name, remote=True) for name in names[:6]]
        return []

    async def makers(self, fresh=False) -> list[Maker]:
        async with self.lock:
            if fresh or not self.found or monotonic() - self.found[0] > 60:
                groups = await asyncio.gather(self.comfy(), self.webui(), self.service())
                self.found = monotonic(), [maker for group in groups for maker in group]
        return self.found[1]

    def pick(self, makers, kind) -> Maker | None:
        fitting = [maker for maker in makers if maker.kind == kind]
        saved = self.saved()
        wanted = saved.video if kind == "video" else saved.maker
        # A service costs money and gets the words, so it is only used after a choice.
        return next((maker for maker in fitting if maker.id == wanted), next((maker for maker in fitting if not maker.remote), None))

    async def make(self, wish: Wish, tell=lambda text: None) -> list[tuple[bytes, bytes | None, str]]:
        """Pictures as (picture, video, extension)."""
        maker = self.pick(await self.makers(), wish.kind)
        if maker is None:
            maker = self.pick(await self.makers(fresh=True), wish.kind)
        if maker is None:
            raise AppError("Core found nothing that makes " + ("videos" if wish.kind == "video" else "pictures") + ". Start ComfyUI or Stable Diffusion WebUI, or choose an image service in Settings under Images & video.", 422)
        kind, _, name = maker.id.partition(":")
        size, seed = SHAPES[wish.shape], random.randrange(2**32)
        tell(f"Creating with {maker.name}")
        try:
            if kind == "openai":
                return [(await self.openai(name, wish), None, "")]
            if kind == "webui":
                return [(await self.stable(name, wish.prompt, size, seed), None, "")]
            if self.info is None:
                await self.comfy()
            info = self.info[1] if self.info else {}
            if kind == "workflow":
                graph = filled(workflow((self.workflows/f"{name}.json").read_bytes()), wish.prompt, seed)
            elif kind == "checkpoint":
                graph = checkpoint(name, wish.prompt, size, seed)
            else:
                files = self.files(info, name)
                if not files:
                    raise AppError("The files of this model are no longer in ComfyUI.", 422)
                graph = next(item[-1] for item in KNOWN if item[0] == name)(files, wish.prompt, size, seed)
            return await self.run(graph, tell)
        except httpx.HTTPStatusError as error:
            raise AppError(refusal(error.response, maker), 502) from None
        except (httpx.HTTPError, OSError):
            self.found = None
            raise AppError(f"{maker.name} cannot be reached any more.", 503) from None
        except (KeyError, IndexError, TypeError, ValueError):
            raise AppError(f"{maker.name} gave no picture.", 502) from None

    async def openai(self, model, wish) -> bytes:
        key = (self.vault.read().get("keys") or {}).get(OPENAI, "")
        size = {"square": "1024x1024", "wide": "1536x1024", "tall": "1024x1536"}[wish.shape]
        found = await self.json("POST", OPENAI + "/images/generations", headers={"authorization": "Bearer " + key}, timeout=300, json=dict(model=model, prompt=wish.prompt, size=size))
        return base64.b64decode(found["data"][0]["b64_json"])

    async def stable(self, model, prompt, size, seed) -> bytes:
        found = await self.json("POST", WEBUI + "/sdapi/v1/txt2img", timeout=1200, json=dict(
            prompt=prompt, negative_prompt="blurry, distorted, low quality, watermark", steps=28, cfg_scale=6.5, width=size[0], height=size[1], seed=seed, override_settings={"sd_model_checkpoint": model}))
        return base64.b64decode(found["images"][0].split(",")[-1])

    async def run(self, graph, tell):
        begun = await self.json("POST", COMFY + "/prompt", json={"prompt": graph, "client_id": uuid4().hex}, timeout=30)
        key, started, done = begun["prompt_id"], monotonic(), False
        try:
            while True:
                await asyncio.sleep(.7)
                record = (await self.json("GET", f"{COMFY}/history/{key}", timeout=20)).get(key)
                if record and (record.get("outputs") or (record.get("status") or {}).get("completed") is not None):
                    break
                tell(f"Creating, {int(monotonic() - started)} s")
            done = True
            status = record.get("status") or {}
            if status.get("status_str") == "error":
                why = next((item[1].get("exception_message") for item in status.get("messages") or [] if item[0] == "execution_error"), "") or ""
                if re.search(r"out of memory|allocat", why, re.I):
                    raise AppError("There is not enough graphics memory. Unload the chat model or close a game, then try again.", 502)
                raise AppError("ComfyUI could not finish: " + " ".join(why.split())[:300], 502)
            pictures, movies = [], []
            for output in record["outputs"].values():
                for group in output.values():
                    for item in group if isinstance(group, list) else ():
                        if isinstance(item, dict) and isinstance(item.get("filename"), str):
                            (movies if Path(item["filename"]).suffix.casefold() in MOVIES else pictures).append(item)
            finals = [item for item in pictures if item.get("type") == "output"] or pictures
            if movies:
                clip = await self.view(movies[0], MOVIE_LIMIT)
                still = await self.view(pictures[0], LIMIT) if pictures else blank()
                return [(still, clip, Path(movies[0]["filename"]).suffix.casefold())]
            if not finals:
                raise ValueError
            return [(await self.view(item, LIMIT), None, "") for item in finals[:4]]
        finally:
            with suppress(httpx.HTTPError, ValueError):
                if not done:
                    await self.client().post(COMFY + "/queue", json={"delete": [key]}, timeout=5)
                    await self.client().post(COMFY + "/interrupt", json={"prompt_id": key}, timeout=5)
                # The chat model needs the graphics memory again.
                await self.client().post(COMFY + "/free", json={"unload_models": True, "free_memory": True}, timeout=5)

    async def view(self, item, limit) -> bytes:
        data = bytearray()
        async with self.client().stream("GET", COMFY + "/view", params={key: str(item.get(key) or "") for key in ("filename", "subfolder", "type")}, timeout=60) as reply:
            reply.raise_for_status()
            async for block in reply.aiter_bytes():
                data += block
                if len(data) > limit:
                    raise AppError("The result is too large for the chat. It is in the output folder of ComfyUI.", 502)
        return bytes(data)

    def keep(self, results, prompt: str) -> list[ImageRef]:
        out = []
        for picture, movie, ending in results:
            if len(picture) > LIMIT:
                raise AppError("The picture is too large for the chat.", 502)
            mime, width, height = inspect(picture)
            clip = None
            if movie is not None:
                if ending not in MOVIES or MOVIES[ending] not in movie[:16]:
                    raise AppError("The video has a format that Core does not know.", 502)
                clip = uuid4().hex + ending
                self.media.mkdir(parents=True, exist_ok=True)
                (self.media/clip).write_bytes(movie)
            image = ImageRef(id=str(uuid4()), name=" ".join(prompt.split())[:120] or "Picture", width=width, height=height, clip=clip)
            with self.store.connection() as db:
                db.execute("INSERT INTO images VALUES (?,?,?,?,?,?,datetime('now'))", (image.id, image.name, mime, width, height, picture))
            out.append(image)
        return out

    def tidy(self):
        """Videos of deleted chats."""
        with suppress(OSError):
            for path in self.media.iterdir():
                if path.suffix in MOVIES and time() - path.stat().st_mtime > 86400:
                    with self.store.connection() as db:
                        used = db.execute("SELECT 1 FROM messages WHERE document LIKE ? LIMIT 1", (f'%"{path.name}"%',)).fetchone()
                    if not used:
                        path.unlink()


def blank() -> bytes:
    """A dark still for a video that came without one."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 640, 360, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress((b"\0" + b"\x20" * 640) * 360)) + chunk(b"IEND", b"")


def refusal(reply, maker) -> str:
    with suppress(ValueError, AttributeError, TypeError):
        body = reply.json()
        if isinstance(body.get("node_errors"), dict) and body["node_errors"]:
            first = next(iter(body["node_errors"].values()))
            return "ComfyUI does not accept this workflow: " + "; ".join(str(e.get("details") or e.get("message")) for e in first.get("errors", []))[:300]
        said = body.get("error")
        said = said.get("message") if isinstance(said, dict) else said or body.get("detail")
        if said:
            return f"{maker.name} refused: {' '.join(str(said).split())[:300]}"
    return f"{maker.name} answered with error {reply.status_code}."


def tool(studio: Studio) -> Tool:
    async def run(args: Wish, context) -> Made:
        def tell(text):
            if context.state.get("progress"):
                context.state["progress"](text)
        try:
            made = await asyncio.to_thread(studio.keep, await studio.make(args, tell), args.prompt)
        except AppError as error:
            raise ToolFailure("create", str(error)) from None
        context.state.setdefault("made", []).extend(made)
        return Made(result="", names=[image.name for image in made])

    async def ready():
        makers = await studio.makers()
        return None if any(studio.pick(makers, kind) for kind in ("image", "video")) else "Start ComfyUI or Stable Diffusion WebUI, or choose an image service in Settings."
    return Tool("create_image", "Images & video", "Create a picture or short video and show it to the user. Never write a link or path to it. The user sees it under your reply.", Wish, Made, run,
                side_effects=True, limits=ToolLimits(timeout=3600, argument_bytes=40_000, result_bytes=4000), hint=ASKS, availability=ready, activity="Creating",
                feedback=lambda value: "Done. The user sees it under your reply. Do not describe it, because you cannot see it. One short sentence is enough.")


# Routes ---------------------------------------------------------------------------------------------------------------

class File(Contract):
    path: Annotated[str, Field(min_length=1, max_length=1000)]


class View(Contract):
    makers: list[Maker]
    image: str
    video: str
    workflows: list[str]


def routes(app, studio: Studio, editable):
    async def view(fresh=False) -> View:
        makers = await studio.makers(fresh)
        image, video = studio.pick(makers, "image"), studio.pick(makers, "video")
        names = sorted(path.stem for path in studio.workflows.glob("*.json")) if studio.workflows.is_dir() else []
        return View(makers=makers, image=image.id if image else "", video=video.id if video else "", workflows=names)

    @app.get("/api/create")
    async def look() -> View:
        return await view(True)

    @app.put("/api/create")
    async def choose(value: Saved) -> View:
        studio.save(value)
        return await view()

    @app.post("/api/create/workflows")
    async def add(file: File) -> View:
        editable()
        source = Path(file.path)
        if not source.is_absolute() or source.suffix.lower() != ".json":
            raise AppError("Choose the JSON file that ComfyUI exported.", 422)
        try:
            if source.stat().st_size > 5_000_000:
                raise AppError("This file is too large for a workflow.", 422)
            graph = workflow(source.read_bytes())
        except OSError:
            raise AppError("Core could not read this file.", 422) from None
        studio.workflows.mkdir(parents=True, exist_ok=True)
        name = re.sub(r'[^\w .()-]+', " ", source.stem).strip(" .")[:60] or "Workflow"
        (studio.workflows/f"{name}.json").write_text(json.dumps(graph), "utf-8")
        return await view(True)

    @app.delete("/api/create/workflows")
    async def drop(name: str) -> View:
        editable()
        path = studio.workflows/f"{name}.json"
        if path.parent != studio.workflows or path.name != f"{name}.json" or not path.is_file():
            raise AppError("This workflow does not exist.", 404)
        path.unlink()
        return await view(True)

    def stored(image: UUID):
        with studio.store.connection() as db:
            row = db.execute("SELECT name, mime, data FROM images WHERE id=?", (str(image),)).fetchone()
            clip = db.execute("SELECT json_extract(value,'$.clip') FROM messages, json_each(messages.document,'$.images') WHERE json_extract(value,'$.id')=?", (str(image),)).fetchone()
        if row is None:
            raise AppError("Image not found.", 404)
        path = studio.media/clip[0] if clip and clip[0] and re.fullmatch(r"[0-9a-f]{32}\.(?:mp4|webm)", clip[0]) else None
        return row, path

    @app.post("/api/images/{image}/play", status_code=204)
    async def play(image: UUID):
        """Opens the video in the player of the system."""
        _, path = stored(image)
        if path is None or not path.is_file():
            raise AppError("This video is no longer there.", 404)
        await asyncio.to_thread(show, path)

    @app.post("/api/images/{image}/save")
    async def keep(image: UUID) -> dict:
        row, movie = stored(image)
        folder = pictures()/"Core"
        folder.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^\w -]+", "", row["name"]).strip()[:50] or "Picture"
        ending = movie.suffix if movie else ".png" if row["mime"] == "image/png" else ".jpg"
        target, number = folder/f"{name}{ending}", 2
        while target.exists():
            target, number = folder/f"{name} {number}{ending}", number + 1
        target.write_bytes(movie.read_bytes() if movie else row["data"])
        return {"path": str(target)}


def pictures() -> Path:
    if os.name == "nt":
        import winreg
        with suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            return Path(os.path.expandvars(winreg.QueryValueEx(key, "My Pictures")[0]))
    return Path.home()/"Pictures"


def show(path: Path):
    if os.name == "nt":
        os.startfile(path)
    else:
        import subprocess
        import sys
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
