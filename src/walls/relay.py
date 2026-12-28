"""A relay that lets a box without network reach the hosts on a list.

With ``apptainer.network = relay`` a box is started without network, as
with ``none``.  Beside it, on the host, runs the relay of this module: a
process of its own that listens on a unix socket file in a folder mounted
read-only in the box.  A small program in the box (``walls-net``, see
`CLIENT`) listens on ``127.0.0.1`` there and passes every connection to the
socket, and the box's proxy variables point to it.  So programs in the box
use an ordinary HTTP proxy, and every rule is here, on the host, where the
box cannot change it:

- Only ``CONNECT host:port`` is answered, for the entries of
  ``network.allow``.  Everything else is refused.
- Onward the relay goes through the site's proxy when one is set, with a
  ``CONNECT`` of its own, and never falls back to a direct connection.
  Without a proxy it connects directly, to an address it has checked: not
  loopback, private, link-local or one of the host's own.
- A proxy login stays here and never reaches the box.

What this does not do is stop a box from sending what it can read to a host
on the list.  ``OPEN-ITEMS-PLAN.md``, step C22, lists what else stays
possible for a box and what the owner decided.
"""

from __future__ import annotations

import base64
import errno
import ipaddress
import json
import os
import re
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple
from urllib.parse import unquote, urlsplit

#: Where the relay's socket folder and the client's folder are in the box.
RUN_IN_BOX = "/walls/net/run"
BIN_IN_BOX = "/walls/net/bin"
SOCKET_NAME = "relay.sock"
#: The address programs in the box use as their proxy.
BOX_PORT = 3128
BOX_PROXY = f"http://127.0.0.1:{BOX_PORT}"
#: The proxy variables a box under the relay gets (and no others).
BOX_ENV = {"http_proxy": BOX_PROXY, "https_proxy": BOX_PROXY, "HTTP_PROXY": BOX_PROXY,
           "HTTPS_PROXY": BOX_PROXY, "no_proxy": "localhost,127.0.0.1", "NO_PROXY": "localhost,127.0.0.1"}

#: A request header from the box, or an answer header from the site's proxy, is at most this long.
MAX_HEADER = 8192
#: Seconds a box has to send its whole request, and the site's proxy to answer.
HEADER_DEADLINE = 30.0
#: Seconds to wait for an onward connection.
CONNECT_TIMEOUT = 30.0
#: Connections served at once; one more is answered with 503.
MAX_CONNECTIONS = 64
#: Connections that are being told "too many" at once; further ones are closed without a word.
MAX_REFUSALS = 16
#: The relay's log is moved aside (one old copy is kept) when it is larger than this.
MAX_LOG = 1 << 20
#: Different refusals one relay writes to the log; after that it writes one closing line and no more.
MAX_LOGGED = 200
#: Seconds `start` waits for the relay to say it listens.
START_TIMEOUT = 20.0

_NAME = re.compile(r"(?=.{1,253}\Z)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*\Z")
#: The last part of what a resolver reads as an IPv4 address, hexadecimal too
#: (``0x7f000001``, ``127.0.0x1``).  No name ends in such a part.
_NUMBER = re.compile(r"([0-9]+|0x[0-9a-f]*)\Z")
_PORT = re.compile(r"[0-9]{1,5}\Z")
_REQUEST = re.compile(rb"CONNECT ([!-~]{1,300}) HTTP/1\.[01]\Z")


class RelayError(Exception):
    """Raised when the relay cannot be set up as asked."""


class Refused(Exception):
    """A request the relay does not carry out, with the HTTP status to answer."""

    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


def parse_target(text: str) -> Tuple[str, int]:
    """Read ``host:port`` strictly, as it stands on the list and in a ``CONNECT``.

    The host is a DNS name (compared in lower case, one trailing dot
    removed), an IPv4 address, or an IPv6 address in square brackets.  The
    port is one to five ASCII digits.  No user part, no wildcard, no path.

    Returns
    -------
    :
        ``(host, port)``; an IP address is returned in its canonical form.

    Raises
    ------
    ValueError
        If the text is anything else.
    """
    if not text.isascii() or re.search(r"[^!-~]", text):
        raise ValueError("not plain ASCII without spaces")
    if "%" in text:
        raise ValueError("an address with a zone (%) is not taken")
    if text.startswith("["):
        end = text.find("]:")
        if end < 0:
            raise ValueError("an IPv6 address is written [address]:port")
        host, port = text[1:end], text[end + 2:]
        try:
            host = str(ipaddress.IPv6Address(host))
        except ValueError:
            raise ValueError("not an IPv6 address") from None
    else:
        host, sep, port = text.rpartition(":")
        if not sep or not host:
            raise ValueError("it must be host:port")
        host = host.lower()
        if host.endswith(".") and not host.endswith(".."):
            host = host[:-1]
        if re.fullmatch(r"[0-9.]+", host):
            try:
                host = str(ipaddress.IPv4Address(host))
            except ValueError:
                raise ValueError("not an IPv4 address") from None
        elif not _NAME.match(host):
            raise ValueError("not a host name (letters, digits, '-' and '.'; no wildcard)")
        elif _NUMBER.match(host.rpartition(".")[2]):
            raise ValueError("an address is written as four decimal numbers, such as 192.0.2.1")
    if not _PORT.match(port) or not 1 <= int(port) <= 65535:
        raise ValueError("the port must be a number from 1 to 65535")
    return host, int(port)


def check_entry(text: str) -> str:
    """Check one entry of ``network.allow`` and return it as the relay compares it."""
    try:
        host, port = parse_target(text)
    except ValueError as exc:
        raise ValueError(f"network.allow: {text!r} is not host:port ({exc})") from None
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def parse_connect(header: bytes) -> Tuple[str, int]:
    """Read the request of a box: only ``CONNECT host:port HTTP/1.x`` passes.

    Parameters
    ----------
    header
        The request up to, not including, the empty line that ends it.

    Raises
    ------
    Refused
        405 for another method (a plain ``GET http://...`` among them), 400
        for anything that cannot be read.
    """
    first = header.split(b"\r\n", 1)[0]
    match = _REQUEST.match(first)
    if not match:
        method = first.split(b" ", 1)[0]
        if re.fullmatch(rb"[A-Z]{1,16}", method) and method != b"CONNECT":
            raise Refused(405, "only CONNECT is passed on")
        raise Refused(400, "the request cannot be read")
    try:
        return parse_target(match.group(1).decode("ascii"))
    except ValueError:
        raise Refused(400, "the target cannot be read") from None


@dataclass
class Proxy:
    """The site's proxy the relay goes through."""

    host: str
    port: int
    #: ``Proxy-Authorization`` value, when the proxy URL holds a login.
    authorization: Optional[str] = None


def parse_proxy(url: str) -> Proxy:
    """Read a proxy URL (``http://[user:password@]host[:port]``).

    Raises
    ------
    RelayError
        For another scheme, or a URL without a host.
    """
    parts = urlsplit(url if "://" in url else "http://" + url)
    if parts.scheme != "http":
        raise RelayError(f"the relay can go through an http:// proxy only, and the proxy here is {parts.scheme}://")
    try:
        host, port = parts.hostname, parts.port or 80
    except ValueError:
        raise RelayError("the proxy address of this host cannot be read") from None
    if not host:
        raise RelayError("the proxy address of this host cannot be read")
    authorization = None
    if parts.username is not None:
        login = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
        authorization = "Basic " + base64.b64encode(login.encode()).decode("ascii")
    return Proxy(host, port, authorization)


def bypasses_proxy(host: str, no_proxy: str) -> bool:
    """Whether *host* is covered by a ``no_proxy`` value (names and name endings, ``*`` for all)."""
    literal = ":" in host or re.fullmatch(r"[0-9.]+", host) is not None
    for entry in (e.strip().lower() for e in no_proxy.split(",")):
        if not entry:
            continue
        if entry == "*":
            return True
        entry = entry.split(":", 1)[0] if entry.count(":") == 1 else entry
        bare = entry.lstrip(".")
        if literal:
            if host == entry.strip("[]"):       # an address is not a name: no ending of it is one
                return True
        elif host == bare or host.endswith("." + bare):
            return True
    return False


def host_proxy(environ: Dict[str, str]) -> Tuple[Optional[str], str]:
    """The proxy for https and the ``no_proxy`` value of *environ*, as other programs read them.

    ``https_proxy`` first, then ``all_proxy``; ``http_proxy`` is for plain
    http, which the relay does not carry.
    """
    proxy = (environ.get("https_proxy") or environ.get("HTTPS_PROXY") or environ.get("all_proxy")
             or environ.get("ALL_PROXY") or None)
    return proxy, environ.get("no_proxy") or environ.get("NO_PROXY") or ""


def own_addresses() -> List[str]:
    """Addresses of this host, as far as they are found without running a program."""
    found = set()
    for name in {socket.gethostname(), socket.getfqdn()}:
        try:
            for info in socket.getaddrinfo(name, None):
                found.add(info[4][0].split("%")[0])
        except OSError:
            pass
    # the address this host sends from (no packet is sent by a connect of a datagram socket)
    for family, far in ((socket.AF_INET, "192.0.2.1"), (socket.AF_INET6, "2001:db8::1")):
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as probe:
                probe.connect((far, 9))
                found.add(probe.getsockname()[0].split("%")[0])
        except OSError:
            pass
    try:                                    # and the IPv6 addresses of all its interfaces
        with open("/proc/net/if_inet6") as fh:
            for line in fh:
                digits = line.split()[0]
                found.add(str(ipaddress.IPv6Address(":".join(digits[i:i + 4] for i in range(0, 32, 4)))))
    except (OSError, ValueError, IndexError):
        pass
    return sorted(found)


def _carried(ip: "ipaddress.IPv6Address") -> List["ipaddress.IPv4Address"]:
    """The IPv4 addresses an IPv6 address stands for (mapped, NAT64, 6to4, Teredo, compatible)."""
    carried = [ip.ipv4_mapped, ip.sixtofour, *(ip.teredo or ())]
    number = int(ip)
    if ip in ipaddress.IPv6Network("64:ff9b::/96") or (number >> 32 == 0 and number > 1):
        carried.append(ipaddress.IPv4Address(number & 0xFFFFFFFF))
    return [c for c in carried if c is not None]


def address_refusal(address: str, own: Sequence[str] = ()) -> Optional[str]:
    """Why the relay does not connect to *address* directly, or None if it does.

    Loopback, private, link-local and the other ranges that are not the
    public internet are refused, and so are the host's own addresses: they
    are what a box without network is kept from.
    """
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return "not an address"
    inner = _carried(ip) if isinstance(ip, ipaddress.IPv6Address) else []
    for one in (ip, *inner):
        if str(one) in own:
            return "an address of this host"
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped                 # the mapped form is the IPv4 address itself
        inner = []
    for one in (ip, *inner):
        if not one.is_global or one.is_multicast or getattr(one, "is_site_local", False):
            return "not an address on the public internet"
    return None


def log_path() -> Path:
    """The log of what relays refused: ``<WALLS_HOME>/net/relay.log``, which no box is given."""
    from .config import walls_home

    return walls_home() / "net" / "relay.log"


#: The hosts read and filtered when ``github.read`` is on (`walls.ghread.INTERCEPTED`).
_GITHUB_HOSTS = ("github.com", "api.github.com", "codeload.github.com", "raw.githubusercontent.com",
                 "release-assets.githubusercontent.com")

#: The reason of the refusal that allowing a target would end (the others are not about the list).
NOT_LISTED = "not on the list (network.allow)"


class Log:
    """What a relay did not carry out, written to a file on the host for the owner to read.

    One JSON object per line: the time, the walled folder of the box, the
    target as ``host:port``, the status answered and walls' own reason.  A
    target is written only after it was read as a host and a port, so the
    file holds letters, digits and ``. - : [ ]`` from a box and nothing else
    of what it sent.  Each different refusal is written once per relay, and
    at most `MAX_LOGGED` of them: a box cannot fill the file by repeating or
    by varying its requests.  Nothing of a connection that was made is
    written.  A log that cannot be written is done without.

    Parameters
    ----------
    path
        The log file; its folder is made (mode 0700) when it is missing.
    folder
        The walled folder of the box this relay serves.
    """

    def __init__(self, path: os.PathLike, folder: str = "") -> None:
        self.path = Path(path)
        self.folder = folder
        self._seen: set = set()
        self._lock = threading.Lock()

    def note(self, target: str, status: int, reason: str) -> None:
        """Record that *target* (``host:port``, or empty when the request named none) was answered *status*."""
        with self._lock:
            key = (target, status, reason)
            if key in self._seen or len(self._seen) > MAX_LOGGED:
                return
            self._seen.add(key)
            if len(self._seen) > MAX_LOGGED:
                target, status, reason = "", 0, "more was refused for this box and is not recorded"
            entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "folder": self.folder, "target": target,
                     "status": status, "reason": reason}
            try:
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                if self.path.exists() and self.path.stat().st_size > MAX_LOG:
                    os.replace(self.path, self.path.with_name(self.path.name + ".1"))
                # one write of one short line: lines of several relays do not run into each other
                fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
                try:
                    os.write(fd, (json.dumps(entry) + "\n").encode("ascii", "replace"))
                finally:
                    os.close(fd)
            except OSError:
                pass


def read_log(path: Optional[os.PathLike] = None) -> List[Dict[str, object]]:
    """The entries of the relay log, oldest first (the old copy, then the current file)."""
    path = Path(path) if path is not None else log_path()
    entries: List[Dict[str, object]] = []
    for one in (path.with_name(path.name + ".1"), path):
        try:
            lines = one.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                entries.append(entry)
    return entries


class Relay:
    """The relay's server: accepts connections on a unix socket and carries out the rule.

    Parameters
    ----------
    allow
        Entries as `check_entry` returns them.
    proxy
        The site's proxy, or None to connect directly.
    no_proxy
        The host's ``no_proxy`` value; a target it covers is connected to
        directly also when there is a proxy.
    own
        The host's own addresses (see `own_addresses`).
    resolve
        ``socket.getaddrinfo`` (replaced in tests).
    log
        Where refusals are recorded, or None.
    """

    def __init__(self, allow: Sequence[str], proxy: Optional[Proxy] = None, no_proxy: str = "",
                 own: Sequence[str] = (), resolve=socket.getaddrinfo, log: Optional[Log] = None) -> None:
        self.log = log
        #: Read-only GitHub (`walls.ghread.GitHub`), when ``github.read`` is on: its hosts are then
        #: read and filtered, never tunnelled, whatever the list says.
        self.github = None
        self.allow = frozenset(allow)
        self.proxy = proxy
        self.no_proxy = no_proxy
        self.own = list(own)
        self.resolve = resolve
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._refusals = threading.BoundedSemaphore(MAX_REFUSALS)

    # --- one connection ------------------------------------------------

    def serve(self, listener: socket.socket) -> None:
        """Accept connections for ever (until the listener is closed)."""
        while True:
            try:
                conn, _ = listener.accept()
            except OSError as exc:
                if exc.errno in (errno.EMFILE, errno.ENFILE, errno.ENOBUFS, errno.ENOMEM, errno.EINTR,
                                 errno.ECONNABORTED):
                    time.sleep(0.2)         # out of something for now: the relay does not end over it
                    continue
                return
            if not self._slots.acquire(blocking=False):
                # Said in a thread of its own, so that a box that leaves refused connections open
                # does not hold up the accepting; when too many are being told, the rest are closed.
                self._note("", 503, "too many connections at once")
                if self._refusals.acquire(blocking=False):
                    self._start(self._turn_away, conn, self._refusals)
                else:
                    conn.close()
                continue
            self._start(self._handle, conn, self._slots)

    def _start(self, target, conn: socket.socket, place: threading.BoundedSemaphore) -> None:
        """Serve *conn* in a thread; when none can be started, close it and give the place back."""
        try:
            threading.Thread(target=target, args=(conn,), daemon=True).start()
        except RuntimeError:                # no thread to be had (a limit on processes): this one is dropped
            try:
                conn.close()
            except OSError:
                pass
            place.release()

    def _note(self, target: str, status: int, reason: str) -> None:
        if self.log is not None:
            self.log.note(target, status, reason)

    def _turn_away(self, conn: socket.socket) -> None:
        """Tell one connection that there are too many, and close it."""
        try:
            _answer(conn, 503, "too many connections at once")
        finally:
            conn.close()
            self._refusals.release()

    def _handle(self, conn: socket.socket) -> None:
        onward = None
        target = ""                         # set once the request was read as a host and a port
        try:
            header, rest = _read_header(conn, HEADER_DEADLINE)
            host, port = parse_connect(header)
            target = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
            if self.github is not None and host in _GITHUB_HOSTS:
                if port != 443:
                    raise Refused(403, "GitHub is reached on port 443 only")
                if rest:
                    raise Refused(400, "bytes were sent before the connection was made")
                conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                self.github.handle(conn, host)
                return
            onward, first = self.open(host, port)
            conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n" + first)
            if rest:
                onward.sendall(rest)        # held back until the onward connection stands
            _join(conn, onward)
        except Refused as exc:
            if exc.status != 408:           # a connection that sent nothing, or too slowly, asked for nothing
                self._note(target, exc.status, exc.reason)
            _answer(conn, exc.status, exc.reason)
        except OSError:
            pass
        finally:
            for s in (conn, onward):
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass
            self._slots.release()

    def open(self, host: str, port: int) -> Tuple[socket.socket, bytes]:
        """Connect onward to a target of a box, if the list has it.

        Returns
        -------
        :
            The connection, and what the target has sent already (a server
            that speaks first, through the site's proxy).

        Raises
        ------
        Refused
            403 when the target is not on the list (the same answer for
            every such target), 502 when the connection cannot be made.
        """
        entry = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
        if entry not in self.allow:
            raise Refused(403, NOT_LISTED)
        return self.connect(host, port)

    def connect(self, host: str, port: int) -> Tuple[socket.socket, bytes]:
        """Connect onward to *host*:*port* without looking at the list (see `open`)."""
        literal = ":" in host or re.fullmatch(r"[0-9.]+", host) is not None
        entry = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
        if self.proxy is not None and not bypasses_proxy(host, self.no_proxy):
            return self._through_proxy(entry)
        return self._direct(host, port, literal), b""

    def _through_proxy(self, entry: str) -> Tuple[socket.socket, bytes]:
        assert self.proxy is not None
        try:
            sock = socket.create_connection((self.proxy.host, self.proxy.port), timeout=CONNECT_TIMEOUT)
        except OSError:
            raise Refused(502, "the site's proxy could not be reached") from None
        try:
            request = f"CONNECT {entry} HTTP/1.1\r\nHost: {entry}\r\n"
            if self.proxy.authorization:
                request += f"Proxy-Authorization: {self.proxy.authorization}\r\n"
            sock.sendall((request + "\r\n").encode("ascii"))
            header, rest = _read_header(sock, HEADER_DEADLINE)
            if not re.match(rb"HTTP/1\.[01] 200( |\r|\Z)", header):
                # the proxy's own text (a 407 with a realm, an error page) is not for the box
                raise Refused(502, "the site's proxy did not make the connection")
            sock.settimeout(None)
            return sock, rest               # after a 200, what follows is the target's
        except (OSError, Refused) as exc:
            sock.close()
            if isinstance(exc, Refused):
                raise
            raise Refused(502, "the site's proxy did not make the connection") from None

    def _direct(self, host: str, port: int, literal: bool) -> socket.socket:
        try:
            infos = self.resolve(host, port, type=socket.SOCK_STREAM)
        except OSError:
            raise Refused(502, "the name could not be resolved") from None
        addresses = list(dict.fromkeys((info[0], info[4][0]) for info in infos))
        if not addresses:
            raise Refused(502, "the name could not be resolved")
        if not literal:
            # every address the name has is checked, so that a name on the
            # list cannot lead to this host or to a machine of the site
            for _family, address in addresses:
                if address_refusal(address, self.own):
                    raise Refused(403, "the name leads to an address the relay does not connect to")
        for family, address in addresses:
            try:
                sock = socket.socket(family, socket.SOCK_STREAM)
            except OSError:
                continue                    # a kind of address this host does not have
            try:
                sock.settimeout(CONNECT_TIMEOUT)
                sock.connect((address, port))       # the address that was checked, not the name again
                sock.settimeout(None)
                return sock
            except OSError:
                sock.close()
        raise Refused(502, "the connection could not be made")


def _read_header(sock: socket.socket, deadline: float) -> Tuple[bytes, bytes]:
    """Read up to the empty line that ends a header; return ``(header, bytes after it)``.

    Raises
    ------
    Refused
        400 when the header is too long, 408 when it is not complete in time.
    OSError
        When the other side closes first.
    """
    end = time.monotonic() + deadline
    data = b""
    while b"\r\n\r\n" not in data:
        left = end - time.monotonic()
        if left <= 0:
            raise Refused(408, "the request was not complete in time")
        if len(data) > MAX_HEADER:
            raise Refused(400, "the request header is too long")
        sock.settimeout(left)
        try:
            chunk = sock.recv(4096)
        except socket.timeout:
            raise Refused(408, "the request was not complete in time") from None
        if not chunk:
            raise OSError("closed")
        data += chunk
    header, _, rest = data.partition(b"\r\n\r\n")
    if len(header) > MAX_HEADER:
        raise Refused(400, "the request header is too long")
    sock.settimeout(None)
    return header, rest


def _answer(conn: socket.socket, status: int, reason: str) -> None:
    """Send a fixed refusal; its text is walls' own, never another server's."""
    body = f"walls: {reason}\n".encode("ascii", "replace")
    head = (f"HTTP/1.1 {status} walls relay\r\nContent-Type: text/plain\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode("ascii")
    try:
        conn.settimeout(5)
        conn.sendall(head + body)
        # Take what the other side is still sending (a bounded amount), so
        # that closing does not reset the connection before it has read this.
        conn.shutdown(socket.SHUT_WR)
        conn.settimeout(1)
        for _ in range(64):
            if not conn.recv(65536):
                break
    except OSError:
        pass


def _join(a: socket.socket, b: socket.socket) -> None:
    """Copy bytes between two connections until both directions are closed."""
    open_from = {a: b, b: a}
    while open_from:
        ready, _, _ = select.select(list(open_from), [], [], 3600)
        if not ready:
            return                          # an hour without a byte either way
        for src in ready:
            dst = a if src is b else b
            try:
                data = src.recv(65536)
            except OSError:
                return
            if not data:
                del open_from[src]
                try:
                    dst.shutdown(socket.SHUT_WR)
                except OSError:
                    return
                continue
            try:
                dst.sendall(data)
            except OSError:
                return


# --- the relay as a process of its own ------------------------------------

def main(config_fd: int) -> None:
    """The relay process: read its settings from a pipe, listen, and end when the pipe closes.

    The settings come over the pipe and not as arguments or variables, so
    that a proxy login is in no command line and no environment.  The pipe
    stays open as long as walls lives; when it closes, walls is gone (ended
    or killed) and the relay ends too.
    """
    import signal

    for signum in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM, signal.SIGQUIT):
        signal.signal(signum, signal.SIG_IGN)      # it ends with walls, by the pipe
    pipe = os.fdopen(config_fd, "rb", buffering=0)
    line = b""
    while not line.endswith(b"\n"):
        chunk = pipe.read(65536)
        if not chunk:
            return
        line += chunk
    settings = json.loads(line)
    from . import ghread

    ghread.harden()                         # before a token is read: no core file, no ptrace
    proxy = parse_proxy(settings["proxy"]) if settings.get("proxy") else None
    log = Log(settings["log"], settings.get("folder", "")) if settings.get("log") else None
    relay = Relay(settings["allow"], proxy, settings.get("no_proxy", ""), own_addresses(), log=log)
    path = settings["socket"]
    if settings.get("github"):
        def onward(host: str, port: int) -> Tuple[socket.socket, bytes]:
            return relay.connect(host, port)

        try:
            relay.github = ghread.setup(settings["github"], Path(path).parent.parent, onward, relay._note)
        except (ghread.SetupError, Refused, OSError) as exc:
            reason = exc.reason if isinstance(exc, Refused) else str(exc) or type(exc).__name__
            sys.stdout.write("error " + json.dumps(reason) + "\n")
            sys.stdout.flush()
            os._exit(1)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o077)
    try:
        listener.bind(path)
    finally:
        os.umask(old)
    listener.listen(64)
    threading.Thread(target=relay.serve, args=(listener,), daemon=True).start()
    sys.stdout.write("ready\n")
    sys.stdout.flush()
    while pipe.read(4096):
        pass
    try:
        os.unlink(path)
    except OSError:
        pass
    os._exit(0)


@dataclass
class Running:
    """A relay that was started: its process, its folders and the pipe that keeps it alive."""

    process: subprocess.Popen
    folder: Path
    pipe: int

    @property
    def run(self) -> Path:
        """The folder with the socket (for ``/walls/net/run``)."""
        return self.folder / "run"

    @property
    def bin(self) -> Path:
        """The folder with ``walls-net`` (for ``/walls/net/bin``)."""
        return self.folder / "bin"

    def close(self) -> None:
        """End the relay and remove its folder."""
        import shutil

        if self.pipe >= 0:
            try:
                os.close(self.pipe)
            except OSError:
                pass
            self.pipe = -1
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            self.process.kill()
        shutil.rmtree(self.folder, ignore_errors=True)


def make_folder(avoid: Sequence[str] = ()) -> Path:
    """Make the relay's folder: fresh, mode 0700, outside every place a box has.

    Parameters
    ----------
    avoid
        Folders a box can reach (what it can write, and its mounts).

    Raises
    ------
    RelayError
        If no place for it is outside all of them, or its path is too long
        for a socket file.
    """
    for base in (os.environ.get("TMPDIR") or "/tmp", "/tmp"):
        real = os.path.realpath(base)
        if not os.path.isdir(real) or len(real) > 60:
            continue
        if any(real == a or real.startswith(a.rstrip("/") + "/") for a in map(os.path.realpath, avoid)):
            continue
        folder = Path(tempfile.mkdtemp(prefix="walls-net-", dir=real))
        (folder / "run").mkdir(mode=0o700)
        (folder / "bin").mkdir(mode=0o700)
        if len(str(folder / "run" / SOCKET_NAME)) > 100:
            import shutil
            shutil.rmtree(folder, ignore_errors=True)
            raise RelayError(f"the folder for temporary files ({real}) has too long a path for a socket file")
        client = folder / "bin" / "walls-net"
        client.write_text(CLIENT)
        client.chmod(0o500)
        return folder
    raise RelayError("apptainer.network is 'relay', but the folder for temporary files is inside a folder a "
                     "box can reach, and so is /tmp. Set TMPDIR to a folder outside them.")


#: What the relay's process runs: this walls, from the folder in the first argument, and not another one that
#: is installed.  That folder is appended to the module path: nothing beside walls in it comes before the
#: standard library.
RELAY_CODE = """
import importlib.util, os, sys
folder = os.path.join(sys.argv[1], "walls")
spec = importlib.util.spec_from_file_location("walls", os.path.join(folder, "__init__.py"),
                                              submodule_search_locations=[folder])
sys.modules["walls"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sys.modules["walls"])
sys.path.append(sys.argv[1])
from walls.relay import main
main(int(sys.argv[2]))
"""


def start(allow: Sequence[str], environ: Dict[str, str], avoid: Sequence[str] = (),
          log: Optional[os.PathLike] = None, box_folder: str = "",
          github: Optional[Dict[str, object]] = None) -> Running:
    """Start the relay beside a box that is about to be started.

    Parameters
    ----------
    allow
        The entries of ``network.allow``.
    environ
        The host's environment, for its proxy settings.
    avoid
        See `make_folder`.
    log, box_folder
        The file refusals are recorded in (see `Log`), and the walled
        folder of the box, which each line names.
    github
        The settings for read-only GitHub (see `walls.ghread.setup`), or
        None.  The relay reads the token and makes the certificates itself,
        so the token is never in walls' own process.

    Raises
    ------
    RelayError
        If an entry or the host's proxy cannot be read, or the relay does
        not come up.
    """
    try:
        entries = [check_entry(e) for e in allow]
    except ValueError as exc:
        raise RelayError(str(exc)) from None
    proxy, no_proxy = host_proxy(environ)
    if proxy:
        parse_proxy(proxy)                  # refuse here, with the reason, what the relay could not use
    folder = make_folder(avoid)
    read_end, write_end = os.pipe()
    parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        process = subprocess.Popen([sys.executable, "-I", "-c", RELAY_CODE, parent, str(read_end)],
                                   pass_fds=(read_end,), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, start_new_session=True, cwd="/",
                                   env={"PATH": "/usr/bin:/bin"})
    finally:
        os.close(read_end)
    os.set_inheritable(write_end, False)
    running = Running(process, folder, write_end)
    settings = {"socket": str(running.run / SOCKET_NAME), "allow": entries, "proxy": proxy, "no_proxy": no_proxy,
                "log": str(log) if log is not None else None, "folder": box_folder, "github": github}
    try:
        os.write(write_end, (json.dumps(settings) + "\n").encode())
        wait = START_TIMEOUT + (120.0 if github else 0.0)  # the login is checked with GitHub first
        ready, _, _ = select.select([process.stdout], [], [], wait)
        said = process.stdout.readline().strip() if ready else b""      # type: ignore[union-attr]
        if said.startswith(b"error "):
            try:
                reason = str(json.loads(said[6:].decode("utf-8", "replace")))
            except ValueError:
                reason = "the reason could not be read"
            raise RelayError(f"read-only GitHub could not be set up: {reason}")
        if said != b"ready":
            raise RelayError("apptainer.network is 'relay', but the relay did not start")
    except (OSError, RelayError) as exc:
        running.close()
        if isinstance(exc, RelayError):
            raise
        raise RelayError(f"apptainer.network is 'relay', but the relay did not start ({exc})") from None
    return running


#: ``walls-net``, the program in the box.  It holds no rule: it listens on
#: the box's own loopback and passes every connection to the relay's socket.
#: It starts the listener as a process of its own, waits until it listens,
#: and then becomes the command it was given.
CLIENT = r"""#!/usr/bin/perl
# Written by walls.  Passes connections to 127.0.0.1:%(port)d in this box on to
# the relay on the host.  Usage: walls-net COMMAND [ARGUMENT ...]
use strict; use warnings;
use IO::Socket::INET; use IO::Socket::UNIX; use IO::Select; use POSIX ();
my $path = "%(run)s/%(name)s";
pipe(my $r, my $w) or die "walls-net: $!\n";
my $pid = fork();
die "walls-net: $!\n" unless defined $pid;
if ($pid == 0) {
    close $r;
    my $listen = IO::Socket::INET->new(LocalAddr => "127.0.0.1", LocalPort => %(port)d, Listen => 64, ReuseAddr => 1);
    print $w ($listen ? "ok\n" : "walls-net: cannot listen on 127.0.0.1:%(port)d: $!\n");
    close $w;
    exit 1 unless $listen;
    POSIX::setsid();
    open(STDIN, "<", "/dev/null"); open(STDOUT, ">", "/dev/null"); open(STDERR, ">", "/dev/null");
    $SIG{CHLD} = "IGNORE"; $SIG{PIPE} = "IGNORE"; $SIG{HUP} = "IGNORE";
    while (1) {
        my $c = $listen->accept() or next;
        my $kid = fork();
        if (defined $kid && $kid == 0) {
            close $listen;
            my $u = IO::Socket::UNIX->new(Peer => $path) or exit 1;
            my $sel = IO::Select->new($c, $u);
            my %%to = (fileno($c) => $u, fileno($u) => $c);
            my $open = 2;
            while ($open > 0) {
                for my $s ($sel->can_read()) {
                    my $n = sysread($s, my $buf, 65536);
                    my $d = $to{fileno($s)};
                    if (!$n) { $sel->remove($s); shutdown($d, 1); $open--; next; }
                    my $off = 0;
                    while ($off < $n) {
                        my $m = syswrite($d, $buf, $n - $off, $off);
                        exit 0 unless defined $m;
                        $off += $m;
                    }
                }
            }
            exit 0;
        }
        close $c;
    }
}
close $w;
my $said = <$r>;
if (!defined $said || $said ne "ok\n") { print STDERR ($said // "walls-net: the listener did not start\n"); exit 1; }
exec { $ARGV[0] } @ARGV or die "walls-net: cannot run $ARGV[0]: $!\n";
""" % {"port": BOX_PORT, "run": RUN_IN_BOX, "name": SOCKET_NAME}
