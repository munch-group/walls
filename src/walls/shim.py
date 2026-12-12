"""The Slurm commands a box gets: small clients of the broker.

One perl script is installed under each command name.  It sends its name,
working directory and arguments (and for ``sbatch`` its environment) to the
broker and prints what comes back.  It knows nothing about the options of
the commands and checks nothing: all rules are enforced by the broker, since
a program in a box could talk to the socket without this script.

Perl, because the default image has perl (with ``IO::Socket::UNIX``) and no
Python.  Only modules of Debian's ``perl-base`` are used: base64 is done with
``pack("u")``, since ``MIME::Base64`` is not in ``perl-base`` of Ubuntu 27.04
and its perl refuses ``pack("m")``.
"""

from __future__ import annotations

import os
from pathlib import Path

#: Commands that are passed to the broker.
COMMANDS = ("sbatch", "squeue", "scancel", "sacct", "sinfo", "scontrol", "walls-job-log", "walls-limits")
#: Commands that only explain why they are not there.
UNAVAILABLE = {
    "srun": "srun is not available in a walls box. Submit with sbatch instead; to wait for the "
            "result: sbatch --wait --wrap 'command'",
    "salloc": "salloc is not available in a walls box. Submit with sbatch instead.",
}

#: What the image needs for the commands to work; run as ``perl <this> -e1``.
PERL_MODULES = ("-MIO::Socket::UNIX", "-MCwd", "-MFile::Basename")

SOCKET_IN_BOX = "/walls/slurm/run/sock"

CLIENT = r'''#!/usr/bin/perl
# Written by walls. Passes a Slurm command to the broker outside the box.
use strict;
use warnings;
use IO::Socket::UNIX;
use File::Basename;
use Cwd;

my $cmd = basename($0);
# A broker that is serving as many requests as it can answers and closes
# without reading: writing to it must not end this script before it has
# read that answer.
$SIG{PIPE} = "IGNORE";
my $sock = IO::Socket::UNIX->new(Peer => "@SOCKET@");
if (!$sock) {
    print STDERR "$cmd: walls: Slurm access is not available in this box (the broker is not running)\n";
    exit 1;
}
# Base64 by way of uuencode: MIME::Base64 is not in a perl-base only image
# (Ubuntu 27.04), and its perl refuses pack("m").
sub b64 {
    my $data = defined $_[0] ? $_[0] : "";
    my $res = "";
    while ($data =~ /(.{1,45})/gs) {
        $res .= substr(pack("u", $1), 1);
        chop($res);
    }
    $res =~ tr|` -_|AA-Za-z0-9+/|;
    my $pad = (3 - length($data) % 3) % 3;
    substr($res, -$pad) = "=" x $pad if $pad;
    return $res;
}
sub unb64 {
    my $str = $_[0];
    $str =~ tr|A-Za-z0-9+/||cd;
    return "" unless length $str;
    $str =~ tr|A-Za-z0-9+/| -_|;
    return unpack("u", join("", map { chr(32 + int(length($_) * 3 / 4)) . $_ . "\n" } $str =~ /(.{1,60})/gs));
}

my $req = "walls-slurm 1\ncmd " . b64($cmd) . "\ncwd " . b64(getcwd()) . "\n";
$req .= "arg " . b64($_) . "\n" for @ARGV;
if ($cmd eq "sbatch") {
    $req .= "env " . b64("$_=$ENV{$_}") . "\n" for sort keys %ENV;
}
print $sock $req, "end\n";
$sock->flush();

binmode(STDOUT);
binmode(STDERR);
$| = 1;
my $exit = 1;
my $done = 0;
while (my $line = <$sock>) {
    chomp $line;
    if ($line =~ /^want file (\d+)$/) {
        my $path = $ARGV[$1];
        if (defined $path && open(my $fh, "<", $path)) {
            binmode($fh);
            local $/;
            my $data = <$fh>;
            close($fh);
            print $sock "script ", b64($data), "\n";
        } else {
            my $shown = defined $path ? $path : "";
            print $sock "noscript ", b64("sbatch: error: Unable to open file $shown"), "\n";
        }
        $sock->flush();
    } elsif ($line =~ /^want path (.*)$/) {
        # a file named in the group file of 'sbatch --group', or that file itself
        my $path = unb64($1);
        if (open(my $fh, "<", $path)) {
            binmode($fh);
            local $/;
            my $data = <$fh>;
            close($fh);
            print $sock "script ", b64($data), "\n";
        } else {
            print $sock "noscript ", b64("sbatch: error: Unable to open file $path"), "\n";
        }
        $sock->flush();
    } elsif ($line eq "want stdin") {
        binmode(STDIN);
        local $/;
        my $data = <STDIN>;
        print $sock "script ", b64($data), "\n";
        $sock->flush();
    } elsif ($line =~ /^o (.*)$/) {
        print STDOUT unb64($1);
    } elsif ($line =~ /^e (.*)$/) {
        print STDERR unb64($1);
    } elsif ($line =~ /^x (\d+)$/) {
        $exit = $1;
        $done = 1;
        last;
    }
}
if (!$done) {
    if ($cmd eq "sbatch") {
        # The request was sent, so a job may exist: say so in the form a program can read.
        print STDERR "walls: unknown: sbatch: the Slurm broker closed the connection before it answered, ",
            "so it is not known whether a job was submitted. Look with squeue before submitting it again.\n";
        exit 74;
    }
    print STDERR "$cmd: walls: the Slurm broker closed the connection\n";
}
exit $exit;
'''

_UNAVAILABLE = """#!/bin/sh
echo "{message}" >&2
exit 1
"""


def client_text(socket_path: str = SOCKET_IN_BOX) -> str:
    """The perl client, with the socket path filled in."""
    return CLIENT.replace("@SOCKET@", socket_path)


def install(folder: Path, socket_path: str = SOCKET_IN_BOX) -> None:
    """Write the commands into *folder* (bound read-only into the box)."""
    text = client_text(socket_path)
    for name in COMMANDS:
        _write(folder / name, text)
    for name, message in UNAVAILABLE.items():
        _write(folder / name, _UNAVAILABLE.format(message=message))


def _write(path: Path, text: str) -> None:
    with open(path, "w") as fh:
        fh.write(text)
    os.chmod(path, 0o755)
