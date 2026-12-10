#!/bin/bash
# Make a place for real runs: DIR/wallshome (a WALLS_HOME of its own, with its
# own images folder and a copy of one image) and DIR/proj (the folder to wall).
# Usage: setup.sh DIR [IMAGE.sif]     (default image: ~/.walls/images/linux-noble.sif, only read)
set -eu
dir=$(realpath -m "$1")
image=${2:-$HOME/.walls/images/linux-noble.sif}
case "$dir" in "$HOME"/.walls|"$HOME"/.walls/*) echo "not inside ~/.walls" >&2; exit 2 ;; esac
mkdir -p "$dir/wallshome/images" "$dir/proj"
[ -e "$dir/wallshome/images/test.sif" ] || cp --reflink=auto "$image" "$dir/wallshome/images/test.sif"
cat > "$dir/wallshome/config.toml" <<CFG
[image]
default = "test"

[paths]
images = "$dir/wallshome/images"

[shell]
import_color_aliases = false
prompt = "walls"
CFG
src=$(cd "$(dirname "$0")/../.." && pwd)/src
cat > "$dir/w" <<W
#!/bin/bash
# walls from the source tree, with the WALLS_HOME of this test folder.
# WALLS_SRC: another source tree to run (an earlier commit, to see a check fail).
export WALLS_HOME="$dir/wallshome" PYTHONPATH="\${WALLS_SRC:-$src}"
exec "\${PYTHON:-python3}" -P -m walls "\$@"
W
chmod +x "$dir/w"
echo "$dir"
