# spanstack-cli

The `spanstack` command-line interface for the Spanstack framework:
project scaffolding (`spanstack new`, MVC by default, `--api` for the
API style, `--template` for optional ready-made apps), the development
server (`spanstack dev`), `routes`, `doctor`, generators and the
ecosystem command groups (database, language, frontend, AI, Studio,
queues, enterprise, production, ...).

```bash
spanstack --version
spanstack new my-app
cd my-app
spanstack dev --app app.main:app
```

## Install size and extras

The CLI core only depends on the small chain (`spanstack-core`,
`spanstack-http`, `spanstack-routing`, `spanstack-mvc`,
`spanstack-frontend`), which is enough for `--version`, `--help`, `new`,
`dev`, `routes` and `doctor`. Heavier command groups import their
packages lazily and are optional extras:

| Extra | Enables |
|---|---|
| `spanstack-cli[ai]` | AI commands (`spanstack-ai`) |
| `spanstack-cli[data]` | data commands (`spanstack-data`) |
| `spanstack-cli[enterprise]` | enterprise commands (`spanstack-enterprise`) |
| `spanstack-cli[language]` | `.spans` language commands (`spanstack-language`) |
| `spanstack-cli[production]` | release/registry commands (`spanstack-plugins`, `spanstack-registry`) |
| `spanstack-cli[queues]` | queue/worker commands (`spanstack-queues`, `spanstack-runtime`) |
| `spanstack-cli[studio]` | Studio/LSP commands (`spanstack-studio`, `spanstack-lsp`) |
| `spanstack-cli[visual]` | visual builder commands (`spanstack-visual`) |
| `spanstack-cli[templates]` | `new --template ...` ready-made apps (vendored modules) |
| `spanstack-cli[full]` | all of the above |

Invoking a command group without its extra fails with a
`ModuleNotFoundError` naming the missing package.

`spanstack doctor` checks all 82 ecosystem packages and reports
uninstalled optional ones as `MISSING` (exit code 1). That is expected
on a small-chain install; install the root meta-package with
`spanstack[full]` for a complete environment where doctor passes.

Alpha software (0.24.0-alpha); APIs may change. MIT licensed — see
`LICENSE`. Source: https://github.com/zaydsafi/spanstack
