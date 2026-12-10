# Contributing

This document captures repository-specific contribution guidance.

Shared engineering rules live in `mpt-extension-skills` and should not be duplicated here:

- documentation standard: [documentation.md](https://github.com/softwareone-platform/mpt-extension-skills/blob/main/standards/documentation.md)
- makefile structure: [makefiles.md](https://github.com/softwareone-platform/mpt-extension-skills/blob/main/standards/makefiles.md)
- commit message rules: [commit-messages.md](https://github.com/softwareone-platform/mpt-extension-skills/blob/main/standards/commit-messages.md)
- dependency management: [packages-and-dependencies.md](https://github.com/softwareone-platform/mpt-extension-skills/blob/main/standards/packages-and-dependencies.md)
- extension design guidance: [extensions-best-practices.md](https://github.com/softwareone-platform/mpt-extension-skills/blob/main/standards/extensions-best-practices.md)
- pull request rules: [pull-requests.md](https://github.com/softwareone-platform/mpt-extension-skills/blob/main/standards/pull-requests.md)
- Python coding conventions: [python-coding.md](https://github.com/softwareone-platform/mpt-extension-skills/blob/main/standards/python-coding.md)

Shared operational knowledge also applies:

- build and validation flow: [knowledge/build-and-checks.md](https://github.com/softwareone-platform/mpt-extension-skills/blob/main/knowledge/build-and-checks.md)
- common make target meanings: [knowledge/make-targets.md](https://github.com/softwareone-platform/mpt-extension-skills/blob/main/knowledge/make-targets.md)

## Development Model

The default development model for this repository is Docker-based.

- Use `make build` to build the local image and install dependencies.
- Use `make run` to start the service through Docker Compose.
- Use `make bash` or `make shell` when you need an interactive container session.

## Claude Code Settings

The repository commits a shared project settings file,
[`.claude/settings.json`](../.claude/settings.json).

Only `.claude/settings.json` is tracked. Keep personal settings in
`.claude/settings.local.json` or other files under `.claude/`, which
[`.gitignore`](../.gitignore) keeps out of version control. See the Claude Code
[settings](https://code.claude.com/docs/en/settings#settings-files-and-who-they-affect)
and [attribution](https://code.claude.com/docs/en/settings-reference#attribution)
references for details.

## Code Organization Expectations

Repository-specific expectations:

- keep extension entry-point changes close to [`adobe_vipm/extension.py`](../adobe_vipm/extension.py) and [`adobe_vipm/apps.py`](../adobe_vipm/apps.py)
- keep business behavior under the relevant domain directory in [`adobe_vipm/flows/`](../adobe_vipm/flows)
- keep operational command logic in [`adobe_vipm/management/commands/`](../adobe_vipm/management/commands)
- keep tests under [`tests/`](../tests), mirroring production structure where practical
- update documentation in the matching file under [`docs/`](.) when runtime, testing, or setup behavior changes

## Type Annotations

Production code under [`adobe_vipm/`](../adobe_vipm) and [`migrations/`](../migrations) must have type annotations ([python-coding.md](https://github.com/softwareone-platform/mpt-extension-skills/blob/main/standards/python-coding.md) rule 1). Tests must not have them ([unittests.md](https://github.com/softwareone-platform/mpt-extension-skills/blob/main/standards/unittests.md) rule 3); mypy excludes `tests/`.

How it is enforced:

- `make check` runs `mypy .` with the strict `[tool.mypy]` settings in [`pyproject.toml`](../pyproject.toml), as in the extension template. Strict mode rejects missing or partial annotations and also reports type errors.
- Modules that had mypy errors when mypy was added are in the legacy `ignore_errors = true` override at the end of `pyproject.toml` ("Legacy mypy backlog"). mypy does not report errors in those modules. The list only shrinks; never add a module to it. New modules and modules not on the list are checked in full.

Rules for contributors:

- Annotate any function you add or touch, including in legacy modules. mypy does not check legacy modules, so reviewers enforce this there.
- To clean a legacy module, fix all its mypy errors, remove it from the legacy list, and run `make check`. Keep a cleanup in its own pull request, one package or module at a time. A module that calls untyped functions of another legacy module gets `no-untyped-call` errors, so clean modules bottom-up.

## Validation Before Review

Use the repository command entry points before review:

```bash
make check
make test
```

Use `make check-all` when you want the combined workflow.

See [testing.md](testing.md) for repository-specific testing expectations.

## Documentation Changes

Documentation rules live in [documentation.md](documentation.md).

When changing docs, update the smallest relevant file instead of duplicating policy across multiple documents.
