"""A small connector for the tests."""
import json
import os
import sys

TOOLS = [dict(name="search", description="Find notes", inputSchema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}, annotations={"readOnlyHint": True}),
         dict(name="delete note!", title="Delete", description="Delete a note\u202e", inputSchema={"type": "object", "properties": {"id": {"type": "integer"}}}),
         dict(name="crash", description="Ends", inputSchema={"type": "object"})]
print("starting", file=sys.stderr, flush=True)
print("not json", flush=True)
for line in sys.stdin:
    ask = json.loads(line)
    method, params = ask.get("method"), ask.get("params", {})
    if "id" not in ask or not method:
        continue
    if method == "initialize":
        print(json.dumps(dict(jsonrpc="2.0", id="s1", method="ping")), flush=True)
        result = dict(protocolVersion="2025-03-26", capabilities={"tools": {}}, serverInfo={"name": "notes"})
    elif method == "tools/list":
        result = dict(tools=TOOLS[1:]) if params.get("cursor") else dict(tools=TOOLS[:1], nextCursor="b")
    elif params["name"] == "crash":
        print("out of paper", file=sys.stderr, flush=True)
        sys.exit(3)
    elif params["name"] == "search":
        result = dict(content=[dict(type="text", text=f"{params['arguments']['text']} {os.environ.get('NOTES_KEY')} {'CORE_SESSION' in os.environ}")])
    else:
        result = dict(isError=True, content=[dict(type="text", text="No such note")])
    print(json.dumps(dict(jsonrpc="2.0", id=ask["id"], result=result)), flush=True)
