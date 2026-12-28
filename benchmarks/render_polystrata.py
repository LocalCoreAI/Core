"""Reconstruct token IDs for benchmark-only PolyStrata requests using its local text tokenizer.

Run with the installed PolyStrata Python environment. This script does not start an engine.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace


def inline_text_only(messages):
    for message in messages:
        content = message.get("content")
        if isinstance(content, list) and any(part.get("type") not in ("text", "input_text", "output_text")
                                             for part in content if isinstance(part, dict)):
            return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terminal", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("journals", type=Path, nargs="+")
    args = parser.parse_args()
    sys.path.insert(0, str(args.terminal.resolve()))
    from serve import server

    config = json.loads(args.config.read_text(encoding="utf-8-sig"))
    token_dir = Path(config["tokenizer"])
    template_path = token_dir / "chat_template.jinja"
    template_hash = hashlib.sha256(template_path.read_bytes()).hexdigest()
    tokenizer = server.load_tokenizer(token_dir)
    template = server.ChatTemplate(template_path)
    emitted = set()
    with args.output.open("x", encoding="utf-8") as output:
        for journal in args.journals:
            with journal.open(encoding="utf-8-sig") as source:
                meta = json.loads(next(source))
                context = meta["model"].get("context")
                svc = server.Service(SimpleNamespace(max_context=context or 8192),
                                     tokenizer, template, meta["model"]["id"])
                svc.offline = True
                svc.model_arch = config.get("arch")
                svc.config_effort = config.get("reasoning_effort")
                for line in source:
                    for request in json.loads(line).get("wire_requests", []):
                        payload = request["payload"]
                        usage = (request.get("terminal") or {}).get("usage") or {}
                        expected = usage.get("input_tokens")
                        if expected is None:
                            continue
                        body = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                        fingerprint = hashlib.sha256(body.encode()).hexdigest()
                        key = (fingerprint, context, expected)
                        if key in emitted:
                            continue
                        messages = server.responses_api.input_messages(payload)
                        if not inline_text_only(messages) or server.images_of(messages):
                            raise ValueError("Only inline text benchmark requests can be reconstructed.")
                        tools, _, _ = server.responses_api.request_tools(payload)
                        if server.forced_call(payload.get("tool_choice"), tools):
                            raise ValueError("Forced tool choices are not supported in this text audit.")
                        messages, _ = server.prepare_format(server.responses_api.text_format(payload), messages,
                                                             with_tools=bool(tools))
                        options = server.responses_api.template_kwargs(payload, {"reasoning_effort": svc.effort_default()})
                        ids, _, max_new = svc.prepare(messages, tools, options, payload.get("max_output_tokens"),
                                                      req=payload)
                        output.write(json.dumps({"payload_sha256": fingerprint, "journal": journal.name,
                                                 "context": context, "template_sha256": template_hash,
                                                 "source": "local PolyStrata text reconstruction",
                                                 "reported_prompt_tokens": expected, "matches_count": len(ids) == expected,
                                                 "token_ids": ids, "rendered_tokens": tokenizer.decode(ids),
                                                 "output_after_context_limit": max_new}, ensure_ascii=False) + "\n")
                        emitted.add(key)
    print(f"Reconstructed {len(emitted)} distinct requests.")


if __name__ == "__main__":
    main()

