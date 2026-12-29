# named_agent_shell_environment_hook.py adds these lines to the file that Claude Code runs before each shell command of a session.
# In that shell, grep is a function that runs ugrep, which refuses some patterns with two bounded repeats, such as .{0,120}WORD.{0,120}.
# With -P it takes them. A basic pattern goes to the grep program instead, because -P would read its \{ as a plain brace.
if [[ $(type -t grep) == function && $(type -t claude_code_grep) != function ]]; then
  eval "claude_code_$(declare -f grep)"
  grep() {
    local argument extended='' recursive='' zero='' slow_extended='' slow_basic=''
    local two_repeats='\{[0-9]+,[0-9]{2,}\}.*\{[0-9]+,[0-9]{2,}\}'
    local two_basic_repeats='\\\{[0-9]*,[0-9]{2,}\\\}.*\\\{[0-9]*,[0-9]{2,}\\\}'
    for argument in "$@"; do
      [[ $argument =~ ^-[a-zA-Z]*E[a-zA-Z]*$ || $argument == --extended-regexp ]] && extended=y
      [[ $argument =~ ^-[a-zA-Z]*[rRd][a-zA-Z]*$ || $argument == --*recursive || $argument == --directories* ]] && recursive=y
      [[ $argument =~ ^-[a-zA-Z]*[zZ][a-zA-Z]*$ || $argument == --null || $argument == --null-data ]] && zero=y
      [[ $argument =~ $two_repeats ]] && slow_extended=y
      [[ $argument =~ $two_basic_repeats ]] && slow_basic=y
    done
    if [[ -n $extended && -z $zero && -n $slow_extended ]]; then
      claude_code_grep -P "$@"
    elif [[ -z $extended && -z $recursive && -n $slow_basic ]]; then
      command grep "$@"
    else
      claude_code_grep "$@"
    fi
  }
fi
