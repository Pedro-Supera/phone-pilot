# phone-pilot

Let an AI agent operate your Android phone over ADB, but make every action that *sends something
out* pass through a human first. Zero runtime dependencies, Python 3.13.

> **Status: v0.1, tested with a fake `adb` only.** It has not been exercised against a real phone
> yet. Read [Limits](#limits) before trusting it with anything that matters.

## Why

Giving an agent `adb shell` means giving it everything. This tool exposes a small allowlist
instead, validates every argument, and puts a human decision (not a flag the agent can pass) in
front of anything that types, opens a link, or reads private notifications.

| Tier | Commands | Needs a human |
|---|---|---|
| read | `status`, `info`, `apps`, `shot`, `notifications` (redacted) | no |
| input | `open`, `key`, `swipe`, `tap` | only with `--strict` |
| send | `text`, `link`, `notifications --full` | **always** |

Every decision is written to an append-only log where each line carries the hash of the previous
one, so edited or deleted lines are detectable (`phone-pilot verify-log`).

## Use

```bash
uv sync
uv run phone-pilot --serial 192.168.0.20:37123 info
uv run phone-pilot text "hello"          # a dialog shows the exact text; Deny is the default
uv run phone-pilot --strict tap 540 1200 # also gate taps, swipes, keys, opens
uv run phone-pilot verify-log
uv run phone-pilot ask desktop type "focused window" --detail="text to type"  # exit 0 only if approved
```

`ask` lends the same human gate to other tools (shell scripts that type on a desktop, cast to a
TV). Nothing runs inside `ask`: it shows a dialog with the exact `--detail` text, records the
decision in the audit log (URL queries are never logged) and exits `0` only if a human clicked
Approve. The caller must act only on `0`. It does not need adb.

Pair the phone first with Android's *Wireless debugging* (`adb pair`, `adb connect`).
`--approver` is `auto` (zenity dialog, else the terminal), `zenity`, `tty` or `deny`
(refuses everything gated: use it in CI). Exit codes: `0` ok, `1` error, `2` bad input, `3` denied.

## What it blocks

- No free `adb shell`, `install`, `uninstall`, `su`, `settings`, SMS or calls. No `POWER` or `ENTER` keys.
- Text is printable ASCII only and reaches the phone's shell as one quoted word (tested with
  `; $() backticks && |`). Links must be `https`.
- Screenshots never overwrite an existing file. Notifications are redacted unless you approve `--full`.

## Limits

- **The gate is in-process.** An agent that can also drive your screen or keyboard (xdotool, an
  accessibility API) can click the approval dialog itself. Do not give one agent both powers, or
  use `--approver tty` from a terminal the agent cannot type into.
- It does not defend against someone with root on your computer or against a compromised adb.
- The hash chain detects edits, not whole-file replacement.
- `input text` cannot type accents or emoji. `%` is rejected because it is that command's escape.
- `tap`, `swipe` and `key` are not gated by default: they can press a button that sends something
  already typed. Use `--strict` when that matters.

## Develop

```bash
uv run pytest && uv run ruff check . && uv run ruff format --check .
```

MIT licensed.

---

## Português

Deixa uma IA operar o seu celular Android por ADB, mas toda ação que **envia algo para fora**
(digitar, abrir link, ler notificações completas) passa por uma decisão humana de verdade, não
por um parâmetro que a própria IA possa passar. Sem dependências em tempo de execução.

**Estado: v0.1, testado só com um `adb` falso.** Ainda não foi usado num celular real.

- Leitura (`status`, `info`, `apps`, `shot`, `notifications` redigidas): sem aprovação.
- Entrada (`open`, `key`, `swipe`, `tap`): aprovação só com `--strict`.
- Envio (`text`, `link`, `notifications --full`): **sempre** pede aprovação, numa janela com o texto exato.
- Log só de acréscimo, encadeado por hash: `phone-pilot verify-log` acusa linhas editadas ou apagadas.

**Limite principal:** a trava vive dentro do processo. Uma IA que também controle a sua tela ou o
seu teclado (xdotool) pode clicar na janela de aprovação. Não dê os dois poderes ao mesmo agente.
