@AGENTS.md

## Claude Code specifics

- Never inject real input into the developer's desktop from tests or experiments (it could type into
  the terminal). Use `--record-input`, the recording backend, or `make xtest` (nested Xephyr).
