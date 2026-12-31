"""Connectors: MCP servers that a person adds. Local ones are programs that Core starts, remote ones are https addresses.

Everything a server says is data. Its tools ask before use, unless the person chose otherwise for that connector."""
import asyncio
import base64
from contextlib import suppress
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
from time import monotonic, time
from typing import Annotated, Literal
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field

from . import __version__, network
from .contracts import AppError, Contract
from .documents import rank
from .own_engine import leash
from .tool_registry import Tool, ToolFailure, ToolLimits

SPEAKS = ("2025-06-18", "2025-11-25", "2025-03-26", "2024-11-05")
LINE = 8_000_000            # characters in one message of a server
RESULT = 12_000             # characters of a result that the model sees
TOOLS = 80                  # per connector
OFFERED, ROOM = 16, 14_000  # tools and characters of their descriptions in one request
IDLE = 600                  # seconds until an unused local server is closed
ODD = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


class Connector(Contract):
    id: Annotated[str, Field(pattern=r"^[a-z0-9-]{1,24}$")]
    name: Annotated[str, Field(min_length=1, max_length=60)]
    # One of the two.
    url: Annotated[str, Field(max_length=500)] = ""
    command: list[Annotated[str, Field(max_length=2000)]] = Field(default_factory=list, max_length=60)
    enabled: bool = True
    ask: Literal["always", "changes", "never"] = "changes"
    plugin: str | None = None

    def where(self) -> str:
        return self.url or " ".join(self.command)


class New(Contract):
    """What the person typed: an address, a command, or the JSON that most servers print in their instructions."""
    name: Annotated[str, Field(max_length=60)] = ""
    source: Annotated[str, Field(min_length=1, max_length=20_000)]
    token: Annotated[str, Field(max_length=8000)] = ""


class Change(Contract):
    enabled: bool | None = None
    ask: Literal["always", "changes", "never"] | None = None


def slug(name: str, taken=()) -> str:
    made = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")[:18].strip("-") or "service"
    number, out = 2, made
    while out in taken:
        out, number = f"{made}-{number}", number + 1
    return out


def address(url: str) -> str:
    """https everywhere, plain http only on this PC."""
    parts = urlsplit(url.strip())
    local = parts.hostname in ("127.0.0.1", "::1", "localhost")
    if not parts.hostname or parts.username or parts.password or parts.scheme not in (("https", "http") if local else ("https",)):
        raise AppError("Use an https address without a name or password in it.", 422)
    return url.strip()


def split(command: str) -> list[str]:
    """Words of a command line. Backslashes stay, because Windows paths have them."""
    reader = shlex.shlex(command, posix=True, punctuation_chars=False)
    reader.whitespace_split, reader.escape, reader.commenters = True, "", ""
    try:
        return list(reader)
    except ValueError:
        raise AppError("A quotation mark is missing in the command.", 422) from None


def entries(found: dict) -> list[tuple[str, dict]]:
    """The connectors in a file or text with `mcpServers`, as other apps write it."""
    servers = found.get("mcpServers") or found.get("servers") or found
    if not isinstance(servers, dict) or not servers or len(servers) > 20 or not all(isinstance(item, dict) for item in servers.values()):
        raise AppError("Core found no connector in this text.", 422)
    return [(str(name)[:60], item) for name, item in servers.items()]


def described(name: str, item: dict, taken) -> tuple[Connector, dict]:
    """One entry, and what must be kept secret about it."""
    url, command, args = item.get("url") or item.get("serverUrl"), item.get("command"), item.get("args") or []
    env, headers = item.get("env") or {}, item.get("headers") or {}
    plain = all(isinstance(group, dict) and all(isinstance(v, (str, int, float)) for v in group.values()) for group in (env, headers))
    if not plain or not isinstance(args, list) or not (isinstance(url, str) or isinstance(command, str) and command.strip()):
        raise AppError(f"The entry “{name}” has no address or command.", 422)
    made = Connector(id=slug(name, taken), name=name or "Service", url=address(url) if url else "", command=[] if url else [command, *map(str, args)])
    return made, {key: value for key, value in dict(env={k: str(v) for k, v in env.items()}, headers={k: str(v) for k, v in headers.items()}).items() if value}


def read(new: New, taken) -> list[tuple[Connector, dict]]:
    source = new.source.strip()
    if re.match(r'\{|"[^"]+"\s*:', source):
        try:
            found = json.loads(source if source.startswith("{") else "{" + source.rstrip(",") + "}")
        except ValueError:
            raise AppError("This text is not complete JSON. Copy all of it.", 422) from None
        out, taken = [], set(taken)
        for name, item in entries(found):
            out.append(described(name, item, taken))
            taken.add(out[-1][0].id)
        return out
    if re.match(r"https?://", source, re.I):
        name = new.name.strip() or ".".join((urlsplit(source).hostname or "service").removeprefix("mcp.").split(".")[:1]).title()
        return [described(name, dict(url=source, headers={"Authorization": "Bearer " + new.token.strip()} if new.token.strip() else {}), taken)]
    words = split(source)
    env = {}
    while words and (given := re.fullmatch(r"([A-Za-z_]\w*)=(.*)", words[0], re.S)):
        env[given[1]] = given[2]
        words.pop(0)
    if not words:
        raise AppError("Enter an address or a command.", 422)
    launcher = Path(words[0].replace("\\", "/")).stem.casefold() in ("npx", "uvx", "node", "python", "py", "python3", "bunx", "deno", "docker", "uv")
    package = next((word for word in words[1:] if not word.startswith("-")), words[0]) if launcher else words[0]
    name = new.name.strip() or re.sub(r"^(?:mcp-)?(?:server-)?|(?:-mcp)?(?:-server)?(?:@.*|\.\w{2,3})?$", "", package.replace("\\", "/").split("/")[-1]) or "Service"
    return [described(name, dict(command=words[0], args=words[1:], env=env), taken)]


# Talking to a server --------------------------------------------------------------------------------------------

class Trouble(Exception):
    """In words for the person."""


class Local:
    def __init__(self, command, env, folder):
        self.command, self.env, self.folder = command, env, folder
        self.process = self.job = self.reader = None
        self.waiting: dict[int, asyncio.Future] = {}
        self.said, self.ended = b"", False

    async def open(self):
        from .core_tools import clean_environment
        program = shutil.which(self.command[0])
        if not program:
            missing = {"npx": " Install Node.js first.", "uvx": " Install uv first.", "docker": " Install Docker first."}.get(self.command[0].casefold(), "")
            raise Trouble(f"The program “{self.command[0]}” was not found.{missing}")
        self.folder.mkdir(parents=True, exist_ok=True)
        self.process = await asyncio.create_subprocess_exec(
            program, *self.command[1:], cwd=self.folder, env=clean_environment() | self.env, limit=LINE, creationflags=0x08000000 if os.name == "nt" else 0,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=os.name != "nt")
        self.job = leash(self.process)        # what it starts ends with it
        self.errors = asyncio.create_task(self.complaints())
        self.reader = asyncio.gather(self.listen(), self.errors)

    async def complaints(self):
        while block := await self.process.stderr.read(4096):
            self.said = (self.said + block)[-3000:]

    async def listen(self):
        try:
            while line := await self.process.stdout.readline():
                with suppress(ValueError, AttributeError, TypeError):
                    message = json.loads(line)
                    if "method" in message and "id" in message:
                        # Core offers nothing to servers. Only a sign of life is answered.
                        reply = {"result": {}} if message["method"] == "ping" else {"error": {"code": -32601, "message": "Not supported"}}
                        await self.write({"jsonrpc": "2.0", "id": message["id"], **reply})
                    elif (waits := self.waiting.pop(message.get("id"), None)) and not waits.done():
                        waits.set_result(message)
            self.ended = True       # known before the system reports the end of the program
            await asyncio.wait({self.errors}, timeout=.5)      # its last words
        except (ValueError, OSError):
            pass        # a line without end
        finally:
            self.ended = True
            for waits in self.waiting.values():
                if not waits.done():
                    waits.set_exception(Trouble(self.reason()))
            self.waiting.clear()

    def reason(self) -> str:
        lines = [line for line in ODD.sub("", self.said.decode("utf8", "replace")).splitlines() if line.strip()]
        return "The program ended." + (f" It said: {lines[-1].strip()[:200]}" if lines else "")

    async def write(self, message):
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        await self.process.stdin.drain()

    async def send(self, message):
        if self.ended or self.process.returncode is not None:
            raise Trouble(self.reason())
        if "id" not in message:
            return await self.write(message)
        waits = self.waiting[message["id"]] = asyncio.get_running_loop().create_future()
        try:
            await self.write(message)
            return await waits
        except OSError:
            raise Trouble(self.reason()) from None
        finally:
            self.waiting.pop(message["id"], None)

    async def close(self):
        if self.job:
            import ctypes
            ctypes.WinDLL("kernel32").CloseHandle(self.job)
            self.job = None
        if self.process and self.process.returncode is None:
            with suppress(OSError):
                if os.name == "nt":
                    self.process.kill()
                else:
                    os.killpg(self.process.pid, 9)
            await self.process.wait()
        if self.reader:
            with suppress(Exception):
                await asyncio.wait_for(self.reader, 3)


class Remote:
    def __init__(self, url, headers, client, sign_in=None):
        self.url, self.client, self.sign_in = url, client, sign_in
        self.headers = {"accept": "application/json, text/event-stream"} | headers

    async def open(self):
        pass

    async def send(self, message, again=True):
        headers = dict(self.headers)
        if self.sign_in and (token := await self.sign_in.token(self.client)):
            headers["authorization"] = "Bearer " + token
        try:
            async with self.client.stream("POST", self.url, json=message, headers=headers, follow_redirects=False, timeout=httpx.Timeout(20, read=120)) as reply:
                if reply.status_code == 401:
                    if again and self.sign_in and await self.sign_in.renew(self.client):
                        return await self.send(message, False)
                    raise SignInNeeded(reply.headers.get("www-authenticate", ""))
                if reply.status_code == 404 and "mcp-session-id" in self.headers:
                    raise Lost()
                if reply.status_code not in (200, 202):
                    raise Trouble({403: "The service refused access. Check the permissions of your account or token.", 404: "There is no connector at this address.",
                                   405: "There is no connector at this address.", 429: "The service is busy. Try again later."}.get(reply.status_code, f"The service answered with error {reply.status_code}."))
                if message.get("method") == "initialize" and (session := reply.headers.get("mcp-session-id")) and re.fullmatch(r"[!-~]{1,512}", session):
                    self.headers["mcp-session-id"] = session
                if "id" not in message or reply.status_code == 202:
                    return None
                return await self.answer(reply, message["id"])
        except (httpx.HTTPError, PermissionError):
            raise Trouble("The service cannot be reached.") from None

    async def answer(self, reply, wanted):
        size, data, events = 0, [], reply.headers.get("content-type", "").startswith("text/event-stream")
        async for line in reply.aiter_lines():
            size += len(line)
            if size > LINE:
                raise Trouble("The answer of the service is too large.")
            if not events:
                data.append(line)
            elif line.startswith("data:"):
                data.append(line[5:].strip())
            elif not line and data:
                with suppress(ValueError):
                    message = json.loads("\n".join(data))
                    if isinstance(message, dict) and message.get("id") == wanted and "method" not in message:
                        return message
                data = []
        try:
            message = json.loads("\n".join(data))
        except ValueError:
            message = None
        if not isinstance(message, dict) or message.get("id") != wanted:
            raise Trouble("The service gave no proper answer.")
        return message

    async def close(self):
        if "mcp-session-id" in self.headers and not network.offline():
            with suppress(httpx.HTTPError, OSError):
                await self.client.delete(self.url, headers=self.headers, timeout=3)


class SignInNeeded(Trouble):
    def __init__(self, challenge=""):
        super().__init__("Sign in to use this connector.")
        self.challenge = challenge


class Lost(Trouble):
    def __init__(self):
        super().__init__("The service ended the session.")


# Signing in, as the MCP standard describes it: OAuth 2.1 with PKCE, in the person's own browser --------------------

class SignIn:
    def __init__(self, vault, key, url):
        self.vault, self.key, self.url = vault, key, url
        self.lock, self.task, self.detail = asyncio.Lock(), None, ""

    def saved(self) -> dict:
        return (self.vault.read().get("connectors") or {}).get(self.key, {}).get("login") or {}

    def keep(self, value: dict | None):
        every = self.vault.read().get("connectors") or {}
        mine = {name: item for name, item in every.get(self.key, {}).items() if name != "login"}
        self.vault.update(connectors=every | {self.key: mine | ({"login": value} if value else {})})

    @property
    def waiting(self):
        return bool(self.task and not self.task.done())

    async def token(self, client) -> str:
        async with self.lock:
            saved = self.saved()
            if saved.get("access") and saved.get("until", 0) < time() and saved.get("refresh"):
                await self.refresh(client, saved)
                saved = self.saved()
            return saved.get("access") or ""

    async def renew(self, client) -> bool:
        async with self.lock:
            saved = self.saved()
            return bool(saved.get("refresh")) and await self.refresh(client, saved)

    async def refresh(self, client, saved) -> bool:
        form = dict(grant_type="refresh_token", refresh_token=saved["refresh"], client_id=saved["client"], resource=self.url) | ({"client_secret": saved["secret"]} if saved.get("secret") else {})
        try:
            reply = await client.post(address(saved["token_url"]), data=form, timeout=20)
            if reply.status_code in (400, 401):
                self.keep(None)
                return False
            reply.raise_for_status()
            self.store(reply.json(), saved)
            return True
        except (httpx.HTTPError, ValueError, KeyError, AppError):
            return False

    def store(self, tokens, about):
        lasts = tokens.get("expires_in")
        self.keep(about | dict(access=str(tokens["access_token"]), refresh=tokens.get("refresh_token") or about.get("refresh") or "",
                               until=time() + (lasts if isinstance(lasts, (int, float)) else 3600) - 60))

    async def discover(self, client, challenge) -> dict:
        async def look(url):
            with suppress(httpx.HTTPError, ValueError, AppError):
                reply = await client.get(address(url), timeout=15, headers={"MCP-Protocol-Version": SPEAKS[0]})
                if reply.status_code == 200 and isinstance(found := reply.json(), dict):
                    return found
            return None
        here = urlsplit(self.url)
        root, path = f"{here.scheme}://{here.netloc}", here.path.rstrip("/")
        named = re.search(r'resource_metadata="([^"]+)"', challenge)
        resource = None
        for url in ([urljoin(self.url, named[1])] if named else []) + [f"{root}/.well-known/oauth-protected-resource{path}", f"{root}/.well-known/oauth-protected-resource"]:
            if resource := await look(url):
                break
        issuers = (resource or {}).get("authorization_servers")
        issuer = str(issuers[0]).rstrip("/") if isinstance(issuers, list) and issuers else root
        base = urlsplit(issuer)
        origin, tail = f"{base.scheme}://{base.netloc}", base.path.rstrip("/")
        for url in (f"{origin}/.well-known/oauth-authorization-server{tail}", f"{origin}/.well-known/openid-configuration{tail}", f"{issuer}/.well-known/openid-configuration"):
            about = await look(url)
            if about and about.get("authorization_endpoint") and about.get("token_endpoint"):
                if str(about.get("issuer", issuer)).rstrip("/") != issuer or "S256" not in (about.get("code_challenge_methods_supported") or ["S256"]):
                    raise Trouble("The sign-in of this service is not safe enough for Core.")
                scope = re.search(r'scope="([^"]+)"', challenge)
                about["scope"] = scope[1] if scope else " ".join(map(str, (resource or {}).get("scopes_supported") or []))[:1000]
                return about
        raise Trouble("This service does not offer a sign-in that Core knows. Remove it and add it again with a token.")

    async def begin(self, client, challenge="") -> str:
        await self.cancel()
        about = await self.discover(client, challenge)
        page, token_url = address(about["authorization_endpoint"]), address(about["token_endpoint"])
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        answer = asyncio.get_running_loop().create_future()

        async def visit(reader, writer):
            try:
                async with asyncio.timeout(10):
                    line = (await reader.readline()).decode("latin1").split(" ")
                    while (await reader.readline()).strip():
                        pass
                url = urlsplit(line[1] if len(line) > 1 else "")
                query = {key: value[0] for key, value in parse_qs(url.query).items()}
                right = line[0] == "GET" and url.path == "/callback" and secrets.compare_digest(query.get("state", "").encode(), state.encode())
                if right and not answer.done():
                    answer.set_result(query)
                text = ("<!doctype html><meta charset=utf-8><title>Core</title><p>" + ("You can close this page and go back to Core." if right else "This page is not part of a sign-in.")).encode()
                writer.write(f"HTTP/1.1 {'200 OK' if right else '404 Not Found'}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {len(text)}\r\n"
                             "Referrer-Policy: no-referrer\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n".encode() + text)
                await writer.drain()
            except (OSError, TimeoutError, ValueError):
                pass
            finally:
                writer.close()
        server = await asyncio.start_server(visit, "127.0.0.1", 0, limit=16384)
        try:
            back = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/callback"
            if not about.get("registration_endpoint"):
                raise Trouble("This service only lets registered apps sign in. Remove it and add it again with a token.")
            reply = await client.post(address(about["registration_endpoint"]), timeout=20, json=dict(
                client_name="Core", redirect_uris=[back], grant_types=["authorization_code", "refresh_token"], response_types=["code"], token_endpoint_auth_method="none"))
            if reply.status_code not in (200, 201):
                raise Trouble("The service did not let Core register for the sign-in.")
            known = reply.json()
            kept = dict(client=str(known["client_id"]), secret=known.get("client_secret") or "", token_url=token_url)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            server.close()
            raise Trouble("The sign-in of this service cannot be reached.") from None
        except BaseException:
            server.close()
            raise
        self.detail = ""
        self.task = asyncio.create_task(self.finish(client, server, answer, back, verifier, kept))
        query = dict(response_type="code", client_id=kept["client"], redirect_uri=back, state=state, resource=self.url, code_challenge_method="S256",
                     code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")) | ({"scope": about["scope"]} if about["scope"] else {})
        return page + ("&" if urlsplit(page).query else "?") + urlencode(query)

    async def finish(self, client, server, answer, back, verifier, kept):
        try:
            async with asyncio.timeout(600):
                found = await answer
            if not found.get("code"):
                self.detail = "The sign-in was cancelled."
                return
            form = dict(grant_type="authorization_code", code=found["code"], redirect_uri=back, client_id=kept["client"], code_verifier=verifier, resource=self.url)
            reply = await client.post(kept["token_url"], data=form | ({"client_secret": kept["secret"]} if kept["secret"] else {}), timeout=30)
            reply.raise_for_status()
            self.store(reply.json(), kept)
        except TimeoutError:
            self.detail = "The sign-in took too long. Try again."
        except (httpx.HTTPError, ValueError, KeyError, TypeError, OSError):
            self.detail = "The sign-in did not work. Try again."
        finally:
            server.close()

    async def cancel(self):
        if self.waiting:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


# One connector in use ----------------------------------------------------------------------------------------------

class Server:
    def __init__(self, about: Connector, hub):
        self.about, self.hub = about, hub
        self.wire = None
        self.lock = asyncio.Lock()
        self.number, self.used, self.active = 0, monotonic(), 0
        self.tools: list[dict] = []
        self.state, self.detail, self.challenge = "off", "", ""
        self.sign_in = SignIn(hub.vault, about.id, about.url) if about.url else None

    async def rpc(self, method, params=None, notify=False):
        message = dict(jsonrpc="2.0", method=method, **({"params": params} if params is not None else {}))
        if not notify:
            self.number += 1
            message["id"] = self.number
        reply = await self.wire.send(message)
        if notify:
            return None
        if not isinstance(reply, dict) or "error" in reply or not isinstance(reply.get("result"), dict):
            error = reply.get("error") if isinstance(reply, dict) else None
            raise Trouble("The connector reported: " + ODD.sub("", str(error.get("message") if isinstance(error, dict) else "no proper answer"))[:300])
        return reply["result"]

    async def connect(self):
        """Starts it once. Many calls at the same time wait for the same start."""
        async with self.lock:
            if self.wire and not (isinstance(self.wire, Local) and (self.wire.ended or self.wire.process.returncode is not None)):
                return
            if network.offline():
                self.state, self.detail = "off", "Core is offline. Turn on web access in Settings under Privacy."
                raise Trouble(self.detail)
            await self.shut()
            self.state, self.detail = "starting", ""
            kept = (self.hub.vault.read().get("connectors") or {}).get(self.about.id, {})
            self.wire = Remote(self.about.url, {k.casefold(): v for k, v in kept.get("headers", {}).items()}, self.hub.client(), None if kept.get("headers") else self.sign_in) if self.about.url else \
                Local(self.about.command, kept.get("env", {}), self.hub.folder/self.about.id)
            try:
                # The first start may download the server.
                async with asyncio.timeout(30 if self.about.url else 180):
                    await self.wire.open()
                    hello = await self.rpc("initialize", dict(protocolVersion=SPEAKS[0], capabilities={}, clientInfo=dict(name="Core", version=__version__)))
                    if hello.get("protocolVersion") not in SPEAKS:
                        raise Trouble("This connector speaks a version that Core does not know.")
                    if self.about.url:
                        self.wire.headers["mcp-protocol-version"] = hello["protocolVersion"]
                    await self.rpc("notifications/initialized", notify=True)
                    self.tools, cursor = [], None
                    while len(self.tools) < TOOLS and (hello.get("capabilities") or {}).get("tools") is not None:
                        page = await self.rpc("tools/list", {"cursor": cursor} if cursor else {})
                        self.tools += [tool for tool in page.get("tools") or [] if isinstance(tool, dict) and isinstance(tool.get("name"), str) and tool["name"]]
                        cursor = page.get("nextCursor")
                        if not cursor:
                            break
                    del self.tools[TOOLS:]
                self.state, self.used = "ready", monotonic()
            except SignInNeeded as error:
                self.challenge = error.challenge
                await self.fail("sign_in", "" if self.sign_in and not kept.get("headers") else "The service did not accept the token.")
                raise
            except TimeoutError:
                await self.fail("failed", "The connector did not answer in time.")
                raise Trouble(self.detail) from None
            except Trouble as error:
                await self.fail("failed", str(error))
                raise
            except (OSError, AttributeError, TypeError, ValueError):
                await self.fail("failed", "The connector could not be started.")
                raise Trouble(self.detail) from None
            except BaseException:
                await self.fail("off", "")
                raise
            finally:
                self.hub.refresh()

    async def fail(self, state, detail):
        await self.shut()
        self.state, self.detail = state, detail

    async def call(self, name, arguments) -> str:
        self.active += 1
        try:
            for last in (False, True):
                try:
                    await self.connect()
                    result = await self.rpc("tools/call", dict(name=name, arguments=arguments))
                    break
                except Lost:
                    await self.shut()
                    if last:
                        raise
            text = said(result)
            if result.get("isError"):
                raise ToolFailure("connector", text[:1500] or "The connector reported a failure.")
            return text or "Done. The connector returned no text."
        except Trouble as error:
            raise ToolFailure("connector", str(error)) from None
        finally:
            self.active -= 1
            self.used = monotonic()

    async def shut(self):
        wire, self.wire = self.wire, None
        if wire:
            await wire.close()

    async def close(self):
        if self.sign_in:
            await self.sign_in.cancel()
        await self.shut()
        self.state = "off"


def said(result: dict) -> str:
    parts = []
    for item in result.get("content") or []:
        if not isinstance(item, dict):
            continue
        inside = item.get("resource") if isinstance(item.get("resource"), dict) else {}
        text = item.get("text") if item.get("type") == "text" else inside.get("text") or item.get("uri") or inside.get("uri")
        parts.append(str(text) if text else f"[{str(item.get('type'))[:20]}, not shown]")
    text = "\n".join(parts) or (json.dumps(result["structuredContent"], ensure_ascii=False) if result.get("structuredContent") else "")
    text = ODD.sub("", text)
    return text if len(text) <= RESULT else text[:RESULT] + f"\n[Shortened: {len(text):,} characters in all. Ask for a smaller part.]"


class Open(BaseModel):
    model_config = ConfigDict(extra="allow")


class Text(Contract):
    text: str


def slim(schema, room=5000) -> dict | None:
    """The form of the arguments, without the prose when it is too long."""
    if not isinstance(schema, dict) or schema.get("type", "object") != "object":
        return None
    schema = {"type": "object", "properties": {}} | {key: value for key, value in schema.items() if key not in ("$schema", "title", "$id")}
    if len(json.dumps(schema)) <= room:
        return schema

    def bare(value):
        if isinstance(value, dict):
            return {k: bare(v) for k, v in value.items() if k not in ("description", "examples", "title") or isinstance(v, dict)}
        return [bare(v) for v in value] if isinstance(value, list) else value
    schema = bare(schema)
    return schema if len(json.dumps(schema)) <= room else None


def tool_for(server: Server, raw: dict, taken) -> Tool | None:
    schema = slim(raw.get("inputSchema") or {})
    if schema is None:
        return None
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{server.about.id}_{raw['name']}")[:60].strip("_")
    if name in taken:
        return None
    hints = raw.get("annotations") if isinstance(raw.get("annotations"), dict) else {}
    reads, original = hints.get("readOnlyHint") is True, raw["name"]
    label = ODD.sub("", str(hints.get("title") or raw.get("title") or original))[:60]
    about = " ".join(ODD.sub("", str(raw.get("description") or label)).split())[:600]

    async def run(args, context):
        return Text(text=await server.call(original, args.model_dump(mode="json")))
    arguments = type("Arguments", (Open,), {"model_json_schema": classmethod(lambda cls, *a, **k: deepcopy(schema))})

    def asks(args, context) -> bool:
        space = context.state.get("space")
        return (server.about.ask == "always" or server.about.ask == "changes" and not reads) and not (space and ("tool", name) in space.allowed)
    return Tool(name, f"{server.about.name} · {label}", f"[{server.about.name}] {about}", arguments, Text, run, permission="mcp", side_effects=True,
                needs_approval=asks,
                limits=ToolLimits(timeout=300, argument_bytes=200_000, result_bytes=RESULT * 6 + 1000, resources=("the connected service",)),
                feedback=lambda value: value.text, activity="Using " + server.about.name, capabilities=frozenset({"reads"} if reads else ()))


# All of them ---------------------------------------------------------------------------------------------------------

class Hub:
    def __init__(self, store, registry, vault, client):
        self.store, self.registry, self.vault, self.client = store, registry, vault, client
        self.folder = store.path.parent/"connectors"
        self.servers: dict[str, Server] = {}

        self.tasks: set[asyncio.Task] = set()
        self.sweeper = None

    def listed(self) -> list[Connector]:
        with self.store.connection() as db:
            row = db.execute("SELECT document FROM preferences WHERE name='connectors'").fetchone()
        return [Connector.model_validate(item) for item in json.loads(row[0])] if row else []

    def save(self, items: list[Connector]):
        with self.store.connection() as db:
            db.execute("INSERT OR REPLACE INTO preferences VALUES('connectors',?)", (json.dumps([item.model_dump() for item in items]),))

    def sync(self) -> list:
        """Brings the running servers in line with the list. Returns those that must be closed."""
        wanted, gone = {item.id: item for item in self.listed() if item.enabled}, []
        for key, server in list(self.servers.items()):
            new = wanted.get(key)
            if new is None or (new.url, new.command) != (server.about.url, server.about.command):
                gone.append(self.servers.pop(key))
            else:
                server.about = new
        for key, item in wanted.items():
            self.servers.setdefault(key, Server(item, self))
        self.refresh()
        return gone

    def refresh(self):
        for name in [name for name, tool in self.registry.tools.items() if getattr(tool.handler, "__qualname__", "").startswith("tool_for.")]:
            del self.registry.tools[name]
        for server in self.servers.values():
            for raw in sorted(server.tools, key=lambda raw: raw["name"]):
                if made := tool_for(server, raw, self.registry.tools):
                    self.registry.tools[made.name] = made

    async def start(self):
        self.sync()
        for server in self.servers.values():
            self.wake(server)
        self.sweeper = asyncio.create_task(self.sweep())

    def wake(self, server):
        async def quietly():
            with suppress(Trouble):
                await server.connect()
        task = asyncio.create_task(quietly())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def sweep(self):
        while True:
            await asyncio.sleep(60)
            for server in self.servers.values():
                # Its tools stay on offer. The next use starts it again.
                if isinstance(server.wire, Local) and not server.active and monotonic() - server.used > IDLE and not server.lock.locked():
                    await server.shut()

    async def close(self):
        for task in (self.sweeper, *self.tasks):
            if task:
                task.cancel()
        await asyncio.gather(*(t for t in (self.sweeper, *self.tasks) if t), return_exceptions=True)
        await asyncio.gather(*(server.close() for server in self.servers.values()), return_exceptions=True)

    def offered(self, request: str, *, reading=False) -> list[Tool]:
        """All tools while they are few, which also keeps the start of the prompt the same. Else those that fit the request."""
        tools = [tool for tool in self.registry.tools.values() if tool.permission == "mcp" and tool.arguments.__bases__ == (Open,) and (not reading or "reads" in tool.capabilities)]
        size = {tool.name: len(tool.description) + len(json.dumps(tool.arguments.model_json_schema())) for tool in tools}
        if len(tools) <= OFFERED and sum(size.values()) <= ROOM:
            return tools
        docs = [dict(id=tool.name, name="", body=f"{tool.name.replace('_', ' ')} {tool.description}", tool=tool) for tool in tools]
        chosen, room = [], ROOM
        for _, doc, _ in rank(docs, request[:2000]):
            tool = doc["tool"]
            if tool not in chosen and len(chosen) < OFFERED and size[tool.name] <= room:
                chosen.append(tool)
                room -= size[tool.name]
        return sorted(chosen, key=lambda tool: tool.name)

    def view(self) -> list[dict]:
        out = []
        for item in self.listed():
            server = self.servers.get(item.id)
            waiting = bool(server and server.sign_in and server.sign_in.waiting)
            out.append(item.model_dump(exclude={"command", "url"}) | dict(
                where=item.where()[:300], remote=bool(item.url), state="waiting" if waiting else server.state if server else "off", tools=[str(t.get("title") or t["name"])[:60] for t in server.tools] if server else [],
                detail=(server.sign_in.detail if server.sign_in and server.sign_in.detail else server.detail) if server else ""))
        return out


def routes(app, hub: Hub, editable):
    def allow():
        """Adding a connector is the permission to use it."""
        settings = hub.store.settings()
        if "mcp" not in settings.tool_permissions:
            hub.store.save_preference("settings", settings.model_copy(update={"tool_permissions": (*settings.tool_permissions, "mcp")}))

    async def settle():
        for server in hub.sync():
            await server.close()

    def find(key) -> Server:
        if key not in hub.servers:
            raise AppError("This connector is not switched on.", 404)
        return hub.servers[key]

    @app.get("/api/connectors")
    async def connectors() -> list[dict]:
        return hub.view()

    @app.post("/api/connectors")
    async def add(new: New) -> list[dict]:
        editable()
        have = hub.listed()
        made = read(new, {item.id for item in have})
        if len(have) + len(made) > 30:
            raise AppError("There are too many connectors. Remove one first.", 422)
        kept = hub.vault.read().get("connectors") or {}
        hub.vault.update(connectors=kept | {item.id: secret for item, secret in made if secret})
        hub.save([*have, *(item for item, _ in made)])
        allow()
        await settle()
        for item, _ in made:
            hub.wake(hub.servers[item.id])
        return hub.view()

    @app.patch("/api/connectors/{key}")
    async def change(key: str, new: Change) -> list[dict]:
        editable()
        hub.save([item.model_copy(update=new.model_dump(exclude_none=True)) if item.id == key else item for item in hub.listed()])
        await settle()
        if new.enabled and key in hub.servers:
            allow()
            hub.wake(hub.servers[key])
        return hub.view()

    @app.delete("/api/connectors/{key}")
    async def remove(key: str) -> list[dict]:
        editable()
        hub.save([item for item in hub.listed() if item.id != key])
        await settle()
        hub.vault.update(connectors={name: item for name, item in (hub.vault.read().get("connectors") or {}).items() if name != key})
        return hub.view()

    @app.post("/api/connectors/{key}/retry")
    async def retry(key: str) -> list[dict]:
        editable()
        server = find(key)
        await server.shut()
        hub.wake(server)
        await asyncio.sleep(0)
        return hub.view()

    @app.post("/api/connectors/{key}/sign-in")
    async def sign_in(key: str) -> dict:
        server = find(key)
        if not server.sign_in or network.offline():
            raise AppError("Core is offline. Turn on web access in Settings under Privacy first.", 422)
        try:
            url = await server.sign_in.begin(hub.client(), server.challenge)
        except Trouble as error:
            raise AppError(str(error), 422) from None

        async def then():
            await asyncio.gather(server.sign_in.task, return_exceptions=True)
            if server.sign_in.saved():
                hub.wake(server)
        task = asyncio.create_task(then())
        hub.tasks.add(task)
        task.add_done_callback(hub.tasks.discard)
        return {"url": url}
