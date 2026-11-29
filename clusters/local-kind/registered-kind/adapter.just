set positional-arguments

launcher := source_directory() / "run.sh"

[private]
_kind LAUNCHER OPERATION TARGET INPUT_PATH *ARGS:
    #!/usr/bin/env bash
    set -e
    # Resolve relative inputs from the root Just invocation's working directory.
    cd -- "${REGISTERED_KIND_WORKING_DIRECTORY:?}"
    launcher=$1
    shift
    exec bash "$launcher" "$@"
