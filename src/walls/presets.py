"""Named lists of hosts for ``network.allow`` (``walls net allow NAME``).

A preset is a constant of the walls version: a few ``host:port`` entries
that one kind of work needs, with a sentence that says what they open.
Applying one writes its entries into ``network.allow``, so the list shows
every host a box reaches and nothing is allowed that the list does not
show.

What a preset can and cannot promise: the relay passes a connection to a
host or refuses it.  It cannot tell reading from writing.  A preset holds
the hosts a tool downloads from, and never a host whose purpose is to take
uploads, but a box can still send data to a listed host in the requests it
makes.  The text of each preset says so where it matters (GitHub).

Every entry of the tool presets was asked for by the tool it is for in a
real run under the relay (``test/cluster/presets.py``, recorded in
``TESTED.md``), or is listed as required by the tool's own documentation;
none is a guess.  ``connectors`` is the
host Claude Code was refused when it looked for the owner's connectors; no
connector has been used through the relay yet.  The entries of ``literature``, ``sequences`` and ``pathways`` are the
hosts the services name for their search interfaces and downloads; each
was fetched from a box under the relay (``test/cluster/sciencehosts.py``,
``TESTED.md``).

What these three leave out on purpose: storage that anyone can rent a
part of, and services made to take what is sent to them (``api.indra.bio``
reads text handed to it).  STRING's hosts for one release
(``version-12-0.string-db.org``) change with every release and are left
to the list of whoever needs one.  Some of these data sets are also served from
``*.s3.amazonaws.com`` or ``storage.googleapis.com``; the relay goes by the
host name of the connection, and such a name reaches every bucket of that
store, a stranger's included.
"""
from __future__ import annotations

import difflib
import ipaddress
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from . import relay


@dataclass(frozen=True)
class Preset:
    """One named list.

    Attributes
    ----------
    label
        A few words for a list of presets.
    opens
        One or two sentences: what a box can do once it is applied.
    entries
        ``host:port``, as `walls.relay.check_entry` returns them.
    sends
        Anyone can receive data on these hosts (an account of the sender's
        choice): applying the preset is asked for, default no.
    danger
        What allowing it risks, in a few sentences for someone who does not
        know the hosts: shown before `walls permissions` allows any of it.
    """

    label: str
    opens: str
    entries: Tuple[str, ...]
    sends: bool = False
    danger: str = ""


PRESETS: Dict[str, Preset] = {
    "claude": Preset(
        "Claude Code itself",
        "Claude Code can talk to Anthropic's service, log in, download its own updates and read its manual. "
        "What Claude reads in a box is sent to that service as part of its work.",
        ("api.anthropic.com:443", "claude.ai:443", "code.claude.com:443", "downloads.claude.ai:443",
         "platform.claude.com:443"),
        danger="These hosts belong to Anthropic, and Claude Code does not work without most of them. Everything Claude "
               "reads in a box is sent to Anthropic's service as part of its work: your files in the folder and "
               "what commands print. Keep what must not leave this machine out of the folders a box can read.",
    ),
    "python": Preset(
        "Python packages (PyPI)",
        "pip, uv and pixi can download Python packages from PyPI. Packages are code from strangers; "
        "in a box they can do what the box can do.",
        ("files.pythonhosted.org:443", "pypi.org:443"),
        danger="Anyone can publish a package on PyPI. Installing a package runs its code in the box, where it can "
               "read and change everything the box can, and use every host on this list. Some packages are traps "
               "with a name close to a well-known one: look at the names Claude installs.",
    ),
    "conda": Preset(
        "conda packages (conda-forge, bioconda, Anaconda's own)",
        "conda, mamba and pixi can download packages from anaconda.org channels such as conda-forge "
        "and bioconda, and from Anaconda's own repository.",
        ("conda-mapping.prefix.dev:443", "conda.anaconda.org:443", "repo.anaconda.cloud:443",
         "repo.anaconda.com:443"),
        danger="Installing a package runs its code in the box, where it can read and change everything the box "
               "can, and use every host on this list. conda-forge and bioconda review what they take, but "
               "anyone can open a channel of their own on anaconda.org, and these hosts serve those too: look at "
               "the channels and names Claude installs from.",
    ),
    "github": Preset(
        "GitHub: download, and upload",
        "git, curl and other programs can fetch repositories, files and releases from GitHub. They can also "
        "send to it: anything Claude can read in a box could be uploaded to any GitHub account, with a "
        "login that the box holds or was given. To publish your own work, 'walls push' needs none of this.",
        ("api.github.com:443", "codeload.github.com:443", "github.com:443", "raw.githubusercontent.com:443",
         "release-assets.githubusercontent.com:443"),
        sends=True,
        danger="GitHub takes uploads from anyone with an account. Once it is allowed, anything Claude can read "
               "in a box could be sent to any GitHub account, not only yours, and what is fetched from GitHub "
               "is code from strangers. Claude can be talked into either by text it reads. To publish your own "
               "work you do not need this: 'walls push' does it from outside the box.",
    ),
    "literature": Preset(
        "Papers: PubMed, Europe PMC, preprints, citations",
        "Claude can search and read papers: PubMed and PubMed Central, Europe PMC, bioRxiv, medRxiv and arXiv, "
        "and the citation services Crossref, DOI, OpenAlex, Semantic Scholar and Unpaywall. Publishers' own "
        "sites are not included.",
        ("api.biorxiv.org:443", "api.crossref.org:443", "api.openalex.org:443", "api.semanticscholar.org:443",
         "api.unpaywall.org:443", "arxiv.org:443", "doi.org:443", "europepmc.org:443", "eutils.ncbi.nlm.nih.gov:443",
         "export.arxiv.org:443", "pmc.ncbi.nlm.nih.gov:443", "pubmed.ncbi.nlm.nih.gov:443", "www.biorxiv.org:443",
         "www.ebi.ac.uk:443", "www.medrxiv.org:443"),
        danger="These hosts belong to public literature services (the US National Library of Medicine, EMBL-EBI, "
               "Crossref, arXiv and the like). None of them hands out what a stranger sent it, but what Claude "
               "searches for is sent to them, and a search can carry anything Claude has read in a box. Papers "
               "and preprints are text from strangers: Claude can be misled by what it reads there. "
               "www.ebi.ac.uk also serves EMBL-EBI's databases, so allowing this opens those as well.",
    ),
    "sequences": Preset(
        "Sequence, structure and variant databases",
        "Claude can query and download from NCBI, Ensembl, UCSC, EMBL-EBI (ENA, InterPro), UniProt, the "
        "Protein Data Bank, AlphaFold, gnomAD and HGNC, and fetch the data of the 1000 Genomes Project and "
        "the Simons Genome Diversity Project. Downloads can be very large.",
        ("alphafold.ebi.ac.uk:443", "api.genome.ucsc.edu:443", "api.ncbi.nlm.nih.gov:443",
         "blast.ncbi.nlm.nih.gov:443", "data.rcsb.org:443", "eutils.ncbi.nlm.nih.gov:443", "files.rcsb.org:443",
         "ftp-trace.ncbi.nlm.nih.gov:443", "ftp.1000genomes.ebi.ac.uk:443", "ftp.ebi.ac.uk:443",
         "ftp.ensembl.org:443", "ftp.ncbi.nlm.nih.gov:443", "ftp.sra.ebi.ac.uk:443", "genome.ucsc.edu:443",
         "gnomad.broadinstitute.org:443", "grch37.rest.ensembl.org:443", "hgdownload.soe.ucsc.edu:443",
         "reichdata.hms.harvard.edu:443", "rest.ensembl.org:443", "rest.genenames.org:443", "rest.uniprot.org:443",
         "search.rcsb.org:443", "sharehost.hms.harvard.edu:443", "www.ebi.ac.uk:443", "www.ensembl.org:443",
         "www.genenames.org:443", "www.internationalgenome.org:443", "www.ncbi.nlm.nih.gov:443", "www.rcsb.org:443",
         "www.uniprot.org:443"),
        danger="These hosts belong to public research databases (NCBI, EMBL-EBI, Ensembl, UCSC, UniProt, the "
               "Protein Data Bank, the Broad Institute, Harvard Medical School). None of them hands out what a "
               "stranger sent it, but every query is sent to them, and a query can carry anything Claude has "
               "read in a box: do not allow this where the sequences or variants in the folder are confidential. "
               "NCBI and EMBL-EBI also take data submissions on these hosts, from an account; a box has no "
               "login unless you give it one. Downloads count against your disk quota.",
    ),
    "pathways": Preset(
        "Pathways, interactions, expression and chemistry",
        "Claude can query STRING and INDRA for interactions and mechanisms, Reactome for pathways, GTEx, ENCODE, "
        "the Human Protein Atlas and Expression Atlas for expression and regulation, and ChEMBL, PubChem and "
        "Open Targets for compounds and drug targets. Some of their large files are on cloud storage and are "
        "not reached.",
        ("api.platform.opentargets.org:443", "db.indra.bio:443", "discovery.indra.bio:443", "ftp.ebi.ac.uk:443",
         "gtexportal.org:443", "network.indra.bio:443", "platform.opentargets.org:443",
         "pubchem.ncbi.nlm.nih.gov:443", "reactome.org:443", "string-db.org:443", "stringdb-downloads.org:443",
         "www.ebi.ac.uk:443", "www.encodeproject.org:443", "www.gtexportal.org:443", "www.proteinatlas.org:443"),
        danger="These hosts belong to public research databases: STRING, INDRA (an academic research group), "
               "Reactome, GTEx, ENCODE, the Human Protein Atlas, EMBL-EBI (ChEMBL, Expression Atlas), PubChem "
               "at NCBI and Open Targets. None of them hands out what a stranger sent it, but every query is "
               "sent to them: the genes, proteins and compounds Claude asks about, and a query can carry "
               "anything Claude has read in a box. Do not allow this where the gene list or the compounds of "
               "the work are themselves confidential. www.ebi.ac.uk also serves EMBL-EBI's other databases "
               "and its submission services, which need a login.",
    ),
    "connectors": Preset(
        "Your claude.ai connectors (Gmail, Drive, Slack, ...)",
        "Claude can use the connectors you have turned on at claude.ai, such as Gmail, Google Drive, Slack or "
        "PubMed, with the access you gave them there. Some can send messages and change files.",
        ("mcp-proxy.anthropic.com:443",),
        sends=True,
        danger="This host belongs to Anthropic and passes requests on to the services you connected at claude.ai, "
               "with your access to them. Through a connector Claude can read what you can read there, and with "
               "some it can send mail or messages and change or share files as you: anything Claude can read in "
               "a box could leave that way. Claude can be talked into it by text it reads, also in a mail or a "
               "document. Turn off at claude.ai the connectors you do not need.",
    ),
}

#: Entries of a preset that its tool works without: the list of a setup made
#: before they were added is not reported as lacking something.
OPTIONAL = frozenset({"code.claude.com:443"})

#: What allowing a host that walls does not know risks; ``{host}`` is its name.
UNKNOWN_DANGER = ("walls does not know {host}. A box can send data to every host it reaches: once this one is "
                  "allowed, anything Claude can read in a box could be sent there. If Claude asked for it, text "
                  "it read (a web page, a README, a package) may have told it to. Allow it only if you know the "
                  "site, its name is spelled right, and the work needs it.")

#: Hosts that a tool asks for by itself and does not need: ``target -> what it is``.
#: `describe` says so, so that nobody allows them to make a line in the log go away.
NOT_NEEDED: Dict[str, str] = {
    "public.telemetry.anaconda.com:443": "conda's usage reports",
    "registry.npmjs.org:443": "asked for by the Claude Code installer, which works without it",
    "http-intake.logs.us5.datadoghq.com:443": "Claude Code's usage reports, sent to Datadog",
    "cafe.github.com:443": "gh's usage reports",
}

#: Entries that a preset held in an earlier version and no longer holds:
#: ``entry -> (preset, version it was dropped in, why)``.  Lists already
#: written keep them until the owner removes them; `retired` names them.
RETIRED: Dict[str, Tuple[str, str, str]] = {}


class PresetError(ValueError):
    """What was asked for is not a preset and not a host these commands take."""


def entry_for(text: str) -> str:
    """A host as typed for ``walls net allow``, as an entry of the list.

    A bare host means port 443.  Not taken here: an IP address, and a port
    other than 443 (``walls config add network.allow`` takes those).  An
    address on the list is connected to as it stands, also the machine's
    own, which is what the relay exists to keep a box away from.

    Raises
    ------
    PresetError
    """
    given = text.strip()
    near = difflib.get_close_matches(given.lower(), list(PRESETS), n=1, cutoff=0.7)
    no_name = (f"'{given}' is neither a preset nor a host name. Presets: {', '.join(PRESETS)}"
               + (f" (did you mean {near[0]}?)" if near else "") + ". A host name looks like example.org.")
    try:
        entry = relay.check_entry(given if given.startswith("[") or ":" in given else given + ":443")
    except ValueError:
        raise PresetError(no_name) from None
    host, _, port = entry.rpartition(":")
    literal = host.strip("[]")
    try:
        ipaddress.ip_address(literal)
    except ValueError:
        pass
    else:
        raise PresetError(
            f"{entry} is an address, not a name. 'walls net allow' takes names only, because an address can "
            "also be this machine or the cluster itself (your Jupyter server, for example). An address goes "
            "on the list with 'walls config add network.allow', when you know what answers there.")
    if port != "443":
        raise PresetError(
            f"{entry} is not port 443 (https). 'walls net allow' takes https hosts only. If you mean it: "
            f"walls config add network.allow {entry} --global")
    labels = host.rstrip(".").split(".")
    if len(labels) < 2 or host == "localhost" or any(
            label.isdigit() or label.lower().startswith("0x") for label in labels):
        # names a resolver may read as an address, or that mean a machine of this site
        # no command to copy here: most often this is a misspelled preset
        raise PresetError(no_name + ("" if near else " A machine of your own site goes on the list with "
                                     "'walls config add network.allow', when you know what answers there."))
    return entry


def normal(allow: Iterable[object]) -> List[str]:
    """The list as the relay reads it: every entry in its one written form.

    The configuration keeps an entry as it was typed (``GitHub.com:443``).
    An entry the relay would not take stays as it is.
    """
    out: List[str] = []
    for item in allow:
        try:
            entry = relay.check_entry(str(item))
        except ValueError:
            entry = str(item)
        if entry not in out:
            out.append(entry)
    return out


def resolve(names: Sequence[str]) -> Tuple[List[str], List[str]]:
    """Split what was typed into preset names and entries of single hosts.

    Raises
    ------
    PresetError
        For a word that is neither.
    """
    presets: List[str] = []
    hosts: List[str] = []
    for name in names:
        name = name.strip()
        if name in PRESETS:
            if name not in presets:
                presets.append(name)
        else:
            entry = entry_for(name)
            if entry not in hosts:
                hosts.append(entry)
    return presets, hosts


def state(name: str, allow: Iterable[str]) -> str:
    """``all``, ``some`` or ``none`` of preset *name* is on the list *allow*."""
    have = set(allow)
    held = [e for e in PRESETS[name].entries if e in have]
    return "all" if len(held) == len(PRESETS[name].entries) else "some" if held else "none"


def presets_of(entry: str) -> List[str]:
    """The presets that hold *entry*."""
    return [name for name, preset in PRESETS.items() if entry in preset.entries]


#: The hosts of the preset ``github`` by which a box can upload: with one of them on the list the preset is shown.
GITHUB_CORE = ("api.github.com:443", "codeload.github.com:443", "github.com:443")


def offered(allow: Iterable[str]) -> List[str]:
    """The presets to show for the list *allow*: ``github`` only when it is in use.

    To fetch from GitHub a box needs ``github.read`` and no host on the
    list.  ``walls net allow github`` still works, for who needs more.
    """
    have = set(allow)
    return [name for name in PRESETS if name != "github" or any(e in have for e in GITHUB_CORE)]


def holders(entry: str, allow: Iterable[str]) -> List[str]:
    """The presets shown for the list *allow* that hold *entry* (see `offered`)."""
    names = offered(allow)
    return [name for name in presets_of(entry) if name in names]


def removable(name: str, allow: Iterable[str]) -> Tuple[List[str], List[str]]:
    """What removing preset *name* takes off the list, and what it leaves.

    An entry that another preset holds, of which the whole is on the list,
    stays: removing ``github`` must not break another preset.

    Returns
    -------
    :
        ``(to remove, kept because another applied preset holds them)``.
    """
    have = list(allow)
    others = [n for n in PRESETS if n != name and state(n, have) == "all"]
    remove, kept = [], []
    for entry in PRESETS[name].entries:
        if entry not in have:
            continue
        (kept if any(entry in PRESETS[n].entries for n in others) else remove).append(entry)
    return remove, kept


def retired(allow: Iterable[str]) -> List[Tuple[str, str, str, str]]:
    """Entries of *allow* that a preset no longer holds: ``(entry, preset, version, why)``."""
    return [(e, *RETIRED[e]) for e in allow if e in RETIRED]


def describe(target: str, allow: Iterable[str] = ()) -> Tuple[str, Optional[str]]:
    """What walls knows about *target* (``host:port``), for a list of what was refused.

    Returns
    -------
    :
        ``(a sentence, the name of a preset to allow or None)``.  A command
        is named for a preset only: a host that walls does not know is
        never proposed, whatever asked for it.
    """
    have = set(allow)
    if target in have:
        return "on the list now", None
    if target in NOT_NEEDED:
        return f"{NOT_NEEDED[target]}: not needed, nothing to do", None
    holders = presets_of(target)
    if holders:
        name = holders[0]
        return f"in the preset '{name}' ({PRESETS[name].label})", name
    host, _, port = target.rpartition(":")
    try:
        ipaddress.ip_address(host.strip("[]"))
        return "an IP address, not a name: not something to allow", None
    except ValueError:
        pass
    if port != "443":
        return f"port {port}, not https: not something to allow from here", None
    return "not known to walls: anything Claude can read could be sent there", None
