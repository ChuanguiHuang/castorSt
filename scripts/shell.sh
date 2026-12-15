# Source this file from Bash or zsh. Keep PATH and the active Python environment intact.
if [[ -n ${ZSH_VERSION:-} ]]; then
    _castor_st_source=${(%):-%x}
elif [[ -n ${BASH_VERSION:-} ]]; then
    _castor_st_source=${BASH_SOURCE[0]}
else
    return 1
fi
_castor_st_project=$(cd -P -- "$(dirname -- "$_castor_st_source")/.." && pwd -P) || return 1
unset _castor_st_source

_castor_st_update_command() {
    if [[ "$PWD/" == "$_castor_st_project/"* ]]; then
        if ! command -v castor_st >/dev/null 2>&1; then
            function castor_st {
                "$_castor_st_project/bin/castor_st" "$@"
            }
            _castor_st_registered=1
        fi
    elif [[ ${_castor_st_registered:-} == 1 ]]; then
        unset -f castor_st
        unset _castor_st_registered
    fi
}

if [[ -n ${ZSH_VERSION:-} ]]; then
    autoload -Uz add-zsh-hook
    add-zsh-hook chpwd _castor_st_update_command
elif [[ "${PROMPT_COMMAND[*]-}" != *"_castor_st_update_command"* ]]; then
    if (( BASH_VERSINFO[0] > 5 || (BASH_VERSINFO[0] == 5 && BASH_VERSINFO[1] >= 1) )); then
        PROMPT_COMMAND+=(_castor_st_update_command)
    else
        PROMPT_COMMAND="${PROMPT_COMMAND:+$PROMPT_COMMAND;}_castor_st_update_command"
    fi
fi
_castor_st_update_command
