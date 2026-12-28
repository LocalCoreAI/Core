import subprocess
import sys

import pytest
from backend.network import audit, events


def test_offline_process():
    # The documentation address must be blocked before the OS sees a connection.
    result = subprocess.run([sys.executable,"-c", """
import socket
from backend.network import enforce
enforce()
for call in (lambda:socket.create_connection(('192.0.2.1',80),.1),
             lambda:socket.getaddrinfo('blocked.invalid',443),
             lambda:socket.socket(type=socket.SOCK_DGRAM).sendto(b'test', ('192.0.2.1',9999))):
    try:
        call()
    except PermissionError:
        continue
    raise AssertionError('unexpected connection')
with socket.socket() as local:
    local.bind(('127.0.0.1',0))
    local.listen()
    with socket.create_connection(local.getsockname(),.3):
        pass
"""],timeout=5)
    assert result.returncode == 0


def test_no_destination_leaked():
    with pytest.raises(PermissionError):
        audit("socket.connect",(None,("192.0.2.1",443)))
    assert "192.0.2.1" not in str(events[-1]) and events[-1]["allowed"] is False
