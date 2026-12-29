"""The network relay: apptainer.network = relay and network.allow."""

from __future__ import annotations

import os
import select
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from walls import config as C
from walls import provision as P
from walls import relay as R
from walls.cli import walls
from walls.launch import LaunchError, build_command



# --- reading targets and requests ------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("api.anthropic.com:443", ("api.anthropic.com", 443)),
    ("API.Anthropic.COM.:443", ("api.anthropic.com", 443)),          # lower case, one trailing dot
    ("10.1.2.3:80", ("10.1.2.3", 80)),
    ("[::1]:8080", ("::1", 8080)),
    ("[2001:DB8::1]:443", ("2001:db8::1", 443)),
    ("0x7f.example.com:443", ("0x7f.example.com", 443)),              # a name: only the last part counts
    ("node12:8080", ("node12", 8080)),
])
def test_parse_target(text: str, expected: tuple) -> None:
    assert R.parse_target(text) == expected


@pytest.mark.parametrize("text", [
    "example.com", "example.com:", ":443", "example.com:0", "example.com:65536", "example.com:+443",
    "example.com:4_43", "example.com:٤٤٣", "example.com:443 ", "user@example.com:443", "*.example.com:443",
    "example.com/path:443", "example..com:443", "::1:443", "[::1]443", "[nope]:443", "1.2.3:443", "1.2.3.4.5:443",
    "example.com:443:443x", "exämple.com:443", "example.com:123456",
    # what a resolver may read as an IPv4 address: 127.0.0.1 in other writings
    "0x7f000001:443", "0X7F000001:443", "127.0.0.0x1:443", "0x7f.1:443", "0x7f.0x1.:443", "0x:443",
])
def test_parse_target_refuses(text: str) -> None:
    with pytest.raises(ValueError):
        R.parse_target(text)


def test_parse_connect() -> None:
    assert R.parse_connect(b"CONNECT example.com:443 HTTP/1.1\r\nHost: other:1") == ("example.com", 443)
    for request, status in [(b"GET http://example.com/ HTTP/1.1", 405), (b"POST / HTTP/1.1", 405),
                            (b"CONNECT example.com:443", 400), (b"CONNECT  example.com:443 HTTP/1.1", 400),
                            (b"CONNECT example.com:443 HTTP/2", 400), (b"connect example.com:443 HTTP/1.1", 400),
                            (b"CONNECT http://example.com:443/ HTTP/1.1", 400), (b"\x00\x01", 400), (b"", 400)]:
        with pytest.raises(R.Refused) as info:
            R.parse_connect(request)
        assert info.value.status == status, request


def test_proxy_address_and_no_proxy() -> None:
    plain = R.parse_proxy("http://proxy-default:3128")
    assert (plain.host, plain.port, plain.authorization) == ("proxy-default", 3128, None)
    login = R.parse_proxy("http://us%40er:pa:ss@proxy:8080/")
    assert login.authorization == "Basic dXNAZXI6cGE6c3M="          # us@er:pa:ss
    assert R.parse_proxy("proxy:3128").host == "proxy"
    with pytest.raises(R.RelayError):
        R.parse_proxy("https://proxy:3128")
    with pytest.raises(R.RelayError):
        R.parse_proxy("socks5://proxy:1080")
    assert R.bypasses_proxy("a.site.example", ".site.example,localhost")
    assert R.bypasses_proxy("site.example", "site.example:8080") and R.bypasses_proxy("x.y", "*")
    assert not R.bypasses_proxy("notsite.example", "site.example") and not R.bypasses_proxy("a.b", "")
    assert R.host_proxy({"HTTPS_PROXY": "http://p:1", "no_proxy": "x"}) == ("http://p:1", "x")
    assert R.host_proxy({"http_proxy": "http://p:1"}) == (None, "")     # the proxy for plain http does not count
    assert R.host_proxy({"ALL_PROXY": "http://a:1"}) == ("http://a:1", "")
    assert R.host_proxy({"all_proxy": "http://a:1", "https_proxy": "http://p:1"})[0] == "http://p:1"
    # an address is matched whole: no ending of it is a name
    assert not R.bypasses_proxy("93.184.216.34", "34,.34,216.34") and R.bypasses_proxy("93.184.216.34", "93.184.216.34")
    assert R.bypasses_proxy("2001:db8::1", "[2001:db8::1]") and not R.bypasses_proxy("2001:db8::1", "1")


@pytest.mark.parametrize("address,refused", [
    ("127.0.0.1", True), ("127.8.9.1", True), ("10.0.0.5", True), ("172.16.3.4", True), ("192.168.1.1", True),
    ("169.254.169.254", True), ("0.0.0.0", True), ("::1", True), ("fe80::1", True), ("fd00::1", True),
    ("::ffff:127.0.0.1", True), ("::ffff:10.0.0.1", True), ("224.0.0.1", True), ("100.64.0.1", True),
    ("93.184.216.34", False), ("2606:2800:220:1::1", False), ("8.8.8.8", False),
])
def test_addresses_the_relay_does_not_connect_to(address: str, refused: bool) -> None:
    assert bool(R.address_refusal(address)) is refused
    assert R.address_refusal("8.8.8.8", own=["8.8.8.8"]) == "an address of this host"


# --- the relay against stand-ins --------------------------------------------

class Echo:
    """A server on 127.0.0.1 that sends back what it gets, in capitals."""

    def __init__(self) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    @staticmethod
    def _one(conn: socket.socket) -> None:
        with conn:
            while True:
                data = conn.recv(4096)
                if not data:
                    return
                conn.sendall(data.upper())


class FakeProxy:
    """A stand-in for the site's proxy: notes each request, then answers as told."""

    def __init__(self, answer: bytes = b"HTTP/1.1 200 Connection established\r\n\r\n", target: int = 0) -> None:
        self.answer, self.target, self.requests = answer, target, []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            self.requests.append(data)
            conn.sendall(self.answer)
            if self.answer.startswith(b"HTTP/1.1 200") and self.target:
                onward = socket.create_connection(("127.0.0.1", self.target))
                threading.Thread(target=R._join, args=(conn, onward), daemon=True).start()
            else:
                conn.close()


def served(relay: R.Relay, tmp_path: Path) -> str:
    """Let *relay* listen on a socket file; return its path."""
    path = str(tmp_path / "s")
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(path)
    listener.listen(16)
    threading.Thread(target=relay.serve, args=(listener,), daemon=True).start()
    return path


def ask(path: str, request: bytes, then: bytes = b"") -> bytes:
    """Send *request* (and, after a 200, *then*) to the relay; return all that came back."""
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(10)
        s.connect(path)
        s.sendall(request)
        got = b""
        while b"\r\n\r\n" not in got:
            chunk = s.recv(4096)
            if not chunk:
                return got
            got += chunk
        if then and got.startswith(b"HTTP/1.1 200"):
            s.sendall(then)
            while not got.endswith(then.upper()):
                chunk = s.recv(4096)
                if not chunk:
                    break
                got += chunk
            return got
        while True:
            chunk = s.recv(4096)
            if not chunk:
                return got
            got += chunk


def test_through_the_proxy_only_what_is_on_the_list(tmp_path: Path) -> None:
    echo = Echo()
    proxy = FakeProxy(target=echo.port)
    relay = R.Relay(["allowed.example:443"], R.Proxy("127.0.0.1", proxy.port, "Basic c2VjcmV0"))
    path = served(relay, tmp_path)
    got = ask(path, b"CONNECT Allowed.Example.:443 HTTP/1.1\r\nHost: evil.example:22\r\nX-Smuggle: 1\r\n\r\n", b"hello")
    assert got.startswith(b"HTTP/1.1 200") and got.endswith(b"HELLO")
    sent = proxy.requests[0]
    # the relay's own request: the entry of the list, the login, and nothing of the box's headers
    assert sent.startswith(b"CONNECT allowed.example:443 HTTP/1.1\r\nHost: allowed.example:443\r\n")
    assert b"Proxy-Authorization: Basic c2VjcmV0" in sent and b"evil" not in sent and b"Smuggle" not in sent
    assert b"c2VjcmV0" not in got and b"Basic" not in got            # the login stays on the host
    for request in (b"CONNECT other.example:443 HTTP/1.1\r\n\r\n", b"CONNECT allowed.example:22 HTTP/1.1\r\n\r\n",
                    b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n\r\n" % echo.port, b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n"):
        answer = ask(path, request)
        assert answer.startswith(b"HTTP/1.1 403") and b"network.allow" in answer, request
    assert ask(path, b"GET http://allowed.example/ HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 405")
    assert ask(path, b"nonsense\r\n\r\n").startswith(b"HTTP/1.1 400")
    assert len(proxy.requests) == 1                                   # nothing refused went onward


def test_bytes_after_the_request_wait_for_the_connection(tmp_path: Path) -> None:
    echo = Echo()
    proxy = FakeProxy(target=echo.port)
    path = served(R.Relay(["allowed.example:443"], R.Proxy("127.0.0.1", proxy.port)), tmp_path)
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(10)
        s.connect(path)
        s.sendall(b"CONNECT allowed.example:443 HTTP/1.1\r\n\r\nearly")     # in one piece with the request
        got = b""
        while not got.endswith(b"EARLY"):
            got += s.recv(4096)
    assert got.startswith(b"HTTP/1.1 200") and b"early" not in proxy.requests[0]


def test_what_the_proxy_says_does_not_reach_the_box(tmp_path: Path) -> None:
    refusing = FakeProxy(b'HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm="site"\r\n\r\n'
                         b"<html>the site's own page</html>")
    path = served(R.Relay(["allowed.example:443"], R.Proxy("127.0.0.1", refusing.port)), tmp_path)
    got = ask(path, b"CONNECT allowed.example:443 HTTP/1.1\r\n\r\n")
    assert got.startswith(b"HTTP/1.1 502 walls relay") and b"realm" not in got and b"site's own" not in got
    # after a 200 the connection stands: what follows is the target's (a server that speaks first),
    # and the box gets walls' own status line, not the proxy's
    chatty = FakeProxy(b"HTTP/1.1 200 OK\r\nVia: the-site-proxy\r\n\r\nfirst bytes of the target")
    (tmp_path / "b").mkdir()
    path = served(R.Relay(["allowed.example:443"], R.Proxy("127.0.0.1", chatty.port)), tmp_path / "b")
    got = ask(path, b"CONNECT allowed.example:443 HTTP/1.1\r\n\r\n")
    assert got.startswith(b"HTTP/1.1 200 Connection established\r\n\r\nfirst bytes of the target") and b"Via" not in got
    # a proxy that is not there: no fallback to a direct connection
    gone = socket.socket()
    gone.bind(("127.0.0.1", 0))
    port = gone.getsockname()[1]
    gone.close()
    (tmp_path / "c").mkdir()
    echo = Echo()
    relay = R.Relay([f"127.0.0.1:{echo.port}"], R.Proxy("127.0.0.1", port))
    path = served(relay, tmp_path / "c")
    assert ask(path, b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n\r\n" % echo.port).startswith(b"HTTP/1.1 502")


def test_direct_connections_check_the_address(tmp_path: Path) -> None:
    echo = Echo()

    def resolve(host, port, type=0):
        table = {"inside.example": "127.0.0.1", "mixed.example": "93.184.216.34", "gone.example": None}
        if table.get(host, host) is None:
            raise OSError("no such name")
        found = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (table.get(host, host), port))]
        if host == "mixed.example":
            found.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", port)))
        return found

    relay = R.Relay([f"127.0.0.1:{echo.port}", f"inside.example:{echo.port}", "mixed.example:443", "gone.example:443"],
                    resolve=resolve)
    path = served(relay, tmp_path)
    # a literal address on the list is the owner's own choice
    got = ask(path, b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n\r\n" % echo.port, b"abc")
    assert got.startswith(b"HTTP/1.1 200") and got.endswith(b"ABC")
    # a name on the list that leads to this host is not
    got = ask(path, b"CONNECT inside.example:%d HTTP/1.1\r\n\r\n" % echo.port)
    assert got.startswith(b"HTTP/1.1 403") and b"does not connect to" in got
    # one private address among a name's addresses is enough to refuse
    assert ask(path, b"CONNECT mixed.example:443 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403")
    assert ask(path, b"CONNECT gone.example:443 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 502")


def test_no_proxy_goes_direct(tmp_path: Path) -> None:
    echo = Echo()
    proxy = FakeProxy()
    relay = R.Relay([f"127.0.0.1:{echo.port}"], R.Proxy("127.0.0.1", proxy.port), no_proxy="127.0.0.1")
    path = served(relay, tmp_path)
    got = ask(path, b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n\r\n" % echo.port, b"abc")
    assert got.endswith(b"ABC") and proxy.requests == []


def test_a_slow_or_long_request_and_too_many_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(R, "HEADER_DEADLINE", 0.5)
    monkeypatch.setattr(R, "MAX_CONNECTIONS", 2)
    relay = R.Relay(["allowed.example:443"])
    relay.resolve = lambda *a, **kw: (_ for _ in ()).throw(OSError("no name service in a test"))
    path = served(relay, tmp_path)
    began = time.monotonic()
    assert ask(path, b"CONNECT allowed.example:443 HTTP/1.1\r\n").startswith(b"HTTP/1.1 408")    # never completed
    assert time.monotonic() - began < 5
    long = b"CONNECT allowed.example:443 HTTP/1.1\r\n" + b"X: " + b"a" * 9000 + b"\r\n\r\n"
    assert ask(path, long).startswith(b"HTTP/1.1 400")
    # Two that send nothing hold both places; with a long deadline, so that a slow machine does not
    # free them.  A place of an earlier request may be given back a moment after its answer was read:
    # one of the two can be turned away then, and is put again.
    monkeypatch.setattr(R, "HEADER_DEADLINE", 30)

    def hold() -> socket.socket:
        s = socket.socket(socket.AF_UNIX)
        s.connect(path)
        return s

    held = [hold(), hold()]
    refused, until = b"", time.monotonic() + 20       # the relay has taken both when a third is turned away
    while not refused.startswith(b"HTTP/1.1 503") and time.monotonic() < until:
        time.sleep(0.05)
        for i, s in enumerate(held):
            if select.select([s], [], [], 0)[0]:    # it was answered: it holds no place
                s.close()
                held[i] = hold()
        time.sleep(0.05)
        refused = ask(path, b"CONNECT allowed.example:443 HTTP/1.1\r\n\r\n")
    assert refused.startswith(b"HTTP/1.1 503")
    for s in held:
        s.close()
    answer, until = refused, time.monotonic() + 10    # and the places come back when the two are gone
    while answer.startswith(b"HTTP/1.1 503") and time.monotonic() < until:
        time.sleep(0.05)
        answer = ask(path, b"CONNECT other.example:443 HTTP/1.1\r\n\r\n")
    assert answer.startswith(b"HTTP/1.1 403")


def test_refused_connections_left_open_do_not_hold_up_the_relay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A box that opens many connections and never reads: a new request is still answered at once."""
    monkeypatch.setattr(R, "MAX_CONNECTIONS", 1)
    monkeypatch.setattr(R, "MAX_REFUSALS", 2)
    monkeypatch.setattr(R, "HEADER_DEADLINE", 30)
    relay = R.Relay(["allowed.example:443"])
    path = served(relay, tmp_path)
    stuck = []
    for _ in range(8):                              # one takes the place, the others are turned away or closed
        s = socket.socket(socket.AF_UNIX)
        s.connect(path)
        try:
            s.sendall(b"CONNECT allowed.example:443 HTTP/1.1\r\n")
        except OSError:                             # closed already, without a word
            pass
        stuck.append(s)
    began = time.monotonic()
    try:
        answer = ask(path, b"CONNECT other.example:443 HTTP/1.1\r\n\r\n")
    except OSError:                                 # closed without a word: enough are being told already
        answer = b""
    assert time.monotonic() - began < 3             # not after the seconds each refusal may take
    assert answer == b"" or answer.startswith(b"HTTP/1.1 503")
    for s in stuck:
        s.close()
    answer, until = b"", time.monotonic() + 10        # and it serves again when they are gone
    while not answer.startswith(b"HTTP/1.1 403") and time.monotonic() < until:
        time.sleep(0.05)
        try:
            answer = ask(path, b"CONNECT other.example:443 HTTP/1.1\r\n\r\n")
        except OSError:
            answer = b""
    assert answer.startswith(b"HTTP/1.1 403")


# --- what the review of the relay found (2026-12-12) -------------------------

def test_entries_with_a_zone_or_other_characters_are_refused() -> None:
    for bad in ("[fe80::1%eth0]:443", "[fe80::1%x\r\nX: y]:443", "a b.example:443", "a.example:443\n", "a.example :443"):
        with pytest.raises(ValueError):
            R.check_entry(bad)


def test_addresses_that_carry_another_are_checked_as_that_one() -> None:
    for inner in ("64:ff9b::7f00:1", "64:ff9b::a00:1", "::10.0.0.1", "::127.0.0.1", "fec0::1", "2002:7f00:1::1",
                  "2002:c0a8:101::1", "::ffff:10.1.2.3"):
        assert R.address_refusal(inner), inner
    assert R.address_refusal("64:ff9b::5db8:d822", own=["93.184.216.34"]) == "an address of this host"
    for public in ("93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946", "::ffff:93.184.216.34"):
        assert R.address_refusal(public) is None, public
    assert all(":" in a or a.count(".") == 3 for a in R.own_addresses())


def test_the_relay_goes_on_when_no_thread_can_be_started(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    relay = R.Relay(["allowed.example:443"])
    path = served(relay, tmp_path)
    real, failed = threading.Thread.start, []

    def start(self):
        if self._target == relay._handle and not failed:
            failed.append(1)
            raise RuntimeError("can't start new thread")
        return real(self)

    monkeypatch.setattr(threading.Thread, "start", start)
    try:
        first = ask(path, b"CONNECT other.example:443 HTTP/1.1\r\n\r\n")
    except OSError:
        first = b""
    assert failed and first == b""                  # that one was dropped
    assert ask(path, b"CONNECT other.example:443 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403")
    until = time.monotonic() + 5                    # and its place was given back
    while relay._slots._value != R.MAX_CONNECTIONS and time.monotonic() < until:
        time.sleep(0.05)
    assert relay._slots._value == R.MAX_CONNECTIONS


def test_an_address_family_the_host_lacks_is_passed_over(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    echo = Echo()
    infos = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:4700::1111", echo.port, 0, 0)),
             (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", echo.port))]
    relay = R.Relay([f"127.0.0.1:{echo.port}"], resolve=lambda *a, **kw: infos)
    real = socket.socket

    def no_v6(family=socket.AF_INET, *args, **kw):
        if family == socket.AF_INET6:
            raise OSError(97, "Address family not supported by protocol")
        return real(family, *args, **kw)

    monkeypatch.setattr(R.socket, "socket", no_v6)
    sock, first = relay._direct("127.0.0.1", echo.port, True), b""
    sock.close()


def test_what_the_target_says_right_after_the_proxy_s_answer_reaches_the_box(tmp_path: Path) -> None:
    """A server that speaks first (ssh): its first bytes can come in one piece with the proxy's 200."""
    proxy = socket.socket()
    proxy.bind(("127.0.0.1", 0))
    proxy.listen(1)

    def serve() -> None:
        conn, _ = proxy.accept()
        conn.recv(4096)
        conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\nSSH-2.0-banner\r\n")
        conn.close()

    threading.Thread(target=serve, daemon=True).start()
    relay = R.Relay(["git.example:22"], R.Proxy("127.0.0.1", proxy.getsockname()[1]))
    got = ask(served(relay, tmp_path), b"CONNECT git.example:22 HTTP/1.1\r\n\r\n")
    assert got == b"HTTP/1.1 200 Connection established\r\n\r\nSSH-2.0-banner\r\n"


# --- the relay as a process -------------------------------------------------

def test_the_process_serves_and_ends_with_its_pipe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    echo = Echo()
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    secret = "http://user:hunter2@127.0.0.1:9"
    running = R.start([f"127.0.0.1:{echo.port}"], {"https_proxy": secret, "no_proxy": "127.0.0.1"})
    try:
        sock = running.run / R.SOCKET_NAME
        assert sock.exists() and sorted(p.name for p in running.run.iterdir()) == [R.SOCKET_NAME]
        assert (running.folder.stat().st_mode & 0o777) == 0o700
        client = running.bin / "walls-net"
        assert client.read_text().startswith("#!/usr/bin/perl") and "relay.sock" in client.read_text()
        # the login is in no command line and no environment of the relay
        pid = running.process.pid
        assert b"hunter2" not in Path(f"/proc/{pid}/cmdline").read_bytes()
        try:
            assert b"hunter2" not in Path(f"/proc/{pid}/environ").read_bytes()
        except PermissionError:
            pass                            # the relay is not dumpable (ghread.harden): not even its owner reads it
        got = ask(str(sock), b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n\r\n" % echo.port, b"abc")
        assert got.startswith(b"HTTP/1.1 200") and got.endswith(b"ABC")
        assert ask(str(sock), b"CONNECT 127.0.0.1:1 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403")
        os.close(running.pipe)                      # what happens when walls is gone, however it went
        running.pipe = -1
        assert running.process.wait(10) == 0 and not sock.exists()
    finally:
        folder = running.folder
        running.close()
    assert not folder.exists()


def test_start_refuses_what_it_cannot_use(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    with pytest.raises(R.RelayError, match="not host:port"):
        R.start(["*.example.com:443"], {})
    with pytest.raises(R.RelayError, match="http:// proxy only"):
        R.start(["example.com:443"], {"https_proxy": "socks5://proxy:1080"})
    with pytest.raises(R.RelayError, match="a box can reach"):
        R.make_folder(avoid=[str(tmp_path), "/tmp"])
    assert list(tmp_path.iterdir()) == []           # nothing left behind by the refusals


# --- the setting and the launch ---------------------------------------------

@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    home = tmp_path / "home"
    proj = tmp_path / "shared" / "proj"
    proj.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WALLS_HOME", str(home / ".walls"))
    monkeypatch.chdir(proj)
    return {"home": home, "proj": proj}


def launch(env: dict, raw: dict, environ: dict | None = None, **kw):
    cfg = C.effective({"mounts": {"workdir": "/work"}, **raw}, str(env["proj"]))
    base = {"HOME": str(env["home"]), "PATH": "/usr/bin"}
    return build_command(cfg, env["proj"], apptainer="apptainer", aliases=[], host_prompt="",
                         environ={**base, **(environ or {})}, **kw)


def test_the_settings(env: dict) -> None:
    assert not {"apptainer.network", "network.allow"} & C.GLOBAL_ONLY_KEYS and C.DEFAULTS["network"]["allow"] == []
    run = CliRunner().invoke
    # one folder: its hosts add to those for all folders
    assert run(walls, ["config", "add", "network.allow", "example.com:443"]).exit_code == 0
    assert C.effective(C.load_raw(), None)["network"]["allow"] == []
    assert C.effective(C.load_raw(), os.getcwd())["network"]["allow"] == ["example.com:443"]
    assert run(walls, ["config", "unset", "network.allow"]).exit_code == 0
    assert run(walls, ["config", "add", "network.allow", "*.example.com:443", "--global"]).exit_code != 0
    assert run(walls, ["config", "add", "network.allow", "example.com", "--global"]).exit_code != 0
    said = run(walls, ["config", "set", "apptainer.network", "relay", "--global"])
    assert said.exit_code == 0 and "empty now" in said.output and "job it submits has none" in said.output
    assert run(walls, ["config", "add", "network.allow", "api.anthropic.com:443", "--global"]).exit_code == 0
    said = run(walls, ["config", "set", "apptainer.network", "relay", "--global"])
    assert "api.anthropic.com:443" in said.output
    assert C.effective(C.load_raw(), str(env["proj"]))["network"]["allow"] == ["api.anthropic.com:443"]


def test_a_box_with_the_relay(env: dict) -> None:
    raw = {"apptainer": {"network": "relay"}, "shell": {"env_pass": ["https_proxy"]}}
    host = {"https_proxy": "http://user:secret@proxy:3128", "HTTP_PROXY": "http://proxy:3128", "no_proxy": "site"}
    box = launch(env, raw, host, net_bin="/t/n/bin", net_run="/t/n/run", command=["true"])
    at = box.argv.index("--net")
    assert box.argv[at:at + 3] == ["--net", "--network", "none"]
    assert f"/t/n/run:{R.RUN_IN_BOX}:ro" in box.argv and f"/t/n/bin:{R.BIN_IN_BOX}:ro" in box.argv
    image = box.argv.index(str(box.image))
    assert box.argv[image + 1:image + 4] == ["perl", f"{R.BIN_IN_BOX}/walls-net", "bash"]
    assert "perl" not in box.box_argv
    prefixed = {k: v for k, v in box.env().items() if "proxy" in k.lower()}
    assert prefixed == {f"APPTAINERENV_{k}": v for k, v in R.BOX_ENV.items()}       # the relay's, none of the host's
    assert "secret" not in " ".join(box.argv) + " ".join(box.env().values())
    assert not any("login" in w for w in box.warnings)                           # the relay uses it; nothing is lost
    interactive = launch(env, raw, host, net_bin="/t/n/bin", net_run="/t/n/run")
    at = interactive.argv.index(str(interactive.image))
    assert interactive.argv[at + 1:at + 4] == ["perl", f"{R.BIN_IN_BOX}/walls-net", "bash"]


def test_public_github_counts_in_a_box_with_the_relay_only(env: dict) -> None:
    listed = ["raw.githubusercontent.com:443", "pypi.org:443"]
    raw = {"github": {"read": "public"}, "network": {"allow": listed}}
    box = launch(env, {**raw, "apptainer": {"network": "relay"}}, net_bin="/b", net_run="/r", command=["true"])
    assert any(k.endswith("GIT_SSL_CAINFO") for k in box.env())
    for network in ("host", "none"):
        box = launch(env, {**raw, "apptainer": {"network": network}}, command=["true"])
        assert not [k for k in box.env() if k.endswith(("GIT_SSL_CAINFO", "GH_TOKEN"))], network
    with pytest.raises(LaunchError, match="github.read is on"):
        launch(env, {"github": {"read": "own"}, "apptainer": {"network": "none"}}, command=["true"])


def test_without_a_relay_such_a_box_has_no_network(env: dict) -> None:
    """What the box of a job gets (R5), and every box walls starts for itself."""
    box = launch(env, {"apptainer": {"network": "relay"}}, {"https_proxy": "http://proxy:3128"}, command=["true"])
    assert "--net" in box.argv and "perl" not in box.argv and "/walls/net" not in " ".join(box.argv)
    assert not [k for k in box.env() if "proxy" in k.lower()]


def test_refused_with_shared_processes_and_with_network_arguments(env: dict) -> None:
    with pytest.raises(LaunchError, match="share the host's processes"):
        launch(env, {"apptainer": {"network": "relay", "private_pid": False}}, net_bin="/b", net_run="/r")
    with pytest.raises(LaunchError, match="'relay'.*cannot be combined"):
        launch(env, {"apptainer": {"network": "relay", "extra_args": ["--network", "bridge"]}})


def test_check_says_what_boxes_reach(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("https_proxy", "http://proxy:3128")
    cfg = C.effective({"apptainer": {"network": "relay"}}, str(env["proj"]))
    ok, text = (check := P._listener_check(cfg)).ok, check.line
    assert ok is None and "empty list" in text
    cfg = C.effective({"apptainer": {"network": "relay"}, "network": {"allow": ["a.example:443"]}}, str(env["proj"]))
    ok, text = (check := P._listener_check(cfg)).ok, check.line
    assert "a.example:443" in text and "through the proxy" in text and "job has no network" in text
    # a list without what Claude Code needs to log in and update is said so, as a warning
    assert ok is None and "the list lacks api.anthropic.com:443" in text and "walls net allow claude" in text
    from walls import presets
    whole = C.effective({"apptainer": {"network": "relay"},
                         "network": {"allow": list(presets.PRESETS["claude"].entries)}}, str(env["proj"]))
    ok, text = (check := P._listener_check(whole)).ok, check.line
    assert ok is True and "walls net allow" not in text
    monkeypatch.setenv("https_proxy", "socks5://proxy:1080")
    assert P._listener_check(cfg)[0] is False
    cfg = C.effective({"apptainer": {"network": "relay", "private_pid": False}}, str(env["proj"]))
    assert P._listener_check(cfg)[0] is False
    cfg = C.effective({"network": {"allow": ["a.example:443"]}}, str(env["proj"]))
    monkeypatch.setattr(P, "own_listeners", lambda: [])
    assert "count only with 'relay'" in P._listener_check(cfg)[1]


def test_downloads_run_under_the_relay_and_hosts_the_list_lacks_are_asked_for(env: dict, monkeypatch) -> None:
    from walls import cli, presets
    from walls import provision as P

    run = CliRunner().invoke
    run(walls, ["config", "set", "apptainer.network", "relay", "--global"])
    started, ran = [], []
    monkeypatch.setattr(cli, "_start_relay", lambda cfg, cwd, build, dry: started.append(
        (list(cfg["network"]["allow"]), cwd)) or {"net_bin": "/n/bin", "net_run": "/n/run"})
    monkeypatch.setattr(P, "install_claude", lambda cfg, **kw: ran.append(kw) or 0)
    monkeypatch.setattr(P, "update_claude", lambda cfg, **kw: ran.append(kw) or 3)
    monkeypatch.setattr(P, "claude_installed", lambda cfg, user=None: bool(ran))
    need = [e for e in presets.PRESETS["claude"].entries if e not in presets.OPTIONAL]
    # an empty list: the hosts are named and asked for, default no
    no = run(walls, ["claude", "install"], input="\n")
    assert no.exit_code != 0 and "lacks: " + ", ".join(need) in no.output and "walls net allow claude" in no.output
    assert "earlier box may have written" in no.output and not started and not ran
    yes = run(walls, ["claude", "install"], input="y\n")
    assert yes.exit_code == 0 and started[-1][0] == need and os.path.basename(started[-1][1]).startswith("_walls-admin")
    assert ran == [{"net_bin": "/n/bin", "net_run": "/n/run"}]
    assert C.effective(C.load_raw(), None)["network"]["allow"] == []         # for this one box: nothing was written
    # the preset on the list: no question, the box has the list as it is
    assert run(walls, ["net", "allow", "claude", "other.example", "--yes", "--global"]).exit_code == 0
    quiet = run(walls, ["claude", "install"])
    assert quiet.exit_code == 0 and "Let this one box" not in quiet.output and "other.example:443" in started[-1][0]
    # a failure under the relay says what was refused meanwhile, as data, and the two ways on
    log = R.log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    import json, time
    from walls import provision
    row = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "target": "moved.example:443", "status": 403,
           "folder": C.folder_key(str(provision.admin_dir(C.effective(C.load_raw(), os.getcwd())))),   # of this folder's home
           "reason": R.NOT_LISTED}
    other = dict(row, folder="/some/other/box", target="elsewhere.example:443")
    real_update = lambda cfg, **kw: (open(log, "a").write(json.dumps(row) + "\n" + json.dumps(other) + "\n"), 3)[1]
    monkeypatch.setattr(P, "update_claude", real_update)
    failed = run(walls, ["claude", "update"])
    assert failed.exit_code == 3 and "not on the list: moved.example:443" in failed.output
    assert "elsewhere.example" not in failed.output                           # another box's refusal meanwhile
    assert "upgrade walls, or run 'walls claude update --with-network'" in failed.output
    # the whole network for one box still takes the flag and a yes
    assert run(walls, ["claude", "install", "--with-network"], input="n\n").exit_code != 0



def test_the_relay_s_folder_is_kept_out_of_everything_the_box_gets_mounted(env: dict, monkeypatch: pytest.MonkeyPatch,
                                                                            tmp_path: Path) -> None:
    """Mounts of the configuration and read-only ones count, not only the walled folder: a box (or a
    job's box, which has the same mounts and no network) must not find the socket."""
    from walls import broker as B
    from walls import cli

    data, ref = tmp_path / "data", tmp_path / "ref"
    data.mkdir()
    ref.mkdir()
    cfg = C.effective({"mounts": {"workdir": "/work", "rw": [str(data)], "ro": [str(ref)]},
                       "apptainer": {"network": "relay"}, "network": {"allow": ["a.example:443"]}}, str(env["proj"]))
    seen = {}

    def start(allow, environ, avoid=(), log=None, box_folder="", github=None):
        seen["avoid"] = list(avoid)
        seen["log"], seen["folder"] = log, box_folder
        raise R.RelayError("stopped here by the test")

    def build(**kw):
        kw.pop("relay", None)
        return build_command(cfg, env["proj"], apptainer="apptainer",
                             environ={"HOME": str(env["home"]), "PATH": "/usr/bin"}, **kw)

    monkeypatch.setattr(R, "start", start)
    # no image: that is said, and not that the image has no perl
    monkeypatch.setattr(B, "image_has_perl", lambda *a, **kw: False)
    with pytest.raises(LaunchError, match="ubuntu.sif not found; run 'walls image pull'"):
        cli._start_relay(cfg, str(env["proj"]), build, False)
    image = build(command=("true",), aliases=[], host_prompt="").image
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_text("")
    monkeypatch.setattr(B, "image_has_perl", lambda *a, **kw: True)
    with pytest.raises(LaunchError, match="stopped here"):
        cli._start_relay(cfg, str(env["proj"]), build, False)
    assert {str(data), str(ref), str(env["proj"])} <= set(seen["avoid"])
    assert seen["log"] == env["home"] / ".walls/net/relay.log" and seen["folder"] == C.folder_key(env["proj"])
    # and with a temporary folder inside a mount, no folder is made there
    monkeypatch.undo()
    monkeypatch.setenv("TMPDIR", str(ref / "tmp"))
    (ref / "tmp").mkdir()
    made = R.make_folder([str(ref)])
    assert not str(made).startswith(str(ref))
    import shutil
    shutil.rmtree(made)
    # an image without perl: said before anything is started
    monkeypatch.setattr(B, "image_has_perl", lambda *a, **kw: False)
    with pytest.raises(LaunchError, match="has no perl"):
        cli._start_relay(cfg, str(env["proj"]), build, False)


# --- the log of what was refused -------------------------------------------------

def test_refusals_are_recorded_and_connections_are_not(tmp_path: Path) -> None:
    echo = Echo()
    log = R.Log(tmp_path / "net" / "relay.log", "/the/walled/folder")
    def resolve(host, port, **kw):
        if host != "127.0.0.1":
            raise OSError("no name service in a test")
        return socket.getaddrinfo(host, port, **kw)

    relay = R.Relay([f"127.0.0.1:{echo.port}", "gone.example:443"], log=log, resolve=resolve)
    path = served(relay, tmp_path)
    assert ask(path, b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n\r\n" % echo.port, b"abc").endswith(b"ABC")   # carried out
    for _ in range(3):                                               # the same refusal three times: one line
        assert ask(path, b"CONNECT GitHub.com.:443 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403")
    ask(path, b"CONNECT github.com:22 HTTP/1.1\r\n\r\n")
    ask(path, b"CONNECT [2001:db8::1]:443 HTTP/1.1\r\n\r\n")
    ask(path, b"GET http://plain.example/secret-path?token=abc HTTP/1.1\r\n\r\n")       # plain http: no target kept
    ask(path, b"CONNECT bad host name with spaces HTTP/1.1\r\n\r\n")
    ask(path, b"CONNECT gone.example:443 HTTP/1.1\r\n\r\n")                             # allowed, not reached
    entries = R.read_log(log.path)
    assert [(e["target"], e["status"]) for e in entries] == [
        ("github.com:443", 403), ("github.com:22", 403), ("[2001:db8::1]:443", 403), ("", 405), ("", 400),
        ("gone.example:443", 502)]
    assert all(e["folder"] == "/the/walled/folder" and e["time"][:2] == "20" for e in entries)
    text = log.path.read_text()
    assert "secret-path" not in text and "token" not in text and "spaces" not in text and "127.0.0.1" not in text
    assert (log.path.stat().st_mode & 0o777) == 0o600 and (log.path.parent.stat().st_mode & 0o777) == 0o700


def test_a_box_cannot_fill_the_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(R, "MAX_LOGGED", 5)
    log = R.Log(tmp_path / "relay.log", "/f")
    for n in range(50):
        log.note(f"host{n}.example:443", 403, "not on the list (network.allow)")
    entries = R.read_log(log.path)
    assert len(entries) == 6 and entries[-1]["target"] == "" and "not recorded" in entries[-1]["reason"]
    # the file is moved aside when it is large, and one old copy is kept and read
    monkeypatch.setattr(R, "MAX_LOG", 200)
    other = R.Log(tmp_path / "relay.log", "/g")
    other.note("late.example:443", 403, "not on the list (network.allow)")
    assert (tmp_path / "relay.log.1").exists() and len(R.read_log(log.path)) == 7
    assert [e["target"] for e in R.read_log(log.path)][-1] == "late.example:443"
    # a log that cannot be written is done without, and a link in its place is not followed
    (tmp_path / "elsewhere").write_text("")
    (tmp_path / "linked.log").symlink_to(tmp_path / "elsewhere")
    R.Log(tmp_path / "linked.log").note("a.example:443", 403, "x")
    (tmp_path / "file").write_text("")
    R.Log(tmp_path / "file" / "relay.log").note("a.example:443", 403, "x")      # its folder cannot be made
    assert (tmp_path / "elsewhere").read_text() == ""


def test_the_process_writes_the_log_and_walls_net_log_shows_it(env: dict, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    running = R.start(["allowed.example:443"], {}, log=R.log_path(), box_folder=C.folder_key(env["proj"]))
    try:
        sock = str(running.run / R.SOCKET_NAME)
        assert ask(sock, b"CONNECT other.example:443 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403")
    finally:
        running.close()
    assert R.log_path() == env["home"] / ".walls/net/relay.log"
    (entry,) = R.read_log()
    assert entry["target"] == "other.example:443" and entry["folder"] == C.folder_key(env["proj"])
    shown = CliRunner().invoke(walls, ["net", "log"])
    assert shown.exit_code == 0 and "403  other.example:443  not on the list" in shown.output
    assert CliRunner().invoke(walls, ["net", "log", "--here"]).output == shown.output
    # what a box put there is printed without anything a terminal acts on
    with open(R.log_path(), "a") as fh:
        fh.write('{"time": "t", "folder": "/x", "target": "evil\\u001b]0;title\\u0007:1", "status": 403, "reason": "r"}\n')
    out = CliRunner().invoke(walls, ["net", "log"]).output
    assert "\x1b" not in out and "\x07" not in out and "evil?" in out
    monkeypatch.chdir(tmp_path)
    assert "Nothing recorded." in CliRunner().invoke(walls, ["net", "log", "--here"]).output


def test_the_relay_s_process_runs_this_walls_and_not_an_installed_one(tmp_path: Path) -> None:
    other = tmp_path / "site" / "walls"
    other.mkdir(parents=True)
    (other / "__init__.py").write_text("")
    (other / "relay.py").write_text("def main(fd):\n    pass\n")
    source = Path(R.__file__).resolve().parents[1]
    code = R.RELAY_CODE.replace("main(int(sys.argv[2]))", "print(main.__code__.co_filename)")
    assert code != R.RELAY_CODE
    out = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(other.parent)!r})\n" + code,
                          str(source), "0"], capture_output=True, text=True, cwd="/")
    assert os.path.realpath(out.stdout.strip()) == str(source / "walls" / "relay.py"), out.stderr
