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
# Say who asks, so that an answer that comes later can be sent there. nn-leader has no NN_AGENT_NAME, so take the name from the worktree's folder.
asker=${NN_AGENT_NAME:-}
case "$asker:$PWD/" in
    ":$HOME/NN-worktrees/"*)
        asker=${PWD#"$HOME/NN-worktrees/"} asker=${asker%%/*}
        case "$asker" in # a worktree for one task is named AGENT-TASK, and no agent but nn-leader has a hyphen in its name
            nn-leader | nn-leader-*) asker=nn-leader ;;
            *) asker=${asker%%-*} ;;
        esac
        ;;
esac
case "$asker" in
    *[!A-Za-z0-9_-]*) asker= ;; # the remote shell would run other characters
esac
ssh $stdin_option -o BatchMode=yes -o ConnectTimeout=10 ned-box "NN_AGENT_NAME=$asker ~/.local/bin/ask_docs$arguments"
exit_code=$?
[ $exit_code = 255 ] || exit $exit_code
reason="ssh to ned-box failed or lost the connection, so there is no answer, though the question may have reached documentation-expert. Search the docs yourself (grep -ril --include='*.md' -e WORD ~/NN/*.md ~/NN/src/nn ~/NN/.agents/skills/merge) and carry on."
echo "ask_docs: $reason" >&2
echo "{\"output_state\": \"error\", \"passed_on\": null, \"refresh_action\": null, \"reasons\": [\"$reason\"], \"warnings\": []}"
exit 2
