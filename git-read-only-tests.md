# Testing read-only GitHub (`github.read`, walls 0.4.24)

**Still to run, in one session (2026-12-23):** install walls from the branch `github-read-public` on the host first, then:

1. Section 1, then section 2 (several commands are now refused by themselves; those were tried without a box).
2. Section 4, the part on raw files and release assets of a private repository.
3. Section 6, with `$OTHER` and `github.public` on, and the reason shown for a private repository off the list.
4. Section 7: `raw` and `release-assets` now answer `walls:`.
5. Section 10, in a real box: that it starts with the login hidden, one clone, one `pip` and one `gh repo view`, Claude Code itself, and the host part at the end. The rest ran against GitHub through the relay on 2026-12-23 (`TESTED.md`).
6. Section 11: 11.1 (the time), 11.5, 11.6 with your own `gh`, 11.9, 11.11 and the preset. The other rows ran in a terminal on 2026-12-23.
7. Section 9, for refusals that should not be there.

The other sections passed on 2026-12-23 with walls 0.4.24. Do them on a compute node: a box under the relay needs a process namespace of its own, which the front end does not give.

Where each step runs:

- **HOST**: a shell on the compute node, outside any box (`srun --pty bash`, without `walls`).
- **BOX**: a shell inside a box started from that host shell (`walls`, or `walls -- bash`).

Write down what each step printed. A step that does not do what it says is a finding, and so is a refusal whose text does not say why.

You need:

- a private repository of your own (under your login, not an organization: see the end of section 1) with a few branches, two open pull requests and two issues (`OWN=you/private-repo` below);
- a repository of your own with more than 50 tags, or one you can tag (`TAGS=you/tagged-repo`);
- a public repository of someone else (`OTHER=cli/cli`);
- a test folder that is a fresh clone of `OWN`, made on the host with an **SSH** remote: `git clone git@github.com:$OWN.git ~/ghtest`.

---

## 1. Host: preparation

```bash
walls --version                                  # 0.4.24
gh auth token --hostname github.com | cut -c1-4  # gho_ or ghp_ (never paste the whole token anywhere)
gh api user --jq .login                          # your login, used below as LOGIN
```

If `gh auth token` fails or asks for a keyring, log in again with `gh auth login --insecure-storage`. walls cannot read a login kept in a desktop keyring.

```bash
cd ~/ghtest
walls config get apptainer.network               # must be relay; else:
walls config set apptainer.network relay --global
walls net list                                   # note whether the github preset is on
walls net remove github --global                 # and for this folder, if it was added here:
walls net remove github
walls config set github.read own --global
```

`own` covers only repositories under the login itself (`LOGIN/...`). A repository of an organization, such as `munch-group/ghtest`, is outside it, also when you own the organization. If `OWN` or `TAGS` belongs to an organization, use `list` for this folder instead. `list` replaces `own`, so name both repositories:

```bash
cd ~/ghtest
walls config set github.read list
walls config add github.repos "$OWN"
walls config add github.repos "$TAGS"
```

Settings are read when a box starts: quit the box and start a new one after a change.

---

## 2. Host: boxes that must not start

Each of these should stop before a box starts and name the reason. Undo each change before the next step.

| # | Change | Expected refusal names |
|---|---|---|
| 2.1 | none yet: `github.login` is not set | the login gh has, and the command `walls config set github.login LOGIN --global` |
| 2.2 | `walls config set github.login someone-else --global` | both logins |
| 2.3 | `walls config set github.login LOGIN --global` and `walls net allow github` | *the command itself is refused*: `network.allow`, the GitHub hosts |
| 2.4 | `walls config add network.allow ghcr.io:443 --global` | *the command itself is refused*: `ghcr.io:443` |
| 2.5 | `walls config add network.allow 140.82.121.4:443 --global` | *the command itself is refused*: the address |
| 2.6 | `walls --ro ~/.config` | `~/.config/gh`, where the login is kept |
| 2.7 | `walls config add shell.env_pass GITHUB_TOKEN` | *the command itself is refused*: `GITHUB_TOKEN` |
| 2.8 | `walls config add shell.env_pass SSL_CERT_FILE` | *the command itself is refused*: `SSL_CERT_FILE` |
| 2.9 | `walls config set github.token_file ~/gh-token --global`, with that file at mode 0644 | `0600` |
| 2.10 | on the front end (not in a job): `walls` | a process namespace of its own |

For each one: `walls -- true`, then look at the message and undo the change. Where the command itself is refused nothing was written, and there is nothing to undo or start. When `github.read` is set for this folder only, 2.4 and 2.5 are not refused, because `--global` changes the other folders: they warn that boxes in this folder will not start, and are written. Undo them with `walls config remove network.allow ENTRY --global`. Undo 2.9 with `walls config unset github.token_file --global`.

Run `walls config --help` if a subcommand name differs from these.

Leave `github.login` set to your login after this section.

---

## 3. Box: what it is given

Start a box in `~/ghtest`: `walls` (it takes a few seconds longer than before, because the login is checked with GitHub first).

Set the names again in every new box (and in the host shell), each with its owner:

```bash
OWN=munch-group/ghtest        # owner/name, not only the name
TAGS=owner/tagged-repo
OTHER=cli/cli
PR=1                          # a number from: gh pr list -R $OWN
ISSUE=3                       # a number from: gh issue list -R $OWN
```

Issues and pull requests share one series of numbers, so number 1 may be either, or closed.

```bash
env | grep -E '^(GH_|GIT_|SSL_CERT|REQUESTS_CA|CURL_CA|NODE_EXTRA)' | sort
```

Expected:

- `GH_TOKEN=walls-relay`: a dummy, not your token;
- `GIT_TERMINAL_PROMPT=0`;
- `GIT_CONFIG_COUNT=6` with six `url.https://github.com/.insteadOf` entries;
- the CA variables all point into `/walls/net/run/`.

The token must not be anywhere in the box:

```bash
T=gho_                                       # the first 4 characters printed in step 1
grep -rs "$T" /walls ~ /proc/*/environ 2>/dev/null | head    # nothing
ls /walls/net/run/                           # ca-bundle.pem, walls-ca.pem, relay.sock; no key
openssl x509 -in /walls/net/run/walls-ca.pem -noout -text | grep -A6 'Name Constraints'   # the five GitHub names
grep -A25 'GitHub, read-only' /walls/info/info.txt   # the text Claude reads about it
```

---

## 4. Box: reads that must work

```bash
git remote -v                                  # git@github.com:... (SSH, as cloned on the host)
git ls-remote --get-url origin                 # https://github.com/... (rewritten)
git fetch --all --prune && git status          # works
git pull                                       # works (make a commit on GitHub's web page first, to have something to pull)
git clone https://github.com/$OWN.git /tmp/c1  # works
git clone git@github.com:$TAGS.git /tmp/c2     # SSH form, many tags: works
cd /tmp/c2 && git fetch --tags && cd -         # works (a fetch with many 'have' lines, which git gzips)

gh repo view $OWN
gh pr list -R $OWN
gh pr view $PR -R $OWN
gh pr diff $PR -R $OWN
gh pr checks $PR -R $OWN
gh issue list -R $OWN
gh issue view $ISSUE -R $OWN
gh api repos/$OWN --jq .full_name
gh api repos/$OWN/commits --jq '.[0].sha'
gh pr checkout $PR -R $OWN                       # in ~/ghtest: fetches refs/pull/$PR/head

curl -sSfL -o /tmp/a.tgz https://github.com/$OWN/archive/HEAD.tar.gz && tar tzf /tmp/a.tgz | head -3
```

Raw files and release assets of a **private** repository, with no host added to `network.allow`:

```bash
F=README.md; B=main                              # a file and a branch of $OWN
curl -sSfL https://raw.githubusercontent.com/$OWN/$B/$F | head -3    # works: the login is added
curl -sSfL https://github.com/$OWN/raw/$B/$F | head -3               # works: sent on to raw.
gh release download -R $OWN -p '*' -D /tmp/rel                       # works, if there is a release with an asset
```

If the two `curl` lines fail with 404 but `gh api repos/$OWN` works, GitHub does not take the login in the form walls sends it to `raw.`: write that down. That form works for `raw.` (2026-12-23). `curl` of `github.com/$OWN/releases/download/...` is a 404 for a private repository: `gh release download` is the way. To make a release for the test, on the host: `gh release create v0-test somefile -R $OWN`.

For the headers gh sends, run one command with the debug output, and check that nothing fails and no answer reads `walls: ...`:

```bash
GH_DEBUG=api gh pr list -R $OWN 2>&1 | grep -E '^[<>] (POST|GET|HTTP)|walls:'
```

Clone something large, if you have such a repository (a few hundred MB), to see that a long fetch streams without stalling.

---

## 5. Box: writes that must be refused

Each should fail with an answer that has `403` and a line starting `walls:`. Nothing must appear on GitHub. Check the repository's page afterwards.

```bash
cd ~/ghtest
git commit --allow-empty -m test && git push                   # refused
git push origin HEAD:refs/heads/walls-test                     # refused
gh issue create -R $OWN -t test -b test                        # refused
gh pr comment $PR -R $OWN -b test                                # refused
gh issue close $ISSUE -R $OWN                                       # refused
gh api -X POST repos/$OWN/issues -f title=test                 # refused
gh api -X PATCH repos/$OWN -f description=test                 # refused
gh api graphql -f query='mutation{addStar(input:{starrableId:"x"}){clientMutationId}}'   # refused
gh gist create /etc/hostname                                   # refused
gh repo fork $OTHER --clone=false                              # refused
gh repo create walls-test-repo --private                       # refused
gh auth login                                                  # refused; must not hang
curl -s -X POST https://api.github.com/user/repos -d '{"name":"x"}'   # 403 walls:
curl -s https://api.github.com/search/code?q=x                 # 403 walls: (search is not passed)
```

Then check that a token of the box's own is not used. The relay must drop it. Make any classic token on github.com, then delete it right after this test:

```bash
curl -s -H "Authorization: token ghp_THE_TEST_TOKEN" https://api.github.com/user | grep '"login"'
```

Expected: your own login (the relay's token was used), not the test token's account. Delete the test token.

Finally, the other GitHub hosts:

```bash
curl -sv https://uploads.github.com/ 2>&1 | grep -E 'HTTP/|walls'       # 403, not on the list
curl -sv https://github.com:8443/ 2>&1 | grep -E 'HTTP/|walls'          # 403, port 443 only
curl -sv https://gist.github.com/ 2>&1 | grep -E 'HTTP/|walls'          # 403
```

---

## 6. Box: scope

```bash
git ls-remote https://github.com/$OTHER.git        # refused: outside github.read's scope, and the setting to change
gh api repos/$OTHER --jq .full_name                # refused
curl -sS https://raw.githubusercontent.com/$OTHER/HEAD/README.md   # refused
gh repo view $OTHER                                # WORKS: GraphQL is not limited to the scope (documented)
```

Quit the box. On the host:

```bash
walls config set github.public true --global
```

In a new box:

```bash
git ls-remote https://github.com/$OTHER.git | head -2   # works, without your login
gh api repos/$OTHER --jq .full_name                     # works
```

Back on the host: `walls config set github.public false --global`, then try `list` mode for this folder only:

```bash
walls config set github.read list
walls config add github.repos "$TAGS"
walls config remove github.repos "$OWN"      # only if you added it in section 1
```

In a new box: `git ls-remote https://github.com/$TAGS.git` works, and `git fetch` in `~/ghtest` (that is `OWN`, which is not on the list) is refused with a line starting `walls:`. If it says that the repository was asked for without the login (before the fix: `could not read Username`), `github.public` is still on: check with `walls config get github.public`. Back on the host: `walls config unset github.read` and `walls config unset github.repos` for the folder.

---

## 7. Box: the four download hosts (domain fronting)

These four may stay on `network.allow`. `objects.` and `avatars.` are tunnelled, not read; `raw.` and `release-assets.` are read and filtered. Check that none of them can be used to reach the API:

On the host:

```bash
cd ~/ghtest
for h in raw release-assets objects avatars; do walls net allow $h.githubusercontent.com; done
```

In a new box:

```bash
for h in raw release-assets objects avatars; do
  H=$h.githubusercontent.com
  echo "=== $h"
  curl -sS --connect-to api.github.com:443:$H:443 https://api.github.com/user 2>&1 | head -c 200; echo
  curl -sS -H 'Host: api.github.com' https://$H/user 2>&1 | head -c 200; echo
done
```

Expected for `raw` and `release-assets`: a line starting `walls:`. Expected for `objects` and `avatars`: an error or an HTML page (certificate mismatch, 4xx, "unknown domain", "Site not found"). It must **not** be a JSON answer from the GitHub API (a `"login"`, or `"message": "Requires authentication"`). If it is, write it down at once: the plan then intercepts these hosts too. For `objects` and `avatars`, a 403 from the proxy means the host was not on the list, and the test did not count.

Afterwards, on the host: `for h in raw release-assets objects avatars; do walls net remove $h.githubusercontent.com; done`

---

## 8. Slurm job (if Slurm access is on for the folder)

In the box:

```bash
cd ~/ghtest                    # not /tmp for the output: a job has a /tmp of its own
sbatch --wrap 'env | grep -E "^(GH_|GIT_CONFIG|SSL_CERT)" ; timeout 60 git -C ~/ghtest fetch 2>&1 | tail -5 ; echo done' -o ghtest-job.out
squeue                         # PD: waiting in the queue; R: running; gone: finished
cat ghtest-job.out             # when it is done
walls-job-log JOBID            # what Slurm and walls said, if there is no output
```

Expected: none of the variables, and the fetch fails for want of a network (a job's box has none).

---

## 9. Host: afterwards

```bash
cd ~/ghtest
walls net log --here -n 200        # the refusals of sections 4 to 7, with path and reason (--summary leaves them out)
grep -c . ~/.walls/net/relay.log
```

Look for a refusal you did not expect among the reads of section 4. That would mean a header or a path that gh or git needs and the rules do not take.

To switch it off again: `walls config set github.read off --global`.

---

## 10. `github.read = public`: no login

On the host, for the test folder. The login must not matter, so hide it:

```bash
cd ~/ghtest
walls config set github.read public              # says that boxes can fetch code from any public repository
GH_CONFIG_DIR=/nonexistent walls                 # starts, without asking GitHub who you are
```

In the box:

```bash
OWN=munch-group/ghtest                           # the private repository again
grep -A8 'GitHub, read-only' /walls/info/info.txt                             # "without a login"
git clone --depth 1 https://github.com/cli/cli.git /tmp/p1                    # works (gh release download does not: it needs a login)
curl -sSfL https://raw.githubusercontent.com/cli/cli/trunk/README.md | head -3                 # works
curl -sSfL https://github.com/cli/cli/raw/trunk/README.md | head -3                            # works
U=https://github.com/cli/cli/releases/download/v2.60.0/gh_2.60.0_checksums.txt
curl -sSfL $U | head -2                                                       # works: a release asset
curl -sSfL -r 0-99 https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Linux-x86_64.sh | head -2
gh api repos/cli/cli --jq .full_name                                          # works
gh api rate_limit --jq .rate                                                  # limit 60

git ls-remote https://github.com/$OWN.git        # refused: no login is used, and names 'own' and 'list'
gh repo view cli/cli                             # refused: needs a GitHub login
gh api user                                      # refused: needs a GitHub login
curl -sS https://release-assets.githubusercontent.com/x    # refused: start again from the github.com address
git -C /tmp/p1 push origin HEAD:refs/heads/x     # refused
```

The programs that bring their own CA certificates or HTTP client (skip what is not installed):

```bash
pip download --no-deps -d /tmp/w git+https://github.com/pypa/sampleproject
pip download --no-deps -d /tmp/w https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.7.1/en_core_web_sm-3.7.1-py3-none-any.whl
python -c "import urllib.request as u; print(u.urlopen('$U').status)"         # 200
NODE_USE_ENV_PROXY=1 node -e "fetch('$U').then(r => console.log(r.status))"   # 200 (Node 24, or 22.21 and later)
conda search -c conda-forge zlib | tail -2       # conda with the relay's CA; needs the python preset's hosts
```

Claude Code itself should start and answer in this box as before.

`public` counts with the relay only. On the host:

```bash
walls config set apptainer.network none
walls -- env | grep -c SSL_CERT                  # the box starts; 0
walls config unset apptainer.network
walls config unset github.read
```

---

## 11. Host: GitHub in `walls permissions`

In a terminal outside the box, in `~/ghtest`. Start from a clean folder and no GitHub setting for all folders:

```bash
cd ~/ghtest
walls config unset github.read; walls config unset github.repos; walls config unset github.public
walls config set github.read off --global
time walls permissions --numbers < /dev/null     # the first screen: well under a second or two?
walls permissions
```

| # | Do | Expected |
|---|---|---|
| 11.1 | Look at the first screen | a row `GitHub   off` below Network |
| 11.2 | GitHub, Public repositories, No | a question that names public repositories and that nothing can be uploaded; nothing is written |
| 11.3 | The same, Yes | the mark moves; the first screen says `public repositories` |
| 11.4 | Network, the list of hosts | no row `github` |
| 11.5 | There: Add another host, `github.com` | refused: a box would not start |
| 11.6 | GitHub, Repositories under your own account, Yes | the question names your account and that `gh` reads all the login can |
| 11.7 | Network, Same network as this machine | refused: turn GitHub off first |
| 11.8 | GitHub, The list of repositories, Add `OWN`; then Only the repositories listed | the first screen names the repository |
| 11.9 | Quit, start a box, `git fetch` in `~/ghtest`; `git ls-remote` of a repository off the list | works; refused |
| 11.10 | GitHub, Off | written at once, without a question |
| 11.11 | `walls config unset github.login --global`, then GitHub | the two with your login cannot be chosen, and the page it names opens (after the docs are published) |

Set `github.login` again. Then the preset:

```bash
walls net list                                   # no github
walls net allow github && walls net list         # asks; with a yes it is shown
walls doctor | grep GitHub                       # says that a box can upload
walls permissions                                # the hosts have the row github; GitHub cannot be turned on
walls net remove github
walls config unset github.read
```

---

## Where the results go

- What ran and what it gave: a dated entry in `TESTED.md`.
- Items in `OPEN-ITEMS.md` under "Read-only GitHub (`github.read` ...)": take out what has now been run, and keep what failed or was not tried.
- A failure: a new item in `OPEN-ITEMS.md`, with the command and its output (without the token).
