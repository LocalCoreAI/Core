"""Process-local egress policy for Core's Python service."""
from collections import deque
import sys
from time import time

events = deque(maxlen=64)
MODES = ("offline", "local-first", "connected")
state = {"mode": "offline", "enforced": False}


def offline():
    return state["mode"] == "offline"


def select(mode):
    """Only the signed-in desktop app reaches this. Nothing a model writes can."""
    if mode not in MODES:
        raise ValueError("Unknown network mode")
    state["mode"] = mode


def audit(event, args, offline=True):
    if event not in ("socket.connect","socket.getaddrinfo","socket.sendto","socket.sendmsg","socket.gethostbyname"):
        return
    if event in ("socket.getaddrinfo", "socket.gethostbyname"):
        host, port = args[0], None
    else:
        address = args[1]
        host, port = address[:2] if isinstance(address,tuple) else (None, None)
    local = host in ("::1","127.0.0.1",b"127.0.0.1",b"::1")
    allowed = local or not offline
    events.append(dict(at=int(time()),event=event,allowed=allowed,local=local,port=port if allowed else None))
    if not allowed:
        raise PermissionError("Core is offline. Only numeric loopback connections are permitted.")


def enforce(mode="offline"):
    select(mode)
    state["enforced"] = True
    sys.addaudithook(lambda event,args: audit(event,args,offline()))
