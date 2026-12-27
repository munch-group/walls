#!/usr/bin/env python3
"""The presets ``literature``, ``sequences`` and ``pathways`` from a box under the relay (walls.presets).

    srun -t 30 ... python test/cluster/sciencehosts.py DIR      # on a compute node

DIR is a fresh folder made by ``setup.sh``.  The script allows the three
presets with ``walls net allow``, then fetches one public address from
every host of them with ``curl`` in a box under the relay, and one from
hosts that are in no preset, which must be refused.  Each address is a
page or a query of public data that has nothing to do with this project,
fetched through the site's proxy as a shell would.  Nothing is sent but
the request for it.

A host "answers" when the relay passed the connection and the server
replied over https, whatever the reply: a service that asks for a slower
pace (429) or has no page at that address (404) was reached all the same.
"""

from __future__ import annotations

import os
import subprocess
import sys

directory = os.path.realpath(sys.argv[1])
home = os.path.join(directory, "wallshome")
proj = os.path.join(directory, "proj")
w = os.path.join(directory, "w")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
from walls import presets as PR  # noqa: E402

SCIENCE = ("literature", "sequences", "pathways")

#: host -> a public address on it (the front page where none is named)
PAGES = {
    "eutils.ncbi.nlm.nih.gov": "/entrez/eutils/einfo.fcgi",
    "www.ebi.ac.uk": "/europepmc/webservices/rest/search?query=genome&format=json&pageSize=1",
    "api.crossref.org": "/works?rows=1",
    "api.openalex.org": "/works?per-page=1",
    "api.semanticscholar.org": "/graph/v1/paper/search?query=genome&limit=1",
    "api.biorxiv.org": "/details/biorxiv/2024-01-01/2024-01-02/0",
    "export.arxiv.org": "/api/query?search_query=all:genome&max_results=1",
    "doi.org": "/api/handles/10.1038/nature15393",
    "api.unpaywall.org": "/v2/10.1038/nature15393?email=unpaywall_01@example.com",
    "rest.ensembl.org": "/info/ping?content-type=application/json",
    "grch37.rest.ensembl.org": "/info/ping?content-type=application/json",
    "ftp.ensembl.org": "/pub/current_fasta/",
    "api.genome.ucsc.edu": "/list/ucscGenomes",
    "hgdownload.soe.ucsc.edu": "/goldenPath/hg38/bigZips/",
    "api.ncbi.nlm.nih.gov": "/datasets/v2/version",
    "ftp.ncbi.nlm.nih.gov": "/genomes/",
    "ftp-trace.ncbi.nlm.nih.gov": "/1000genomes/ftp/",
    "ftp.1000genomes.ebi.ac.uk": "/vol1/ftp/data_collections/simons_diversity_data/",
    "ftp.sra.ebi.ac.uk": "/vol1/",
    "ftp.ebi.ac.uk": "/pub/databases/",
    "reichdata.hms.harvard.edu": "/pub/datasets/sgdp/",
    "sharehost.hms.harvard.edu": "/genetics/reich_lab/sgdp/",
    "rest.uniprot.org": "/uniprotkb/P69905.fasta",
    "data.rcsb.org": "/rest/v1/core/entry/4HHB",
    "files.rcsb.org": "/download/4HHB.cif",
    "alphafold.ebi.ac.uk": "/api/prediction/P69905",
    "rest.genenames.org": "/info",
    "string-db.org": "/api/json/version",
    "reactome.org": "/ContentService/data/database/version",
    "gtexportal.org": "/api/v2/dataset/tissueSiteDetail?page=0&itemsPerPage=1",
    "www.gtexportal.org": "/home/",
    "www.encodeproject.org": "/search/?type=Experiment&limit=1&format=json",
    "www.proteinatlas.org": "/ENSG00000141510.json",
    "pubchem.ncbi.nlm.nih.gov": "/rest/pug/compound/cid/2244/property/MolecularFormula/JSON",
    "api.platform.opentargets.org": "/api/v4/graphql/schema",
    "db.indra.bio": "/statements/from_agents?subject=MAP2K1&object=MAPK1&format=json&limit=1",
}
#: in no preset: storage anyone can rent a part of, and hosts that take uploads from anyone
REFUSED = ("1000genomes.s3.amazonaws.com", "storage.googleapis.com", "zenodo.org", "figshare.com", "api.indra.bio",
           "rest.kegg.jp")


def walls(*args, cwd=proj, timeout=1500):
    r = subprocess.run([w, *args], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       errors="replace", timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


with open(os.path.join(home, "config.toml"), "a") as fh:
    fh.write('\n[apptainer]\nnetwork = "relay"\n')
results = []
for name in SCIENCE:
    code, out = walls("net", "allow", name)
    print(f"{'ok  ' if code == 0 else 'FAIL'} walls net allow {name}", flush=True)
    results.append(code == 0)
hosts = sorted({e.rpartition(":")[0] for name in SCIENCE for e in PR.PRESETS[name].entries})
lines = [f"https://{h}{PAGES.get(h, '/')}" for h in hosts] + [f"https://{h}/" for h in REFUSED]
# http_connect: what the relay answered to the request for the connection (200: passed, 403: refused)
script = ("while read -r u; do c=$(curl -s -o /dev/null -m 60 -w '%{http_connect} %{http_code}' \"$u\"); "
          "echo \"$c $u\"; done <<'URLS'\n" + "\n".join(lines) + "\nURLS\n")
code, out = walls("run", "--", "bash", "-c", script)
seen = {}
for line in out.splitlines():
    fields = line.split(" ", 2)
    if len(fields) == 3 and fields[2].startswith("https://") and fields[0].isdigit() and fields[1].isdigit():
        seen[fields[2].split("/")[2]] = (int(fields[0]), int(fields[1]))
for host in hosts:
    passed, status = seen.get(host, (None, None))
    ok = passed == 200 and bool(status)
    presets = ", ".join(n for n in SCIENCE if f"{host}:443" in PR.PRESETS[n].entries)
    print(f"{'ok  ' if ok else 'FAIL'} {host:32} relay {passed}, server {status}   ({presets})", flush=True)
    results.append(bool(ok))
code2, log = walls("net", "log", "--summary")
for host in REFUSED:
    ok = seen.get(host, (None, None))[0] == 403 and host in log
    print(f"{'ok  ' if ok else 'FAIL'} {host:32} refused by the relay (relay, server: {seen.get(host)})", flush=True)
    results.append(ok)
unlisted = [h for h in hosts if h in log]
print(f"{'ok  ' if not unlisted else 'FAIL'} no host of the presets is in the log of refusals"
      + (f": {' '.join(unlisted)}" if unlisted else ""))
results.append(not unlisted)
print("RESULT:", "holds" if all(results) else "FAILS")
sys.exit(0 if all(results) else 1)
