#!/usr/bin/env bash

python scripts/docs-cli-reference.py || exit 1    # the CLI page, read out of click
cd docs
#rm -f api/_styles-quartodoc.css api/_sidebar.yml #*.qmd
quartodoc build && quartodoc interlinks && quarto render
cd ..
