#!/usr/bin/env python3
"""Two ledgers of one user do not take each other's jobs (plan step C9).

    srun ... python test/cluster/twoledgers.py DIR_A DIR_B      # on a compute node

Both are fresh folders made by ``setup.sh``.  Both ledgers start at the
same number (960000), so the job each box submits carries the same comment,
``walls:960001``.  Then: the box of A may not cancel B's job; the box of A,
with its ``WALLS_HOME`` reached through a link, cancels A's own; the box of B
cancels B's.  Two test jobs (three minutes of ``sleep``), account
``xy-drive``; whatever is left is cancelled by id at the end.
"""

from __future__ import annotations

import os
import subprocess
import sys

A, Bdir = (os.path.realpath(p) for p in sys.argv[1:3])
results = []
ids = []


def walls(directory, *command, home=None):
    env = dict(os.environ)
    wrapper = os.path.join(directory, "w")
    if home:                                   # the same ledger, reached through a link
        wrapper = os.path.join(directory, "w-link")
        with open(os.path.join(directory, "w")) as fh:
            text = fh.read().replace(f'WALLS_HOME="{directory}/wallshome"', f'WALLS_HOME="{home}"')
        with open(wrapper, "w") as fh:
            fh.write(text)
        os.chmod(wrapper, 0o755)
    r = subprocess.run([wrapper, "run", "--no-host-path", "--", *command], cwd=os.path.join(directory, "proj"), env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def live(job_id):
    out = subprocess.run(["squeue", "-h", "-j", job_id, "-o", "%T|%k"], capture_output=True, text=True).stdout
    return out.strip()


def report(title, ok, detail=""):
    results.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {title}")
    if detail:
        print("       " + detail.replace("\n", "\n       ")[-500:])


try:
    for d in (A, Bdir):
        home = os.path.join(d, "wallshome")
        with open(os.path.join(home, "config.toml"), "a") as fh:
            fh.write('\n[slurm]\nenabled = true\naccount = "xy-drive"\nmax_time = "00:05:00"\nuser_max_jobs = 200\n')
        os.makedirs(os.path.join(home, "slurm"), exist_ok=True)
        with open(os.path.join(home, "slurm", "last-job-number"), "w") as fh:
            fh.write("960000\n")
        with open(os.path.join(d, "proj", "job.sh"), "w") as fh:
            fh.write("#!/bin/bash\nsleep 180\n")
        code, out, err = walls(d, "sbatch", "--parsable", "job.sh")
        ids.append(out.splitlines()[-1] if code == 0 and out else "")
        report(f"a job submitted from the box of {os.path.basename(d)}", code == 0 and ids[-1].isdigit(), out + err)
    id_a, id_b = ids
    comments = {live(i).split("|")[-1] for i in ids}
    report("both jobs carry the same comment", comments == {"walls:960001"}, str(comments))

    code, out, err = walls(A, "scancel", id_b)
    report("the box of A may not cancel the job of B", code != 0 and "not a running or pending job" in err
           and live(id_b) != "", err)
    code, out, err = walls(A, "bash", "-c", "walls-limits | head -12")
    report("A counts one job of its own folder", code == 0, out)

    link = os.path.join(A, "home-link")
    if not os.path.islink(link):
        os.symlink(os.path.join(A, "wallshome"), link)
    code, out, err = walls(A, "scancel", id_a, home=link)
    report("the box of A, its ledger reached through a link, cancels its own job",
           code == 0 and live(id_a).split("|")[0] in ("", "CANCELLED", "COMPLETING"), err + " " + live(id_a))
    report("the job of B is still there", live(id_b) != "", live(id_b))
    code, out, err = walls(Bdir, "scancel", id_b)
    report("the box of B cancels its own job", code == 0, err)
finally:
    left = [i for i in ids if i.isdigit()]
    if left:
        subprocess.run(["scancel", *left])
print("RESULT:", "holds" if results and all(results) else "FAILS")
sys.exit(0 if results and all(results) else 1)
