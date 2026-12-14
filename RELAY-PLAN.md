# A network relay for boxes without network (plan C22)

Status: built, reviewed and run for real on 2026-12-12; the setting is on offer from the release after 0.4.3. What was not run is in `OPEN-ITEMS.md`; step 3 fell away with decision R5. Earlier status: being built since 2026-12-13 (a date written a day ahead). The owner decided R1 to R8 that day
(table at the end). One hostile review was made of the first draft
(2026-12-11); its twelve findings are worked in. Where a section below
differs from the decisions (jobs, R5), the decisions hold.

## What it is for

A box has the network of its host: the internet, other machines, every
service on the host's `localhost`. With `apptainer.network = none` (built,
plan C13a) a box has none of it, and then an agent that talks to an API
cannot run in it. The relay is the in-between: a box without network that
can reach the addresses you named and nothing else.

What it protects against: a program in the box connecting to your own
services on the host and to other machines of the site. It narrows where a
box can send your files, but it does not stop that: any allowed host that
takes uploads is a place to send them. What it does not protect against is
in the section before the steps.

## What was measured (plan B7, 2026-12-11)

- `--net --network none` works here without root, with and without `--pid`,
  on the front end and on a compute node. `lo` is up in such a box.
- A unix socket file in a mounted folder (read-only or read-write mount)
  can be connected to from such a box. A relay process on the host that
  listened there and connected onward reached `api.anthropic.com` from the
  box.
- Compute nodes reach the internet only through the site's proxy
  (`http://proxy-default:3128`, no login). The front end also reaches it
  directly. The proxy passes `CONNECT` to `github.com` on ports 443 and 22,
  so the proxy itself narrows nothing.

## The design

### One relay per box, on the host, as a child of walls

walls starts the relay before the box and ends it after. It is a small
process of walls' own code (Python, standard library only), not a program
found on `PATH`. It listens on a unix socket file in the box's run folder:
a folder of its own per box on node-local storage, as the Slurm broker's
is, mode 0700, never inside a place a box can write and not inside the
box's work folder. It is a fresh folder made for this (`mkdtemp`), with a
check that the socket's path fits the limit of 108 characters; the broker's
folder function is not reused, since its messages speak of Slurm. The
folder is mounted into the box read-only at `/walls/net` and holds the
socket and nothing else: the relay writes no log or other file there.

The relay holds a pipe from walls as the guard does (plan C12) and ends
when it closes, so it does not outlive a walls that was killed.

A box without Slurm access has no walls process beside it today only in
the sense that walls waits for it; walls is there for the whole life of
every box (plan C2), and the guard of plan C12 ends the box if walls dies.
The relay is started by walls and is ended with the box by the same two.
If the relay dies, the box loses its network and nothing else happens: it
fails closed.

### What the box sees

Inside the box a second small program, `walls-net`, listens on
`127.0.0.1:3128` and passes every connection to the socket file. It is
started as the first thing in every box under `relay`, not by the shell's
start file: an interactive box, `walls -- command`, `walls claude` and a
job's box all get it. Every proxy variable of the host, in both spellings
and with `all_proxy` and `ftp_proxy`, is left out of the box, as under
`none` today; walls sets `http_proxy` and `https_proxy` in both spellings
to `http://127.0.0.1:3128` and `no_proxy` to `localhost,127.0.0.1`. A
program that ignores proxy variables, or resolves names itself before
connecting, does not work in such a box. So programs in the box use an ordinary HTTP proxy on `localhost`,
which Claude Code, `curl`, `pip`, `git` over https and `pixi` all know how
to use. `walls-net` runs in the box and is the box's to tamper with; it
holds no rule. Every rule is in the relay on the host.

The relay speaks only the proxy's `CONNECT host:port` request. It answers
anything else with 405. The request is read strictly:

- Only the form `CONNECT name:port HTTP/1.x`. The port is one to five
  ASCII digits (not what Python's `int()` takes: no sign, underscore or
  other digits). No user part, no path. One trailing dot on the name is
  removed before the comparison. An IPv6 address is `[address]:port`.
- The header is at most 8 KiB and must be complete within a deadline.
- Bytes the box sent after the end of the header are held back until the
  onward connection stands; nothing of the box's request is passed on
  before that, and its headers never are.
- When the relay goes through the site's proxy, it reads the proxy's
  answer exactly to the end of its header. Anything but 200 becomes a
  fixed 502 for the box: the proxy's own text (a 407 with a realm, an
  error page) does not reach it. Plain `http://` requests through a proxy (`GET
http://...`) are refused: they would need the relay to read and rewrite
requests, and everything worth reaching is https.

### The rule: a list of hosts and ports

A new setting, global only, a list of `host:port` entries:

    walls config set network.allow api.anthropic.com:443 --global
    walls config add network.allow github.com:443 --global

- Global only, for the reason `apptainer.network` is: all boxes share one
  box home, so a looser rule for one folder is a looser rule for all.
  (Changed 2026-12-14 by the owner's choice, 0.4.10: both settings can be
  set for one folder, whose hosts add to those for all folders, so that
  `walls permissions` changes the current folder only. The reason above
  still holds and is said in the help and the guide: a folder's list keeps
  order between projects and is not a wall between their boxes.)
- Names are compared as text, lower-cased, exact. No wildcard in the first
  version. An IP address in a `CONNECT` is refused unless that literal
  address is on the list.
- The relay resolves nothing for the box and tells the box nothing about
  names that are not on the list (the answer is 403 for all of them).
- Ports are part of the entry. `github.com:443` does not allow
  `github.com:22`.
- The list is read when the relay starts. A box that is running keeps the
  list it started with; a list you tighten holds for boxes started after.
- With `apptainer.network = none` and an empty list there is no relay and
  no `walls-net`: today's behaviour.

The setting that turns it on stays `apptainer.network`. It gets a third
value: `host` (all of the host's network, the default), `none` (no
network), `relay` (no network but the list). A list with `network = host`
has no effect and `walls doctor` says so.

### Onward: with the site's proxy, or without

The relay connects onward as the host would:

- If the host has `https_proxy` set (when walls starts) and the target is
  not covered by `no_proxy`: the relay sends its own `CONNECT host:port` to
  that proxy, with the host and port from its list (never the bytes the box
  sent), and joins the two connections when the proxy answers 200.
- Otherwise it connects to the host and port directly.

On the direct path the relay resolves the name once, on the host, and
checks every address it got before connecting to exactly that address:
loopback, link-local, the private ranges, the unique-local and mapped IPv6
forms and the host's own addresses are refused, unless the entry on the
list is that literal address. Without this an allowed name whose DNS (or
`/etc/hosts`) gives `127.0.0.1` would reach what `none` keeps out. On the
proxy path the proxy resolves the name, and the relay cannot check the
address: a name on the list that the proxy resolves to a machine of the
site is reached. That limit is stated in the documentation.

On a host where both ways work (the front end here) the relay goes through
the proxy when one is set, as other programs on the host do, and never
falls back to a direct connection when the proxy refuses (R7).

A proxy value that holds a login (`user:password@`) is used by the relay
for its own `CONNECT` and never reaches the box. This removes the limit of
plan C18a for such sites: today the box gets no proxy at all there.

### Jobs

Today a job's start reads only the job's record (`spec.json`) and no
configuration, takes the Apptainer command stored at submission, and
replaces itself with the box (`exec`). Slurm gives the job no environment
of the submitting shell (`--export=NIL`). All three change under `relay`,
and only under `relay`:

- The broker writes into the job's record, at submission: that the box was
  under `relay`, the list as it was then, and the host's proxy and
  `no_proxy` values (the record is in the ledger, which no box can read).
  The job's relay takes the proxy from the record and never from the
  job's environment, which a prolog or the box's `--export` could set.
- At the job's start the list in the record is used, cut down to the
  entries that are also in the configuration then (the job's start reads
  the global configuration for this one key). So a list tightened after
  submission holds for pending jobs, and a list loosened after submission
  does not widen them. If the setting is `none` by then, the job has no
  network. A job never gets `host` when it was submitted under `relay` or
  `none`.
- The stored command is kept as it is but for the network part: `--net
  --network none`, the mount of the relay's folder and the proxy variables
  are put in at the job's start.
- The job's start does not replace itself with the box. It stays as the
  parent, as walls does for an interactive box (`supervise`, with the
  guard), starts the relay in a fresh folder under the job's `TMPDIR`,
  runs the box as a child, and passes on its exit code and the signals
  Slurm sends to the batch process (`scancel` and the TERM before the time
  limit reach only that process, so they must be passed on).
- If the relay cannot be started, the job ends with an error in its log
  before the box runs. This is after the job was marked as started, so the
  job is used up, as with every other failure at that point.

### ssh and git over ssh

Not in the first version. An ssh connection through an HTTP proxy needs a
`ProxyCommand` in the box, and a box that may reach `github.com:22` with
your key could push; the box has no key of yours and `walls push` exists
so that it needs none. git over https to a host on the list works through
the relay (for reading; a box has no credentials). The documentation says:
push with `walls push`, fetch over https.

## What stays possible for a box (not protected)

- **Sending your files away.** The list stops a box from reaching your own
  services and the site's machines. It does not stop it from sending away
  what it can read. A box that may reach `api.anthropic.com` can send it
  anything, under an account and key of someone else's too. A box that may
  reach a storage or CDN name (the hosts an installer downloads from are
  such names) can upload to anybody's bucket there. A box that may reach
  `github.com:443` can read any public repository and, with a token it
  found, write to one. The list says where to, not what and not to whom.
- **Machines of the site through the proxy.** See "Onward": on the proxy
  path the relay does not see the address a name resolves to.
- **Hosts behind one name.** A name on the list is whatever its DNS says,
  and a large service behind one name (a CDN, a cloud front end) is all
  reachable under it, including other customers' sites on the same name
  where the service routes by a header the box controls inside TLS.
- **The proxy's own view.** The site's proxy sees the names the relay asks
  for, as it does today.
- **The Slurm broker.** It is a socket file like the relay's and is not
  affected. A box with Slurm access and `relay` still submits jobs; their
  boxes follow the same rule.
- **A box that shares the host's processes** (`--no-private-pid`) can
  signal the relay as it can signal walls. Whether it can read the relay's
  memory or environment (where a proxy login would be) was not tried for a
  relay; B3 found environments of host processes unreadable from such a
  box here, on this kernel and setting. Proposed (R8): `relay` is refused
  with a shared process namespace, as Slurm access is.

## Steps

1. The relay process and its tests with a stand-in proxy: allowed and
   refused targets, a proxy with a login, `no_proxy`, a target that does
   not answer, many connections at once (a bound, as the broker has), a
   client that sends nothing (a deadline before `CONNECT` is complete, none
   after: connections to an API are long).
2. `walls-net` in the box and the proxy variables; `apptainer.network =
   relay` and `network.allow` in the configuration, both global only;
   `walls doctor` lines.
3. The job's start as a supervisor instead of `exec`, for `relay` only,
   with the guard; the spec records the network setting at submission.
4. Real runs, scripts in `test/cluster/`: Claude Code's installer and
   `claude --version` and one API call from a box with only
   `api.anthropic.com:443` and the installer's hosts allowed; `curl` to a
   host not on the list (403) and to an IP address; the same from a job;
   the host's own `localhost` listener not reachable, by address and
   through a name on the list that resolves to `127.0.0.1` (direct path,
   front end); a job submitted under one list and started under a tighter
   and under a looser one; walls killed (the guard ends the box, and the
   relay ends by its pipe).
5. Documentation: README section, the limits above, changelog.

## Decisions for the owner

- **R1.** Build it at all, or stay with `host` and `none`? The work is
  about the size of the Slurm broker's first version.
- **R2.** Refuse plain `http://` through the relay (proposed), or pass it
  for hosts on the list with port 80?
- **R3.** Wildcards (`*.anthropic.com:443`): none in the first version
  (proposed), or from the start?
- **R4.** Should `walls setup` offer a starting list, or leave the list
  empty until you fill it? Proposed: empty, and `walls claude install`
  keeps `--with-network` for the download. The installer's hosts are
  storage names that anybody can upload to, so a default list with them
  would make the relay worth little.
- **R5.** Jobs under `relay`: the job's start stays as supervisor
  (proposed). The alternative is no network at all in jobs of a `relay`
  box, which is simpler and stricter.
- **R6.** A job's list: the list at submission cut down by the list at the
  job's start (proposed), or simply the list at submission, as a job keeps
  everything else from its submission?
- **R7.** On a host where both work: through the site's proxy when one is
  set (proposed; the relay cannot then check resolved addresses), or
  always direct where possible (addresses are checked, but the site may
  not want direct connections)?
- **R8.** Refuse `relay` in a box that shares the host's processes
  (proposed), or allow it with a warning?

### What was recommended when the plan was put off (2026-12-12)

These are Claude's recommendations as given to the owner, who decided none
of them:

| | Recommendation |
|---|---|
| R1 | Build it if reaching the host's and the site's services is the worry; it does little against files being sent away |
| R2 | Refuse plain http |
| R3 | No wildcards in the first version |
| R4 | An empty list |
| R5 | No network in jobs of a relay box, other than the plan proposes: step 3 (the job's start as supervisor) then drops out |
| R6 | Falls away with R5; otherwise the list at submission cut down by the list at the job's start |
| R7 | Through the site's proxy when one is set |
| R8 | Refuse `relay` in a box that shares the host's processes; the relay then works only where boxes have their own process namespace |

### Decided by the owner (2026-12-13)

| | Decision |
|---|---|
| R1 | Build it |
| R2 | Plain http is refused |
| R3 | No wildcards |
| R4 | The list is empty until the owner fills it |
| R5 | No network in the box of a job that a relay box submits. The section "Jobs" above and step 3 are not built |
| R6 | Falls away with R5 |
| R7 | Through the site's proxy when one is set; no fallback to a direct connection |
| R8 | `relay` is refused in a box that shares the host's processes |

Changed while building: the folder mounted in the box has two parts, as
the Slurm broker's has: `/walls/net/run` with the socket and nothing else,
and `/walls/net/bin` with `walls-net`, both read-only. `walls-net` is a
perl program, since perl is what an image is known to have.
