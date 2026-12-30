#!/bin/sh
# web_page_read ADDRESS: print the text of a web page or a PDF. The short form of python -m nn.tools.web_page_read, with the same
# arguments, output and exit codes. An agent that may run only this one command, such as Neon in agy, needs it as one word.
# Install it once on ned-box: ln -s ~/NN/src/nn/tools/web_page_read/web_page_read.sh ~/.local/bin/web_page_read
# Without this, python would load the nn package of the folder it is started in, if there is one.
export PYTHONSAFEPATH=1
exec ~/.local/bin/uv run --quiet --no-sync --project ~/NN python -m nn.tools.web_page_read "$@"
