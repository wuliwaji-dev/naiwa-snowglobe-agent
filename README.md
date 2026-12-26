# NAIWA Snowglobe 🧶❄️

A personal agent that lives on a **Fly.io Sprite**, built for **Hack-mas 2026**
(Dec 26 2026 – Jan 1 2027). It wears a gloriously ugly sweater, keeps its
memory on the Sprite's persistent disk, and — the important part — **its model
API key never enters the Sprite**. The key lives in a Sprites **connector**;
the agent discovers and calls it through the Sprites gateway.

## What it does

- **Chat** in English / 中文 / Melayu / Cantonese, answered by a model reached
  through the Sprites connector gateway.
- **Persistent memory** — `remember …` writes to `data/state.json` on the
  Sprite disk; it survives sleeps and restarts.
- **Tasks + briefing** — `task …`, then `briefing` for the morning snowglobe
  report (open tasks, latest memory, and the house rule: *money actually
  earned > submissions made*).
- **Connector proof panel** — live `/api/status` shows the gateway, the
  connectors granted to this Sprite, and proves **zero provider API keys are
  present in the Sprite's environment**.
- **Never dies on stage** — if the connector is unreachable, a local
  rule-based brain still handles memory, tasks and briefings.

## How the connector is used (zero keys on the Sprite)

1. On boot (and on demand) the agent auto-discovers connectors:
   - Sprites 2: `GET http://sprite.internal/v1/gateway/list`
   - Sprites 1: `GET https://api.sprites.dev/v1/gateway/list`
2. It uses the **GitHub connector** (OAuth as wuliwaji-dev, granted to Sprites
   with the `naiwa-` name prefix): `GET {gateway}/github/{connection_id}/user`
   and `/user/repos` — ask the agent about GitHub and it answers live.
   Model connectors (Gemini / Ollama / OpenRouter) are called the same way
   when granted: `POST {gateway}/{provider}/{connection_id}/v1/chat/completions`.
3. The gateway authenticates the Sprite by identity, checks the connector's
   access policy, and attaches the stored credential. This codebase contains
   no keys, reads no provider key from the environment, and the status
   endpoint verifies that (`provider_keys_on_sprite: []`).

## Live demo

https://naiwa-hackmas-cakdd.sprites.app — try `briefing`, `remember …`,
`task …`, `github`, and the connector-proof panel (`/api/status`).

## Run it

```bash
python3 agent.py          # stdlib only, no dependencies; PORT env, default 8080
```

On a Sprite, register it as a service so it wakes on HTTP requests, e.g.
`sprite-env service register` (see Sprites docs), then open the Sprite URL.

## Files

- `agent.py` — the whole agent (server, connector discovery, local brain, UI)
- `data/state.json` — created at runtime on the Sprite disk (memories/tasks)

Built during Hack-mas 2026 by LEIYUN LAU (@Waji6668) with AI assistance,
as the rules allow. One entry, Singapore. 🎄
