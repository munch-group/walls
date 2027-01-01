"""Read-only GitHub (`walls.ghread`): the rules, the parsing and the checks of a box's settings.

One test per way around the filter that the reviews of the plan named.  The
relay's handling of a whole connection is tested with a local TLS server
standing in for GitHub.
"""

from __future__ import annotations

import json
import os
import socket
import ssl
import subprocess
import threading
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

from walls import config as C
from walls import ghread as G

OWN = G.Scope("own", "Alice")
LISTED = G.Scope("list", "alice", ["lab/*", "bob/tool"])
PUBLIC = G.Scope("own", "alice", public=True)
NOLOGIN = G.Scope("public", "", public=True)


# --- scope and rules ---------------------------------------------------------

def test_the_scope_compares_without_case_and_without_dot_git() -> None:
    assert OWN.covers("alice", "x") and OWN.covers("ALICE", "x.git") and not OWN.covers("bob", "x")
    assert LISTED.covers("Lab", "anything") and LISTED.covers("bob", "Tool.git")
    assert not LISTED.covers("bob", "other") and not LISTED.covers("alice", "x")


@pytest.mark.parametrize("path,query", [
    ("/alice/x/info/refs", "service=git-upload-pack"), ("/alice/x.git/info/refs", "service=git-upload-pack")])
def test_git_fetch_is_passed_with_the_token(path: str, query: str) -> None:
    assert G.decide("github.com", "GET", path, query, OWN) == G.Decision(True)


def test_upload_pack_is_streamed_and_receive_pack_refused() -> None:
    assert G.decide("github.com", "POST", "/alice/x.git/git-upload-pack", "", OWN) == G.Decision(True, "pack")
    for path, query in (("/alice/x/info/refs", "service=git-receive-pack"),
                        ("/alice/x/info/refs", "service=git-upload-pack&service=git-receive-pack"),
                        ("/alice/x/info/refs", "")):
        with pytest.raises(G.Refusal, match="only git's fetch"):
            G.decide("github.com", "GET", path, query, OWN)
    with pytest.raises(G.Refusal):
        G.decide("github.com", "POST", "/alice/x.git/git-receive-pack", "", OWN)


def test_other_github_pages_are_refused() -> None:
    for method, path in (("GET", "/alice/x"), ("POST", "/alice/x/issues"), ("GET", "/login"),
                         ("POST", "/login/device/code"), ("GET", "/settings/tokens")):
        with pytest.raises(G.Refusal):
            G.decide("github.com", method, path, "", OWN)


def test_releases_and_archives_are_read() -> None:
    assert G.decide("github.com", "GET", "/alice/x/releases/download/v1/x.tar.gz", "", OWN).token
    assert G.decide("github.com", "HEAD", "/alice/x/archive/refs/tags/v1.tar.gz", "", OWN).token
    assert G.decide("codeload.github.com", "GET", "/alice/x/tar.gz/refs/heads/main", "token=abc", OWN).token
    with pytest.raises(G.Refusal):
        G.decide("github.com", "POST", "/alice/x/releases/download/v1/x", "", OWN)


def test_outside_the_scope_is_refused_or_read_without_the_token() -> None:
    with pytest.raises(G.Refusal, match="outside github.read's scope"):
        G.decide("github.com", "GET", "/stranger/x/info/refs", "service=git-upload-pack", OWN)
    with pytest.raises(G.Refusal, match="outside"):
        G.decide("api.github.com", "GET", "/repos/stranger/x", "", OWN)
    assert G.decide("github.com", "GET", "/stranger/x/info/refs", "service=git-upload-pack", PUBLIC) == \
        G.Decision(False)
    assert G.decide("api.github.com", "GET", "/repos/stranger/x/pulls", "", PUBLIC) == G.Decision(False)


def test_a_repository_outside_the_scope_names_the_setting() -> None:
    def refusal(scope: G.Scope) -> str:
        with pytest.raises(G.Refusal) as caught:
            G.decide("github.com", "GET", "/lab/x.git/info/refs", "service=git-upload-pack", scope)
        text = str(caught.value)
        assert text.isascii() and "\n" not in text
        assert "walls config add github.repos lab/x'" in text
        return text

    own = refusal(G.Scope("own", "alice"))
    assert "organization" in own and "github.read list" in own and "'alice/*'" in own
    listed = refusal(G.Scope("list", "alice", ["lab/other"]))
    assert "not in github.repos" in listed and "github.read list" not in listed


def test_raw_files_and_the_short_download_addresses_follow_the_scope() -> None:
    for host, path in ((G.RAW, "/alice/x/main/README.md"), (G.RAW, "/alice/x/refs/heads/a/b/dir/f%20g.txt"),
                       ("github.com", "/alice/x/raw/main/f"), ("github.com", "/alice/x/releases/latest/download/x.sh")):
        for method in ("GET", "HEAD"):
            assert G.decide(host, method, path, "", OWN) == G.Decision(True), path
            assert G.decide(host, method, path.replace("alice", "stranger"), "", PUBLIC) == G.Decision(False)
            with pytest.raises(G.Refusal, match="outside github.read's scope"):
                G.decide(host, method, path.replace("alice", "stranger"), "", OWN)
        with pytest.raises(G.Refusal):
            G.decide(host, "POST", path, "", OWN)
    for path in ("/", "/alice", "/alice/x", "/alice/x/"):
        with pytest.raises(G.Refusal, match="only files of a repository"):
            G.decide(G.RAW, "GET", path, "", OWN)


def test_public_reads_what_anyone_can_and_never_with_a_token() -> None:
    for host, method, path, query in (
            ("github.com", "GET", "/alice/x/info/refs", "service=git-upload-pack"),
            ("github.com", "POST", "/alice/x/git-upload-pack", ""), ("github.com", "GET", "/alice/x/archive/m.zip", ""),
            ("github.com", "GET", "/alice/x/releases/download/v1/f", ""), ("codeload.github.com", "GET", "/alice/x/zip/m", ""),
            (G.RAW, "GET", "/alice/x/main/f", ""), ("api.github.com", "GET", "/repos/alice/x/releases", ""),
            ("api.github.com", "GET", "/rate_limit", ""), ("api.github.com", "GET", "/meta", "")):
        assert not G.decide(host, method, path, query, NOLOGIN).token, path
    for method, path in (("POST", "/graphql"), ("GET", "/user")):
        with pytest.raises(G.Refusal, match="needs a GitHub login.*'own' or 'list'"):
            G.decide("api.github.com", method, path, "", NOLOGIN)
    for host, method, path in (("api.github.com", "POST", "/repos/alice/x/issues"), ("github.com", "GET", "/alice/x"),
                               ("github.com", "POST", "/alice/x/git-receive-pack"), ("api.github.com", "GET", "/users/alice")):
        with pytest.raises(G.Refusal):
            G.decide(host, method, path, "", NOLOGIN)
    status, why = G.explain("github.com", "/alice/x/info/refs", 401, False, NOLOGIN) or (0, "")
    assert status == 403 and "uses no login" in why and "'own'" in why and "github.public" not in why


def test_the_api_reads_only() -> None:
    assert G.decide("api.github.com", "GET", "/repos/alice/x/pulls/1", "", OWN).token
    for path in ("/", "/user", "/rate_limit", "/meta"):
        assert G.decide("api.github.com", "GET", path, "", OWN).token
    for method, path in (("POST", "/repos/alice/x/issues"), ("PATCH", "/repos/alice/x"),
                         ("DELETE", "/repos/alice/x"), ("PUT", "/user/starred/alice/x"), ("POST", "/gists"),
                         ("GET", "/search/code"), ("GET", "/gists"), ("POST", "/repos/alice/x/forks"),
                         ("GET", "/repositories/12/contents")):
        with pytest.raises(G.Refusal):
            G.decide("api.github.com", method, path, "", OWN)


def test_graphql_is_a_post_without_a_query_string() -> None:
    assert G.decide("api.github.com", "POST", "/graphql", "", OWN) == G.Decision(True, "graphql")
    for method, query in (("GET", "query={viewer{login}}"), ("POST", "query=mutation{x}")):
        with pytest.raises(G.Refusal):
            G.decide("api.github.com", method, "/graphql", query if method == "POST" else query, OWN)


@pytest.mark.parametrize("target", [
    "http://api.github.com/user", "/repos/alice/x/%2e%2e/y", "/repos/alice%2Fx", "/repos/alice/x/../../user",
    "/repos/alice//x", "/repos/alice/./x", "/repos/alice/x;a=b", "/repos/alice/x\\y", "/repos/alice/x\x1b[2J",
    "/repos/alice/x?_method=DELETE", "/repos/alice/x%", "/repos/alice/x%00", "/repos/alicé/x"])
def test_odd_targets_are_refused(target: str) -> None:
    with pytest.raises(G.Refusal):
        G.check_target(target)


def test_a_plain_target_is_split() -> None:
    assert G.check_target("/alice/x/info/refs?service=git-upload-pack") == ("/alice/x/info/refs",
                                                                           "service=git-upload-pack")


# --- GraphQL -----------------------------------------------------------------

def test_a_query_is_passed_written_out_again() -> None:
    body = json.dumps({"query": "query PR($o:String!){repository(owner:$o,name:\"x\"){id}} # \u003c",
                       "variables": {"o": "Müller"}, "operationName": "PR"}).encode()
    out = G.check_graphql(body)
    assert out.isascii() and json.loads(out)["variables"]["o"] == "Müller"
    assert G.check_graphql(b'{"query":"{viewer{login viewerSubscription}}"}')


@pytest.mark.parametrize("body", [
    b'{"query":"mutation{addStar(input:{starrableId:\\"x\\"}){clientMutationId}}"}',
    b'{"query":"subscription{x}"}',
    b'{"query":"query{a} mutation B{addStar}","operationName":"B"}',
    b'{"query":"mut\\u0061tion{addStar}"}',
    b'{"query":"{a}","query":"mutation{addStar}"}',
    b'[{"query":"{a}"},{"query":"mutation{x}"}]',
    b'{"query":"{a}","extensions":{"persistedQuery":{"sha256Hash":"x"}}}',
    b'{"query":"mut\\ud800ation{x}"}',
    b'{"query":"{a}","variables":{"n":NaN}}',
    b'\xef\xbb\xbf{"query":"{a}"}',
    b'{"query":' + b'[' * 100000 + b']' * 100000 + b'}',
    b'{"variables":{}}',
    b'not json'])
def test_graphql_that_could_write_or_be_read_otherwise_is_refused(body: bytes) -> None:
    with pytest.raises(G.Refusal):
        G.check_graphql(body)


def test_the_media_type_may_name_utf_8() -> None:
    for value in ("application/json", "application/json; charset=utf-8", "Application/JSON;charset=UTF-8"):
        G.check_media_type(value)
    for value in ("text/plain", "application/json; charset=latin-1", "application/json; boundary=x", ""):
        with pytest.raises(G.Refusal):
            G.check_media_type(value)


# --- the request header and its body -------------------------------------------

def head(*lines: str) -> bytes:
    return "\r\n".join(lines).encode("latin-1")


def test_a_request_header_is_read_strictly() -> None:
    req = G.parse_request(head("GET /user HTTP/1.1", "Host: api.github.com", "Accept: */*"))
    assert req.method == "GET" and req.headers["accept"] == "*/*"
    for bad in (head("GET /user HTTP/1.1", "Host: a", "Host: b"),
                head("GET /user HTTP/1.1", "Content-Length: 1", "Content-Length: 1"),
                head("GET /user HTTP/1.1", "X-A: 1", " folded"),
                head("GET /user HTTP/1.1", "Upgrade: h2c"),
                head("GET /user HTTP/2"), head("GET  /user HTTP/1.1"),
                head("GET /user HTTP/1.1", "X-A: \x1b[2J"), "GET /user HTTP/1.1\r\nX: é".encode()):
        with pytest.raises(G.Refusal):
            G.parse_request(bad)


def test_bodies_where_none_belongs_and_desync_are_refused() -> None:
    none, pack, gql = G.Decision(True), G.Decision(True, "pack"), G.Decision(True, "graphql")
    cases = [({"content-length": "5"}, none), ({"transfer-encoding": "chunked"}, none),
             ({"transfer-encoding": "chunked", "content-length": "5"}, pack),
             ({"transfer-encoding": "gzip, chunked"}, pack), ({"content-length": "+5"}, pack),
             ({"content-encoding": "gzip", "content-length": "5"}, gql),
             ({"expect": "100-continue", "content-length": "5"}, gql),
             ({"content-length": str(G.MAX_BODY + 1)}, gql), ({"content-encoding": "br"}, pack)]
    for headers, decision in cases:
        with pytest.raises(G.Refusal):
            G.body_kind(G.Request("POST", "/", headers), decision)


def test_git_may_gzip_its_fetch_and_ask_to_continue() -> None:
    req = G.Request("POST", "/", {"content-encoding": "gzip", "transfer-encoding": "chunked",
                                  "expect": "100-continue"})
    assert G.body_kind(req, G.Decision(True, "pack")) == (None, True)
    assert G.body_kind(G.Request("POST", "/", {"content-length": "12", "expect": ""}),
                       G.Decision(True, "graphql")) == (12, False)


def test_the_request_sent_onward_holds_only_what_was_checked() -> None:
    req = G.Request("GET", "/repos/alice/x", {"accept": "application/json", "authorization": "token ghp_evil",
                                              "cookie": "user_session=x", "x-http-method-override": "DELETE",
                                              "host": "evil.example", "user-agent": "gh"})
    out = G.build_request(req, "api.github.com", "/repos/alice/x", "", "Bearer T", 0, False).decode()
    assert out.startswith("GET /repos/alice/x HTTP/1.1\r\nHost: api.github.com\r\n")
    assert "ghp_evil" not in out and "cookie" not in out.lower() and "override" not in out.lower()
    assert "evil.example" not in out and "Authorization: Bearer T" in out and "Connection: close" in out
    anon = G.build_request(req, "api.github.com", "/repos/alice/x", "", None, 0, False).decode()
    assert "authorization" not in anon.lower()


def test_response_headers_lose_cookies_and_keep_alive() -> None:
    out = G.rewrite_response_header(head("HTTP/1.1 200 OK", "Set-Cookie: a=b", "Connection: keep-alive",
                                         "Content-Type: x"))
    assert b"Set-Cookie" not in out and b"keep-alive" not in out and out.endswith(b"Connection: close\r\n\r\n")


# --- the settings of a box -----------------------------------------------------

def cfg(**github) -> Dict:
    out = C.merge(C.DEFAULTS, {"apptainer": {"network": "relay"}})
    out["github"].update({"read": "own", **github})
    return out


def test_github_hosts_and_addresses_cannot_be_on_the_list() -> None:
    from walls import presets as PR

    assert G.refused_entries(["pypi.org:443", "release-assets.githubusercontent.com:443",
                              "raw.githubusercontent.com:443"]) == []
    for entry in ("github.com:443", "api.github.com:443", "gist.github.com:443", "ssh.github.com:443",
                  "github.com:22", "uploads.github.com:443", "ghcr.io:443", "pkg-containers.githubusercontent.com:443",
                  "acme.ghe.com:443", "api.acme.ghe.com:443", "x.github.io:443", "140.82.121.4:443",
                  "[2606:50c0::1]:443", "copilot-proxy.githubusercontent.com:443"):
        assert G.refused_entries([entry]) == [entry], entry
    assert G.refused_entries(list(PR.GITHUB_HOSTS)) == list(PR.GITHUB_SENDS)
    with pytest.raises(G.SetupError, match="walls net remove HOST"):
        G.check_box(cfg(), {}, [], [], ["github.com:443"])


def test_variables_that_carry_a_token_or_a_ca_are_refused() -> None:
    assert G.refused_env_pass(["TERM", "GITHUB_TOKEN", "GH_TOKEN", "GH_ENTERPRISE_TOKEN", "GIT_CONFIG_COUNT",
                               "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "GIT_ASKPASS"]) == \
        ["GITHUB_TOKEN", "GH_TOKEN", "GH_ENTERPRISE_TOKEN", "GIT_CONFIG_COUNT", "SSL_CERT_FILE",
         "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "GIT_ASKPASS"]
    with pytest.raises(G.SetupError, match="GITHUB_TOKEN"):
        G.check_box(cfg(), {}, [], ["TERM", "GITHUB_TOKEN"], [])


def test_the_box_may_not_see_the_login(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".config" / "gh").mkdir(parents=True)
    environ = {"HOME": str(home)}
    for seen in (home, home / ".config", home / ".config" / "gh", home / ".config" / "gh" / "x"):
        with pytest.raises(G.SetupError, match="where the GitHub login is kept"):
            G.check_box(cfg(), environ, ["/data", str(seen)], [], [])
    G.check_box(cfg(), environ, ["/data", str(home / "project")], [], [])
    other = tmp_path / "gh2"
    other.mkdir()
    with pytest.raises(G.SetupError):
        G.check_box(cfg(), {**environ, "GH_CONFIG_DIR": str(other)}, [str(tmp_path)], [], [])


def test_the_login_is_found_where_the_link_of_its_file_leads(tmp_path: Path) -> None:
    home, dots = tmp_path / "home", tmp_path / "home" / "dotfiles"
    folder = home / ".config" / "gh"
    folder.mkdir(parents=True)
    (dots / "gh").mkdir(parents=True)
    (dots / "gh" / "hosts.yml").write_text("fake")
    (home / "hop").symlink_to(dots / "gh" / "hosts.yml")
    (folder / "hosts.yml").symlink_to(home / "hop")
    environ = {"HOME": str(home)}
    for seen in (dots, dots / "gh", dots / "gh" / "hosts.yml", folder):
        with pytest.raises(G.SetupError, match="where the GitHub login is kept"):
            G.check_box(cfg(), environ, [str(seen)], [], [])
    G.check_box(cfg(), environ, [str(home / "project")], [], [])


def test_the_token_file_is_private_and_unseen(tmp_path: Path) -> None:
    token = tmp_path / "secret" / "token"
    token.parent.mkdir()
    token.write_text("github_pat_" + "a" * 40)
    token.chmod(0o644)
    with pytest.raises(G.SetupError, match="0600"):
        G.check_box(cfg(token_file=str(token)), {"HOME": "/nowhere"}, [], [], [])
    token.chmod(0o600)
    G.check_box(cfg(token_file=str(token)), {"HOME": "/nowhere"}, [], [], [])
    with pytest.raises(G.SetupError, match="GitHub login is kept"):
        G.check_box(cfg(token_file=str(token)), {"HOME": "/nowhere"}, [str(tmp_path / "secret")], [], [])


def test_read_only_github_needs_the_relay() -> None:
    c = cfg()
    c["apptainer"]["network"] = "host"
    with pytest.raises(G.SetupError, match="'relay'"):
        G.check_box(c, {}, [], [], [])


def test_public_has_no_login_to_protect_and_counts_with_the_relay_only(tmp_path: Path,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    c = cfg(read="public", token_file="/nowhere/token")
    seen = [str(tmp_path)]
    G.check_box(c, {"HOME": str(tmp_path)}, seen, [], [])                 # the login may be in sight, the token file missing
    assert G.in_force(c)
    with pytest.raises(G.SetupError, match="network.allow has github.com:443"):
        G.check_box(c, {}, [], [], ["github.com:443"])
    with pytest.raises(G.SetupError, match="SSL_CERT_FILE"):
        G.check_box(c, {}, [], ["SSL_CERT_FILE"], [])
    monkeypatch.setattr(G, "OPENSSL", "/nowhere/openssl")
    for read in ("public", "own"):
        with pytest.raises(G.SetupError, match="/nowhere/openssl is not on this host"):
            G.check_box(cfg(read=read), {"HOME": "/nowhere"}, [], [], [])
    for network in ("host", "none"):
        c["apptainer"]["network"] = network
        assert G.enabled(c) and not G.in_force(c)
        G.check_box(c, {}, [], ["SSL_CERT_FILE"], ["github.com:443"])     # it does not count: nothing is refused


def test_public_starts_without_gh_a_token_or_a_question_to_github(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from walls import cli

    def never(*args, **kw):
        raise AssertionError("called")

    for name in ("read_token", "fetch_login", "_gh_as_named"):
        monkeypatch.setattr(G, name, never)
    settings = cli._github_settings(cfg(read="public"), None, "apptainer")
    assert settings == {"mode": "public"}
    (tmp_path / "run").mkdir()
    gh = G.setup(settings, tmp_path, never, lambda *a: None)
    assert gh.token == "" and gh.scope == NOLOGIN and (tmp_path / "run" / G.CA_NAME).exists()


def test_the_relay_filters_the_hosts_the_certificate_names_also_when_they_are_listed() -> None:
    from walls import relay as R

    assert R._GITHUB_HOSTS == G.INTERCEPTED
    seen: List[str] = []

    class Filter:
        def handle(self, conn: socket.socket, host: str) -> None:
            seen.append(host)

    relay = R.Relay([f"{G.RAW}:443", f"{G.ASSETS}:443"], None, "", [], log=None)
    relay.github = Filter()  # type: ignore[assignment]
    relay.connect = lambda host, port: pytest.fail("tunnelled")  # type: ignore[method-assign,assignment]
    for host in (G.RAW, G.ASSETS):
        box, relay_end = socket.socketpair()
        relay._slots.acquire()
        t = threading.Thread(target=relay._handle, args=(relay_end,), daemon=True)
        t.start()
        box.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode())
        assert box.recv(1000).startswith(b"HTTP/1.1 200")
        t.join(5)
        box.close()
    assert seen == [G.RAW, G.ASSETS]


def test_the_box_environment_rewrites_ssh_remotes() -> None:
    env = G.box_env("/walls/net/run")
    assert env["GH_TOKEN"] == G.DUMMY_TOKEN and env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GH_TELEMETRY"] == "false"
    assert env["SSL_CERT_FILE"] == env["GIT_SSL_CAINFO"] == "/walls/net/run/ca-bundle.pem"
    count = int(env["GIT_CONFIG_COUNT"])
    assert {env[f"GIT_CONFIG_VALUE_{i}"] for i in range(count)} == set(G.SSH_FORMS)
    assert {env[f"GIT_CONFIG_KEY_{i}"] for i in range(count)} == {"url.https://github.com/.insteadOf"}


def test_git_rewrites_each_ssh_form_to_https(tmp_path: Path) -> None:
    env = {**G.box_env("/x"), "HOME": str(tmp_path), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
    for form in G.SSH_FORMS:
        out = subprocess.run(["git", "ls-remote", "--get-url", form + "alice/x.git"], cwd=tmp_path, env=env,
                             capture_output=True, text=True)
        assert out.stdout.strip() == "https://github.com/alice/x.git", (form, out.stdout, out.stderr)


def test_the_settings_are_checked() -> None:
    C.validate_table({"github": {"read": "list", "repos": ["lab/*", "bob/tool.py"], "login": "Alice-1"}}, "t")
    for table in ({"read": "yes"}, {"repos": ["lab"]}, {"repos": ["lab/a/b"]}, {"repos": ["*/x"]},
                  {"login": "a b"}, {"token_file": "relative/path"}):
        with pytest.raises(C.ConfigError):
            C.validate_table({"github": table}, "t")
    for key in ("github.login", "github.token_file", "github.gh"):
        assert key in C.GLOBAL_ONLY_KEYS
    merged = C.merge(C.merge(C.DEFAULTS, {"github": {"repos": ["a/*", "b/*"]}}), {"github": {"repos": ["a/x"]}})
    assert "github.repos" in C.REPLACE_LIST_KEYS and merged["github"]["repos"] in (["a/x"], ["a/*", "b/*", "a/x"])


# --- a whole connection, with a stand-in for GitHub ------------------------------

STORE, RESULTS = "productionresultssa13.blob.core.windows.net", "results-receiver.actions.githubusercontent.com"

@pytest.fixture(scope="module")
def pki(tmp_path_factory) -> Tuple[Path, ssl.SSLContext, ssl.SSLContext]:
    """A CA for the stand-in of GitHub, and the box's side made by `make_certificates`."""
    if not os.path.exists(G.OPENSSL):
        pytest.skip("no /usr/bin/openssl")
    base = tmp_path_factory.mktemp("pki")
    (base / "run").mkdir()
    server = G.make_certificates(base / "keys", base / "run")
    assert not (base / "keys" / "ca.key").exists() and not (base / "keys" / "leaf.key").exists()
    # the stand-in for GitHub: a certificate of its own CA, which the relay is told to trust
    up = base / "up"
    up.mkdir()
    subprocess.run([G.OPENSSL, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-keyout", "k.pem", "-out", "c.pem", "-days", "2", "-subj", "/CN=github.com",
                    "-addext", "subjectAltName=" + ",".join(f"DNS:{h}" for h in (*G.INTERCEPTED, STORE, RESULTS))],
                   cwd=up, check=True, capture_output=True, env={})
    github_side = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    github_side.load_cert_chain(str(up / "c.pem"), str(up / "k.pem"))
    relay_client = ssl.create_default_context(cafile=str(up / "c.pem"))
    return base, server, (github_side, relay_client)    # type: ignore[return-value]


class FakeGitHub:
    """Accepts TLS connections, records each request and answers with a fixed response."""

    def __init__(self, ctx: ssl.SSLContext, response: bytes = b"HTTP/1.1 200 OK\r\nSet-Cookie: s=1\r\n"
                                                                  b"Content-Length: 5\r\n\r\nhello") -> None:
        self.ctx, self.response, self.seen = ctx, response, []  # type: ignore[var-annotated]

    def connect(self, host: str, port: int) -> Tuple[socket.socket, bytes]:
        a, b = socket.socketpair()

        def serve() -> None:
            with self.ctx.wrap_socket(b, server_side=True) as s:
                data = b""
                while b"\r\n\r\n" not in data:
                    data += s.recv(65536)
                headers = data.split(b"\r\n\r\n")[0].lower()
                if b"content-length:" in headers:
                    n = int(headers.split(b"content-length:")[1].split(b"\r\n")[0])
                    while len(data.split(b"\r\n\r\n", 1)[1]) < n:
                        data += s.recv(65536)
                elif b"transfer-encoding: chunked" in headers:
                    while not data.endswith(b"0\r\n\r\n"):
                        data += s.recv(65536)
                self.seen.append(data)
                s.sendall(self.response)
        threading.Thread(target=serve, daemon=True).start()
        return a, b""


def through(pki, request: bytes, host: str = "api.github.com", scope: G.Scope = OWN,
            fake: FakeGitHub = None) -> Tuple[bytes, List[bytes]]:  # type: ignore[assignment]
    base, server, (github_side, relay_client) = pki
    fake = fake or FakeGitHub(github_side)
    notes: List[Tuple] = []
    gh = G.GitHub(scope, "gho_SECRETTOKEN", server, fake.connect, client=relay_client,
                  note=lambda *a: notes.append(a))
    box, relay_end = socket.socketpair()
    t = threading.Thread(target=gh.handle, args=(relay_end, host), daemon=True)
    t.start()
    ctx = ssl.create_default_context(cafile=str(base / "run" / G.BUNDLE_NAME))
    with ctx.wrap_socket(box, server_hostname=host) as tls:
        assert tls.selected_alpn_protocol() in (None, "http/1.1")
        tls.sendall(request)
        out = b""
        while True:
            chunk = tls.recv(65536)
            if not chunk:
                break
            out += chunk
    t.join(5)
    return out, fake.seen


def test_a_read_goes_through_with_the_token_and_without_cookies(pki) -> None:
    out, seen = through(pki, b"GET /repos/alice/x HTTP/1.1\r\nHost: evil.example\r\nAuthorization: token mine\r\n"
                             b"Accept: */*\r\n\r\n")
    assert out.startswith(b"HTTP/1.1 200 OK") and out.endswith(b"hello") and b"Set-Cookie" not in out
    assert len(seen) == 1 and b"Authorization: Bearer gho_SECRETTOKEN" in seen[0] and b"mine" not in seen[0]
    assert b"Host: api.github.com\r\n" in seen[0] and b"gho_SECRETTOKEN" not in out


def test_a_write_never_reaches_github(pki) -> None:
    out, seen = through(pki, b"POST /repos/alice/x/issues HTTP/1.1\r\nHost: api.github.com\r\n"
                             b"Content-Length: 2\r\n\r\n{}")
    assert out.startswith(b"HTTP/1.1 403 walls relay") and b"walls: POST on api.github.com" in out and seen == []


def test_a_second_request_on_the_connection_is_never_sent(pki) -> None:
    out, seen = through(pki, b"GET /user HTTP/1.1\r\nHost: api.github.com\r\n\r\n"
                             b"POST /repos/alice/x/issues HTTP/1.1\r\nHost: api.github.com\r\nContent-Length: 2\r\n\r\n{}")
    assert len(seen) == 1 and b"issues" not in seen[0] and out.count(b"HTTP/1.1 ") == 1


def test_a_mutation_never_reaches_github(pki) -> None:
    body = b'{"query":"mutation{addStar(input:{starrableId:\\"R\\"}){clientMutationId}}"}'
    out, seen = through(pki, b"POST /graphql HTTP/1.1\r\nHost: api.github.com\r\nContent-Type: application/json\r\n"
                             b"Content-Length: %d\r\n\r\n%s" % (len(body), body))
    assert b"403" in out.split(b"\r\n")[0] and seen == []


def test_a_query_is_sent_as_written_out_again(pki) -> None:
    body = b'{"query":"{viewer{login}}","variables":{"x":"\\u003c"}}'
    out, seen = through(pki, b"POST /graphql HTTP/1.1\r\nHost: api.github.com\r\nContent-Type: application/json; "
                             b"charset=utf-8\r\nTransfer-Encoding: chunked\r\n\r\n%x\r\n%s\r\n0\r\n\r\n"
                             % (len(body), body))
    assert out.startswith(b"HTTP/1.1 200") and len(seen) == 1
    sent = seen[0].split(b"\r\n\r\n", 1)
    assert b"Content-Length: %d" % len(sent[1]) in sent[0] and json.loads(sent[1])["variables"]["x"] == "<"


def test_a_gzipped_chunked_fetch_is_streamed(pki) -> None:
    import gzip

    data = gzip.compress(b"0011command=fetch0000" * 100)
    pieces = b"".join(b"%x\r\n%s\r\n" % (len(data[i:i + 500]), data[i:i + 500]) for i in range(0, len(data), 500))
    out, seen = through(pki, b"POST /alice/x.git/git-upload-pack HTTP/1.1\r\nHost: github.com\r\n"
                             b"Content-Type: application/x-git-upload-pack-request\r\nContent-Encoding: gzip\r\n"
                             b"Git-Protocol: version=2\r\nExpect: 100-continue\r\nTransfer-Encoding: chunked\r\n\r\n"
                        + pieces + b"0\r\n\r\n", host="github.com")
    assert out.startswith(b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 200 OK")
    sent = seen[0]
    assert b"Content-Encoding: gzip" in sent and b"Authorization: Basic " in sent and b"git-protocol: version=2" in sent
    body = sent.split(b"\r\n\r\n", 1)[1]
    assert b"".join(G._dechunk(body)) == data


def test_a_stranger_s_public_repository_is_read_without_the_token(pki) -> None:
    out, seen = through(pki, b"GET /stranger/x/info/refs?service=git-upload-pack HTTP/1.1\r\nHost: github.com\r\n\r\n",
                        host="github.com", scope=PUBLIC)
    assert out.startswith(b"HTTP/1.1 200") and b"authorization" not in seen[0].lower()
    out, seen = through(pki, b"GET /stranger/x/info/refs?service=git-upload-pack HTTP/1.1\r\nHost: github.com\r\n\r\n",
                        host="github.com", scope=OWN)
    assert b"403" in out.split(b"\r\n")[0] and seen == []


def test_the_relay_hands_github_hosts_to_the_filter_before_the_list(pki, tmp_path: Path) -> None:
    from walls import relay as R

    relay = R.Relay(["api.github.com:443", "github.com:22"])
    handled = []

    class Stub:
        def handle(self, conn, host):
            handled.append(host)
            conn.close()
    relay.github = Stub()
    for request, expect in ((b"CONNECT api.github.com:443 HTTP/1.1\r\n\r\n", b"200"),
                            (b"CONNECT github.com:22 HTTP/1.1\r\n\r\n", b"403"),
                            (b"CONNECT API.GitHub.com.:443 HTTP/1.1\r\n\r\n", b"200")):
        a, b = socket.socketpair()
        relay._slots.acquire()
        t = threading.Thread(target=relay._handle, args=(b,))
        t.start()
        a.sendall(request)
        assert expect in a.recv(100)
        a.close()
        t.join(5)
    assert handled == ["api.github.com", "api.github.com"]


def test_a_private_repository_asked_for_without_the_login_says_so(pki) -> None:
    def ask(host: str, path: bytes, status: bytes, scope: G.Scope = PUBLIC) -> bytes:
        fake = FakeGitHub(pki[2][0], b"HTTP/1.1 " + status + b"\r\nWWW-Authenticate: Basic realm=\"GitHub\"\r\n"
                                     b"Content-Length: 2\r\n\r\nno")
        return through(pki, b"GET " + path + b" HTTP/1.1\r\nHost: x\r\n\r\n", host, scope, fake)[0]

    fetch = b"/lab/x.git/info/refs?service=git-upload-pack"
    out = ask("github.com", fetch, b"401 Unauthorized")
    assert out.startswith(b"HTTP/1.1 403 ") and b"WWW-Authenticate" not in out
    assert b"without the login" in out and b"github.repos lab/x'" in out
    out = ask("api.github.com", b"/repos/lab/x", b"404 Not Found")
    assert out.startswith(b"HTTP/1.1 404 ") and b"without the login" in out
    json.loads(out.split(b"\r\n\r\n", 1)[1])
    out = ask("github.com", b"/alice/x.git/info/refs?service=git-upload-pack", b"401 Unauthorized")
    assert out.startswith(b"HTTP/1.1 403 ") and b"gh auth status" in out
    assert ask("api.github.com", b"/repos/alice/x/pulls/9", b"404 Not Found").endswith(b"no")


SIGNED = ("/github-production-release-asset/42/ab-cd?sp=r&sig=a%2Fb%3D&rscd=attachment%3B+filename%3Dx%2Etgz&jwt=e.y")


class Session:
    """Several connections of one box: one `GitHub`, with an answer of its own for each request."""

    def __init__(self, pki, scope: G.Scope, token: str = "gho_SECRETTOKEN") -> None:
        self.pki, self.fake, self.notes = pki, FakeGitHub(pki[2][0]), []  # type: ignore[var-annotated]
        self.gh = G.GitHub(scope, token, pki[1], self.fake.connect, client=pki[2][1],
                           note=lambda *a: self.notes.append(a))

    def ask(self, host: str, target: str, answer: bytes = b"", method: str = "GET", more: str = "",
            body: str = "") -> bytes:
        self.fake.response = answer or b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello"
        box, relay_end = socket.socketpair()
        t = threading.Thread(target=self.gh.handle, args=(relay_end, host), daemon=True)
        t.start()
        ctx = ssl.create_default_context(cafile=str(self.pki[0] / "run" / G.BUNDLE_NAME))
        out = b""
        with ctx.wrap_socket(box, server_hostname=host) as tls:
            tls.sendall(f"{method} {target} HTTP/1.1\r\nHost: {host}\r\n{more}\r\n{body}".encode())
            while chunk := tls.recv(65536):
                out += chunk
        t.join(5)
        return out


def redirect(target: str, host: str = G.ASSETS) -> bytes:
    return f"HTTP/1.1 302 Found\r\nLocation: https://{host}{target}\r\nContent-Length: 0\r\n\r\n".encode()


@pytest.mark.parametrize("host,path", [("github.com", "/alice/x/releases/download/v1/x.tgz"),
                                       ("api.github.com", "/repos/alice/x/releases/assets/42")])
def test_a_release_asset_is_read_from_the_address_github_gave_and_no_other(pki, host: str, path: str) -> None:
    s = Session(pki, OWN)
    out = s.ask(G.ASSETS, SIGNED)                                       # not redirected to it yet
    assert out.startswith(b"HTTP/1.1 403 ") and b"Start again from the github.com address" in out and not s.fake.seen
    assert "sig=" not in str(s.notes) and "/github-production-release-asset/42/ab-cd" in str(s.notes)
    assert SIGNED.encode() in s.ask(host, path, redirect(SIGNED))
    # as it is, and with the encodings as other programs write them; each time GitHub's own text is sent on
    for target in (SIGNED, SIGNED.replace("%2F", "%2f").replace("%2E", "."), SIGNED.replace("-", "%2D")):
        assert s.ask(G.ASSETS, target, more="Range: bytes=5-\r\nIf-Range: \"e\"\r\n").endswith(b"hello")
        sent = s.fake.seen[-1]
        assert sent.startswith(f"GET {SIGNED} HTTP/1.1\r\nHost: {G.ASSETS}\r\n".encode())
        assert b"authorization" not in sent.lower() and b"range: bytes=5-" in sent and b'if-range: "e"' in sent
    n = len(s.fake.seen)
    for target in (SIGNED[:-1] + "z", SIGNED + "&x=1", SIGNED.partition("?")[0], SIGNED.replace("%2F", "/")):
        assert s.ask(G.ASSETS, target).startswith(b"HTTP/1.1 403 "), target
    assert s.ask(G.ASSETS, SIGNED, method="PUT").startswith(b"HTTP/1.1 403 ") and len(s.fake.seen) == n
    # an address that has expired: what to do, and not a repository named by mistake
    out = s.ask(G.ASSETS, SIGNED, b"HTTP/1.1 403 Forbidden\r\nContent-Length: 2\r\n\r\nno")
    assert b"has expired" in out and b"github.repos" not in out and "sig=" not in str(s.notes)


def test_a_raw_file_github_com_does_not_find_is_asked_for_where_the_login_counts(pki) -> None:
    s, missing = Session(pki, PUBLIC), b"HTTP/1.1 404 Not Found\r\nContent-Length: 2\r\n\r\nno"
    out = s.ask("github.com", "/alice/x/raw/feature/a/my%20f.md?raw=true", missing)
    assert out.startswith(b"HTTP/1.1 302 ") and not s.notes
    assert b"\r\nLocation: https://raw.githubusercontent.com/alice/x/feature/a/my%20f.md\r\n" in out
    s.ask(G.RAW, "/alice/x/feature/a/my%20f.md")
    assert b"Authorization: token gho_SECRETTOKEN" in s.fake.seen[-1]
    # what GitHub does find is left as it is, and without the login the reason is said
    assert s.ask("github.com", "/alice/x/raw/main/f").endswith(b"hello")
    out = s.ask("github.com", "/lab/x/raw/main/f", missing)
    assert out.startswith(b"HTTP/1.1 404 ") and b"without the login" in out
    out = s.ask("github.com", "/alice/x/releases/download/v1/f", missing)
    assert out.startswith(b"HTTP/1.1 404 ") and b"gh release download -R alice/x" in out


def test_only_a_release_teaches_the_relay_an_address(pki) -> None:
    s = Session(pki, OWN)
    s.ask("github.com", "/stranger/x/releases/download/v1/f", redirect(SIGNED))         # refused: never asked
    s.ask("github.com", "/alice/x/raw/main/f", redirect(SIGNED))                        # not a release
    s.ask("api.github.com", "/repos/alice/x/contents/f", redirect(SIGNED))
    s.ask("github.com", "/alice/x/releases/download/v1/f", redirect(SIGNED, "evil.example"))
    s.ask("github.com", "/alice/x/releases/download/v1/f", redirect("/x", G.ASSETS + "@evil.example"))
    s.ask("github.com", "/alice/x/releases/download/v1/f", redirect(SIGNED).replace(b"302 Found", b"200 OK"))
    s.ask("github.com", "/alice/x/releases/download/v1/f",
          redirect(SIGNED).replace(b"Content-Length", b"Location: https://x.example/\r\nContent-Length"))
    assert not s.gh.assets._known


def test_the_oldest_address_is_forgotten_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(G, "MAX_ASSETS", 2)
    known = G.Assets()
    for name in ("a", "b", "a", "c"):                                   # a is given anew: b is the oldest then
        known.learn("github.com", "/alice/x/releases/download/v1/f", redirect("/" + name).split(b"\r\n\r\n")[0])
    assert known.find("/a") == "/a" and known.find("/c") == "/c"
    with pytest.raises(G.Refusal):
        known.find("/b")


def test_a_raw_file_has_the_login_only_in_the_scope_and_no_query(pki) -> None:
    s = Session(pki, PUBLIC)
    assert s.ask(G.RAW, "/alice/x/main/f?token=OTHER").endswith(b"hello")
    assert s.fake.seen[-1].startswith(b"GET /alice/x/main/f HTTP/1.1\r\nHost: raw.githubusercontent.com\r\n")
    assert b"Authorization: token gho_SECRETTOKEN" in s.fake.seen[-1] and b"OTHER" not in s.fake.seen[-1]
    s.ask(G.RAW, "/stranger/x/main/f")
    assert b"authorization" not in s.fake.seen[-1].lower()
    out = s.ask(G.RAW, "/stranger/x/main/f", b"HTTP/1.1 404 Not Found\r\nContent-Length: 2\r\n\r\nno")
    assert out.startswith(b"HTTP/1.1 404 ") and b"without the login" in out and b"github.repos stranger/x'" in out


def test_public_sends_no_token_on_any_host(pki) -> None:
    s = Session(pki, NOLOGIN, token="")
    for host, target in (("github.com", "/alice/x/info/refs?service=git-upload-pack"), ("api.github.com", "/repos/alice/x"),
                         ("api.github.com", "/rate_limit"), ("codeload.github.com", "/alice/x/zip/main"),
                         (G.RAW, "/alice/x/main/f")):
        assert s.ask(host, target, more="Authorization: token mine\r\n").endswith(b"hello"), target
        assert b"authorization" not in s.fake.seen[-1].lower() and b"mine" not in s.fake.seen[-1]
    n = len(s.fake.seen)
    out = s.ask("api.github.com", "/user")
    assert out.startswith(b"HTTP/1.1 403 ") and b"needs a GitHub login" in out and len(s.fake.seen) == n
    s.gh.scope = OWN                                                    # were a rule ever to ask for the login
    assert b"there is none" in s.ask("api.github.com", "/repos/alice/x") and len(s.fake.seen) == n


def test_a_refusal_is_json_for_the_api_and_text_for_git() -> None:
    def sent(host: str) -> Tuple[bytes, bytes]:
        a, b = socket.socketpair()
        with a, b:
            G.answer(b, 403, 'the "x" part', host)
            head, _, body = a.recv(4096).partition(b"\r\n\r\n")
        assert f"Content-Length: {len(body)}".encode() in head
        return head, body

    head, body = sent("api.github.com")
    assert b"application/json" in head and json.loads(body) == {"message": 'walls: the "x" part'}
    head, body = sent("github.com")
    assert b"text/plain" in head and body == b'walls: the "x" part\n'


def test_the_box_is_told_what_github_allows() -> None:
    from walls import info as I

    base = dict(folder="/p", folder_in_box="/p", network="relay", allow=["pypi.org:443"])
    text = I.render(I.Facts(**base, github="list", github_repos=["lab/*"]))
    assert "GitHub, read-only" in text and '"lab/*"' in text and "Everything that writes is refused" in text
    assert "Other repositories are refused" in text and text.isascii()
    assert "GitHub, read-only" not in I.render(I.Facts(**base))
    assert "Other public repositories are read" in I.render(I.Facts(**base, github="own", github_public=True))
    text = I.render(I.Facts(**base, github="public"))
    assert "without a login" in text and "user's login" not in text and "Everything that writes is refused" in text
    assert text.isascii()


class Hops(FakeGitHub):
    """A stand-in for GitHub and its storage hosts: an answer for each host, and the hosts connected to."""

    def __init__(self, ctx: ssl.SSLContext, answers: Dict[str, bytes]) -> None:
        super().__init__(ctx)
        self.answers, self.hosts = answers, []  # type: ignore[var-annotated]

    def connect(self, host: str, port: int) -> Tuple[socket.socket, bytes]:
        self.hosts.append(host)
        if host not in self.answers:
            raise OSError("no such host")
        self.response = self.answers[host]
        return super().connect(host, port)


LOG = b"HTTP/1.1 200 OK\r\nContent-Length: 7\r\n\r\nthe log"
JOB = "/repos/alice/x/actions/jobs/42/logs"


def ask_log(pki, answers: Dict[str, bytes], path: str = JOB) -> Tuple[bytes, Hops]:
    fake = Hops(pki[2][0], answers)
    request = f"GET {path} HTTP/1.1\r\nHost: x\r\nUser-Agent: from-the-box\r\nRange: bytes=1-\r\n\r\n"
    return through(pki, request.encode(), fake=fake)[0], fake


@pytest.mark.parametrize("path", [JOB, "/repos/alice/x/actions/runs/7/logs",
                                  "/repos/alice/x/actions/runs/7/attempts/2/logs",
                                  "/repos/alice/x/actions/artifacts/9/zip"])
@pytest.mark.parametrize("hops", [(STORE,), (RESULTS,), (RESULTS, STORE)])
def test_a_log_or_an_artifact_is_fetched_by_the_relay(pki, path: str, hops: Tuple[str, ...]) -> None:
    signed = "/actions-results/a/job.txt?sig=a%2Fb%3D&se=2026"
    chain = ("api.github.com", *hops)
    answers = {h: redirect(signed, onward) for h, onward in zip(chain, hops)}
    out, fake = ask_log(pki, {**answers, hops[-1]: LOG}, path)
    assert out.startswith(b"HTTP/1.1 200") and out.endswith(b"the log") and b"sig=" not in out
    assert fake.hosts == list(chain) and b"Authorization: Bearer" in fake.seen[0]
    for host, sent in zip(hops, fake.seen[1:]):             # GitHub's address, and nothing of the box or the login
        assert sent == (f"GET {signed} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: walls\r\nAccept: */*\r\n"
                        "Connection: close\r\n\r\n").encode()


@pytest.mark.parametrize("path,host", [
    (JOB, "evil.blob.core.windows.net"), (JOB, STORE + ".evil.example"), (JOB, "x@" + STORE), (JOB, STORE + ":444"),
    ("/repos/alice/x/contents/logs", STORE), ("/repos/alice/x/actions/jobs/42", STORE),
    ("/repos/alice/x/actions/artifacts/9", STORE), ("/repos/alice/x/actions/artifacts/9/tar", STORE)])
def test_the_relay_follows_only_a_log_or_an_artifact_and_only_to_github_s_storage(pki, path: str, host: str) -> None:
    out, fake = ask_log(pki, {"api.github.com": redirect("/x?sig=1", host), STORE: LOG}, path)
    assert out.startswith(b"HTTP/1.1 302") and fake.hosts == ["api.github.com"]


def test_a_log_that_cannot_be_had_says_why(pki) -> None:
    first = {"api.github.com": redirect("/x?sig=1", STORE)}
    for answers, status, said in (
            ({}, b"502", b"could not be reached"),
            ({STORE: b"HTTP/1.1 404 Gone\r\nContent-Length: 0\r\n\r\n"}, b"404", b"answered 404"),
            ({STORE: b"HTTP/1.1 403 No\r\nContent-Length: 5\r\n\r\nsig=1"}, b"502", b"answered 403"),
            ({STORE: redirect("/y", "evil.example")}, b"502", b"answered 302"),
            ({STORE: redirect("/x?sig=1", STORE)}, b"502", b"redirected too often")):
        out, fake = ask_log(pki, {**first, **answers})
        assert out.startswith(b"HTTP/1.1 " + status) and said in out and b"sig=" not in out
        assert STORE.encode() in out or said == b"redirected too often"
        assert len(fake.hosts) <= 1 + G.MAX_STORE_HOPS


@pytest.mark.parametrize("page", ["hooks", "hooks/12", "hooks/12/deliveries/3", "h%6Foks", "Hooks", "hooks.json",
                                  "secret-scanning/alerts", "secret%2Dscanning/alerts/1"])
def test_pages_that_can_hold_secrets_are_refused(page: str) -> None:
    path, query = G.check_target(f"/repos/alice/x/{page}")
    with pytest.raises(G.Refusal, match="can hold secrets"):
        G.decide("api.github.com", "GET", path, query, OWN)


def test_a_repository_or_a_page_with_a_name_like_those_is_read() -> None:
    for path in ("/repos/alice/hooks", "/repos/alice/hooks/issues", "/repos/alice/x/contents/hooks",
                 "/repos/alice/x/hooks-are-fine"):
        assert G.decide("api.github.com", "GET", path, "", OWN).token


CLONE = b'{"id": 1, "temp_clone_token": "ABCDEFSECRET", "name": "x", "parent": {"temp_clone_token":"OTHERSECRET"}}'
CLEAN = CLONE.replace(b"ABCDEFSECRET", b"x" * 12).replace(b"OTHERSECRET", b"x" * 11)


def test_a_token_to_clone_with_is_written_over_wherever_the_pieces_end() -> None:
    long = b" " * 5000 + CLONE + b" " * 5000 + CLONE
    for cut in range(1, len(CLONE)):
        assert b"".join(G.without_clone_token([CLONE[:cut], CLONE[cut:]])) == CLEAN
    assert b"".join(G.without_clone_token(long[i:i + 7] for i in range(0, len(long), 7))) == \
        b" " * 5000 + CLEAN + b" " * 5000 + CLEAN
    untouched = b'{"temp_clone_token": null, "body": "\\"temp_clone_token\\": \\"text\\"", "temp_clone_token": ""}'
    assert b"".join(G.without_clone_token([untouched])) == untouched


def test_the_api_s_answer_reaches_the_box_without_it(pki) -> None:
    session = Session(pki, OWN)
    chunked = b"".join(b"%x\r\n%s\r\n" % (len(p), p) for p in (CLONE[:40], CLONE[40:])) + b"0\r\n\r\n"
    for head_line, body, sent in ((b"Content-Length: %d" % len(CLONE), CLONE, CLEAN),
                                  (b"Transfer-Encoding: chunked", chunked, b"%x\r\n%s\r\n0\r\n\r\n" % (len(CLEAN), CLEAN)),
                                  (b"X-Nothing: said", CLONE, CLEAN)):
        out = session.ask("api.github.com", "/repos/alice/x", b"HTTP/1.1 200 OK\r\n" + head_line + b"\r\n\r\n" + body,
                          more="Accept-Encoding: gzip\r\nRange: bytes=30-60\r\n")
        assert out.split(b"\r\n\r\n", 1)[1] == sent and b"SECRET" not in out
        asked = session.fake.seen[-1].lower()
        assert b"accept-encoding: identity\r\n" in asked and b"range:" not in asked
    out = session.ask("api.github.com", "/repos/alice/x",
                      b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: 4\r\n\r\nABCD")
    assert out.startswith(b"HTTP/1.1 502") and b"ABCD" not in out
    # a file of the repository comes as it is, also in part
    text = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(CLONE) + CLONE
    assert session.ask("api.github.com", "/repos/alice/x/contents/a.json", text,
                       more="Range: bytes=0-9\r\n").endswith(CLONE)
    assert b"range: bytes=0-9" in session.fake.seen[-1].lower()


def test_graphql_does_not_give_it_either() -> None:
    query = json.dumps({"query": '{repository(owner:"a",name:"b"){t:tempCloneToken}}'}).encode()
    with pytest.raises(G.Refusal, match="it is a login"):
        G.check_graphql(query)


# --- a login that expires while the box runs ---------------------------------------

class Renewing(Session):
    """A box whose login is replaced: GitHub takes ``valid`` only, and gh gives what is in ``gh``."""

    def __init__(self, pki, monkeypatch: pytest.MonkeyPatch, account: str = "alice") -> None:
        super().__init__(pki, OWN, "gho_OLD")
        self.valid, self.from_gh, self.reads = "gho_OLD", "gho_OLD", 0

        def renew() -> str:
            self.reads += 1
            return self.from_gh

        self.gh.renew = renew
        monkeypatch.setattr(G, "fetch_login", lambda token, onward: account)
        connect = self.fake.connect

        def answers(host: str, port: int) -> Tuple[socket.socket, bytes]:
            ok = self.gh.token == self.valid
            self.fake.response = (b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello" if ok
                                  else b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 2\r\n\r\nno")
            return connect(host, port)

        self.gh.onward = answers


def test_a_login_that_was_replaced_is_read_anew_and_the_request_sent_again(pki, monkeypatch) -> None:
    s = Renewing(pki, monkeypatch)
    assert s.ask("api.github.com", "/repos/alice/x").endswith(b"hello") and s.reads == 0
    s.valid = s.from_gh = "gho_NEW"
    for host, target in (("api.github.com", "/repos/alice/x"), ("github.com", "/alice/x.git/info/refs?service=git-upload-pack")):
        s.gh.token = "gho_OLD"
        assert s.ask(host, target).endswith(b"hello"), target
    assert s.gh.token == "gho_NEW" and s.reads == 2 and not s.notes
    query = '{"query":"query { viewer { login } }"}'                             # as 'gh repo view' asks
    s.gh.token = "gho_OLD"
    out = s.ask("api.github.com", "/graphql", method="POST",
                more=f"Content-Type: application/json\r\nContent-Length: {len(query)}\r\n", body=query)
    assert out.endswith(b"hello") and b"viewer" in s.fake.seen[-1] and b"Bearer gho_NEW" in s.fake.seen[-1]


def test_a_refused_login_that_was_not_replaced_is_passed_on_once(pki, monkeypatch) -> None:
    s = Renewing(pki, monkeypatch)
    s.valid = "gho_OTHER"
    assert s.ask("api.github.com", "/repos/alice/x").startswith(b"HTTP/1.1 401 ") and len(s.fake.seen) == 1
    s.from_gh = "gho_WRONG"                                                      # another one, refused too
    assert s.ask("api.github.com", "/repos/alice/x").startswith(b"HTTP/1.1 401 ") and len(s.fake.seen) == 3


def test_the_login_of_another_account_is_not_taken(pki, monkeypatch) -> None:
    s = Renewing(pki, monkeypatch, account="mallory")
    s.valid = s.from_gh = "gho_NEW"
    assert s.ask("api.github.com", "/repos/alice/x").startswith(b"HTTP/1.1 401 ")
    assert s.gh.token == "gho_OLD" and "logged in as mallory now" in str(s.notes) and "gho_" not in str(s.notes)


def test_the_login_is_read_anew_before_it_is_refused(pki, monkeypatch) -> None:
    s = Renewing(pki, monkeypatch)
    s.valid = s.from_gh = "gho_NEW"
    s.gh._read_at -= G.RENEW_AFTER
    assert s.ask("api.github.com", "/repos/alice/x").endswith(b"hello") and len(s.fake.seen) == 1
    s.ask("api.github.com", "/repos/alice/x")
    assert s.reads == 1                                                          # not for every request


def test_gh_is_not_run_again_once_a_box_can_write_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from walls import walled as W

    monkeypatch.setenv("WALLS_HOME", str(tmp_path / ".walls"))
    (tmp_path / "tools").mkdir()
    monkeypatch.chdir(tmp_path)
    settings = {"walls_home": str(tmp_path / ".walls"), "checked": {"the gh": str(tmp_path / "tools" / "gh")}}
    G._still_safe(settings)
    W.add(tmp_path / "tools", "folder")
    with pytest.raises(G.SetupError, match="a box can write to now"):
        G._still_safe(settings)


def test_gh_gets_the_proxy_to_replace_a_login_through(tmp_path: Path) -> None:
    gh = tmp_path / "gh"
    gh.write_text('#!/bin/sh\n[ "$https_proxy" = http://proxy:1 ] && echo gho_0123456789012345678901234567890123\n')
    gh.chmod(0o755)
    settings = {"gh": str(gh), "home": str(tmp_path), "gh_config": str(tmp_path),
                "proxies": G.proxies({"https_proxy": "http://proxy:1", "SECRET": "x"})}
    assert G.read_token(settings).startswith("gho_") and settings["proxies"] == {"https_proxy": "http://proxy:1"}
