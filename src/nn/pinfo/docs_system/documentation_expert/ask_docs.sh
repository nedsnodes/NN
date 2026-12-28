#!/bin/sh
# ask_docs "QUESTION": ask documentation-expert one question about NN's docs. The short form of documentation_expert_ask,
# with the same arguments, output and exit codes. On any machine but ned-box, it runs there through ssh.
# Install it once on each machine: ln -s ~/NN/src/nn/pinfo/docs_system/documentation_expert/ask_docs.sh ~/.local/bin/ask_docs
if [ "$(hostname -s)" = ned-box ]; then
    export PATH="$HOME/.local/bin:$PATH" # the ask starts claude and uv by name
    # Without this, python would load the nn package of the folder it is started in, if there is one.
    export PYTHONSAFEPATH=1
    exec ~/.local/bin/uv run --project ~/NN python -m nn.pinfo.docs_system.documentation_expert.documentation_expert_ask "$@"
fi

# ssh hands the remote shell one string, so quote each argument, or that shell would run a question's $ and backticks.
arguments=
stdin_option=-n
for argument in "$@"; do
    [ "$argument" = - ] && stdin_option=
    quoted=$(printf '%s\n' "$argument" | sed "s/'/'\\\\''/g; 1s/^/'/; \$s/\$/'/")
    arguments="$arguments $quoted"
done
ssh $stdin_option -o BatchMode=yes -o ConnectTimeout=10 ned-box "~/.local/bin/ask_docs$arguments"
exit_code=$?
[ $exit_code = 255 ] || exit $exit_code
reason="ssh to ned-box failed or lost the connection, so there is no answer, though the question may have reached documentation-expert. Search the docs yourself (grep -ril --include='*.md' -e WORD ~/NN/*.md ~/NN/src/nn ~/NN/.agents/skills/merge) and carry on."
echo "ask_docs: $reason" >&2
echo "{\"output_state\": \"error\", \"passed_on\": null, \"refresh_started\": null, \"reasons\": [\"$reason\"], \"warnings\": []}"
exit 2
