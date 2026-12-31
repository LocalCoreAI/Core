"""Installed Windows Qwen4 profiles used by the launcher and the context control."""
import argparse
import json
from contextlib import suppress
from pathlib import Path

from .store import Store


MODEL = "qwen4-35b-a3b-ud-iq4_xs"
CONFIG = "strata-qwen4-ud-iq4_xs"
PROFILES = {8192: MODEL, 16384: MODEL + "-16k", 32768: MODEL + "-32k"}
PRESETS = tuple(k * 1024 for k in (4, 8, 16, 24, 32, 48, 64, 96, 128, 192, 256, 400, 512, 768, 1024))
DEFAULT_CONTEXT = 400 * 1024
FALLBACK_CONTEXT = 32 * 1024
LARGE = tuple(k * 1024 for k in (64, 128, 256, 400, 512, 768, 1024))
EXACT_LIMIT = 512 * 1024
SUPPORTED_PROFILES = {n: PROFILES.get(n, f"{MODEL}-{n//1024}k") for n in PRESETS}
RESERVE_MIB = 768
# Free VRAM the engine leaves for Windows. 512 spills into system RAM without being faster; 1536 leaves speed unused.
LARGE_MARGIN_MIB = 1024
# With the pool, the engine keeps two margins: STRATA_WDDM_MARGIN_MIB for what other programs take, and its own reserve. This is the sum.
# It looks like idle memory, but 1536 filled the card so far that Windows moved 2 GB of the engine to system RAM: 47 tokens per second and not
# 100, measured on a 16 GB card with more of the model on it than before.
FREE_MIB = 2048


def config_filename(tokens: int) -> str:
    return CONFIG + SUPPORTED_PROFILES[tokens].removeprefix(MODEL) + ".json"


def storage_flags(tokens: int) -> list[str]:
    """Where the attention cache lives. Large sizes keep it in system RAM, so an empty chat takes no VRAM.

    The block cache is exact. Past 512K its RAM cost is too high for a 32 GB PC, so BasinKV stores
    the cache in 4 bits and reads the most relevant blocks.
    """
    if tokens <= FALLBACK_CONTEXT:
        return []
    if tokens <= EXACT_LIMIT:
        return ["--kv", "q8_0", "--kv-block-cache"]
    return ["--basinkv", "--basinkv-index", "sphere", "--basinkv-kv-quant", "wht_int4"]


# Several chats and Pilot take turns on one engine. Without this, each turn of another one is read from its first word again. All of it stays in
# RAM and never goes to a file. The engine stops keeping more when less than 2.5 GB of RAM is free.
KEEPING = ("--conversation-cache-mib", "1024", "--conversation-cache-slots", "6", "--conversation-cache-min-tokens", "512",
           "--shared-prefix-mib", "384", "--radix-prefix")


def tuned(profile: dict) -> dict:
    """The profile with settings that keep the engine fast in long tasks. Installed files stay as they are, Core starts from a copy.

    Two things made it write 40 instead of 100 to 140 tokens per second on a 16 GB Radeon under Windows. The block cache
    slows every token from about 3,000 tokens of prompt on. And as a chat grows, Windows moves about 2 GB of the engine to
    system RAM and never brings it back. With the pool the engine claims its memory once, with the same reserve, and
    divides it itself. Neither changes stored values. Settings made by hand and sizes above 256K are left alone.
    """
    args = profile.get("args")
    try:
        tokens = int(args[args.index("--max-context") + 1])
        extra = [str(arg) for arg in args]
        custom = tokens > 256 * 1024 or profile.get("backend") != "hip" or any(
            arg in ("--kv-whole", "--basinkv", "--kv-resident", "--layer-split") or (arg.startswith("--kv-block-") and arg != "--kv-block-cache") for arg in extra)
        if "--kv-block-cache" in extra:
            after = extra[extra.index("--kv-block-cache") + 1:][:1]
            custom |= bool(after) and not after[0].startswith("--")
    except (AttributeError, TypeError, ValueError, IndexError):
        return profile
    if custom:
        return profile
    changed = [arg for arg in args if arg not in ("--kv-block-cache", "--vram-pool")]
    if not any(arg.startswith(("--conversation-cache", "--shared-prefix", "--prompt-cache", "--radix", "--no-radix")) for arg in extra):
        changed += KEEPING
    changed.append("--vram-pool")
    with suppress(ValueError, IndexError, TypeError, AttributeError):
        place = changed.index("--vram-reserve-mib") + 1
        margin = int((profile.get("env") or {}).get("STRATA_WDDM_MARGIN_MIB", LARGE_MARGIN_MIB))
        # Only the values that Core and the setup write. Another one was chosen by hand.
        if int(changed[place]) in (RESERVE_MIB, LARGE_MARGIN_MIB):
            changed[place] = str(min(int(changed[place]), max(512, FREE_MIB - margin)))
    return profile if changed == args else {**profile, "args": changed}


def ram_mib(args: list[str], tokens: int) -> int | None:
    """System RAM reserved for the cache, from measured 400K loads on Windows HIP."""
    if "q8_0" in args and tokens > FALLBACK_CONTEXT:
        return round(tokens * 11.7 / 1024)
    if "--basinkv" in args and "wht_int4" in args:
        return round(tokens * 5.8 / 1024)
    return None


def add_large(terminal: Path) -> list[int]:
    """Create the missing large profiles from the installed 32K (or 8K) one. Existing files are never changed."""
    source = next((path for n in (FALLBACK_CONTEXT, 8192) if (path := terminal / config_filename(n)).is_file()), None)
    if source is None:
        return []
    try:
        base = json.loads(source.read_text(encoding="utf-8-sig"))
        if base.get("backend") != "hip" or base.get("arch") != "qwen4exp" or not base.get("model_name", "").startswith(MODEL):
            return []
        added = []
        for tokens in LARGE:
            dest = terminal / config_filename(tokens)
            if dest.exists():
                continue
            args = [flag for flag in base["args"] if flag != "--kv-whole"]
            args[args.index("--max-context") + 1] = str(tokens)
            args += storage_flags(tokens)
            config = {**base, "args": args, "args_written": args, "model_name": SUPPORTED_PROFILES[tokens],
                      "env": {**base.get("env", {}), "STRATA_WDDM_MARGIN_MIB": str(LARGE_MARGIN_MIB)},
                      "display_name": f"Qwen4 35B · {tokens // 1024}K", "log": str(dest.with_suffix(".log"))}
            staged = dest.with_suffix(".tmp")
            staged.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
            staged.replace(dest)
            added.append(tokens)
        return added
    except (OSError, ValueError, KeyError, TypeError):
        return []


def install(terminal: Path):
    base = json.loads((terminal / config_filename(8192)).read_text(encoding="utf-8-sig"))
    if base.get("model_name") != MODEL or base.get("backend") != "hip" or base.get("arch") != "qwen4exp":
        raise ValueError("Expected the Windows HIP Qwen4 configuration.")
    for tokens, model in PROFILES.items():
        config = {**base, "model_name": model, "display_name": f"Qwen4 35B · {tokens // 1024}K",
                  "env": {**base.get("env", {}), "STRATA_WDDM_MARGIN_MIB": str(RESERVE_MIB)}}
        for name in ("args", "args_written"):
            args = list(base[name])
            for flag in ("--max-context", "--vram-reserve-mib"):
                if flag in args:
                    index = args.index(flag)
                    del args[index:index + 2]
            config[name] = [flag for flag in args if flag not in ("--kv-whole", "--vram-pool")]
            config[name].extend(["--max-context", str(tokens), "--vram-reserve-mib", str(RESERVE_MIB)])
        config["log"] = str(terminal / config_filename(tokens).replace(".json", ".log"))
        dest = terminal / config_filename(tokens)
        staged = dest.with_suffix(".tmp")
        staged.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        staged.replace(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--install", type=Path, metavar="TERMINAL")
    selection.add_argument("--startup", type=Path, metavar="DATABASE")
    args = parser.parse_args()
    if args.install:
        install(args.install.resolve())
    else:
        tokens = Store(args.startup).engine_context() if args.startup.is_file() else DEFAULT_CONTEXT
        print(config_filename(tokens if tokens in SUPPORTED_PROFILES else 8192))
