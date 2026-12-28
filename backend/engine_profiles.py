"""Installed Windows Qwen4 profiles used by the launcher and the context control."""
import argparse
import json
from pathlib import Path

from .store import Store


MODEL = "qwen4-35b-a3b-ud-iq4_xs"
CONFIG = "strata-qwen4-ud-iq4_xs"
PROFILES = {8192: MODEL, 16384: MODEL + "-16k", 32768: MODEL + "-32k"}
PRESETS = tuple(k * 1024 for k in (4, 8, 16, 24, 32, 48, 64, 96, 128, 192, 256))
SUPPORTED_PROFILES = {n: PROFILES.get(n, f"{MODEL}-{n//1024}k") for n in PRESETS}
RESERVE_MIB = 768


def config_filename(tokens: int) -> str:
    return CONFIG + SUPPORTED_PROFILES[tokens].removeprefix(MODEL) + ".json"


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
        tokens = Store(args.startup).engine_context() if args.startup.is_file() else 8192
        print(config_filename(tokens if tokens in PROFILES else 8192))
