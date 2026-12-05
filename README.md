# CrossGame-UT

**A cross-game universal-token economy: an agent-based simulator and a double-entry ledger service that enforce the same rules.**
<img width="1604" height="914" alt="image" src="https://github.com/user-attachments/assets/2a9b790d-5c3e-4f2c-bfac-005ab7669ff1" />

![python](https://img.shields.io/badge/python-3.10%2B-blue) [![CI](https://github.com/ajaypratapdevra/crossgame-ut/actions/workflows/ci.yml/badge.svg)](https://github.com/ajaypratapdevra/crossgame-ut/actions/workflows/ci.yml) ![license](https://img.shields.io/badge/license-MIT-lightgrey)

Players of different games can convert value between games through a single **universal token (UT)**, with no cash, no crypto and no player-to-player trading. Each game keeps **one** convertible currency, and every conversion goes `game currency -> UT -> game currency`.

Opening a conversion path between games creates an exploit: farming bots can grind the easy game and cash out into the hard one. This project asks how much of the exploit a set of controls removes, and then implements those controls as a ledger service.

> **Scope.** This is a closed-loop, non-cash system built as an engineering and economics study. It has no deposits or withdrawals and holds no real money. Adding any cash redemption would be a separate legal question; this repository is not legal advice.

## Headline results

Two simulated games (A: easy and inflating, B: scarce and stable), 4,000 players, 5% farming bots, 180 days, 3 seeds. Full tables are in [`docs/results.md`](docs/results.md).

| | Isolated | Naive conversion | Controlled conversion |
|---|---|---|---|
| Bot extraction with 5% bots (Rs/day) | none | 6,570 | **158** (-97.6%) |
| Real players' buy fill rate | n/a | 100% | 99.3% |
| Game A supply index (1.0 = healthy) | 1.18 | 0.97 | 1.02 |
| Game B supply index | 0.96 | 0.77 | 0.81 |
| F2P unmet demand | 25.4% | 24.1% | 24.6% |
| Developer store revenue (Rs/day) | 338 | 326 | 331 (-2%) |

![Bot extraction](docs/figures/bot_extraction.png)

**What the experiments show**

1. **A conversion path without controls is an extraction channel.** Bot extraction scales linearly with the bot population (26,000 Rs/day at 20% bots). With controls it flattens at about 200 Rs/day.
2. **The per-account cooldown does most of the work.** Removing it alone brings extraction back 4x and cuts real players' fill rate to 95%. The per-conversion cap and the daily import budget come next. The fee, dynamic rates and the UT lock had no visible effect on bot extraction in this model; their role is stability and arbitrage resistance, which this simulation does not test.
3. **Security costs convenience.** A 3-day cooldown reduces real players' conversion volume by about 25% compared with no cooldown, so the cooldown length is a product decision.
4. **Player benefit is small.** Cross-game conversion reduces F2P unmet demand by about one percentage point, and developers give up about 2% of store revenue because converted currency replaces some purchases. Conversion is a convenience feature, not a fix for the F2P gap.
5. **The UT pile-up is mostly behavioural, and the obvious fix does not work.** Unspent UT reaches about 50,000 Rs-equivalent by day 180, which is a liability. Expiring *idle* UT barely helps, because players who keep selling never go idle. Age-based expiry works but costs real players 10% to 45% of their conversion volume depending on the window. Most of the pile comes from simulated players selling with nothing to buy: if they sell only when they need something, it falls about 95% with no change in buy fill rate. The product implication is an atomic "swap" at the point of need, which the ledger and demo now implement (see [`docs/DESIGN.md`](docs/DESIGN.md), sections 5b and 5c).
6. **A swap removes the pile-up, but it needs its own cooldown.** In simulation a one-step swap leaves zero UT outstanding with real players' fill rate unchanged (99.1% against 99.4%). The same 3-day cooldown then lets bots extract 49% more (233 against 156 Rs/day), because a swap spends one cooldown where sell-then-buy spends two. A 5-day swap cooldown brings extraction to 142 Rs/day at a 99.5% fill rate, so the ledger has a separate `swap_cooldown_days` rule.

![Swap versus two-step](docs/figures/swap_vs_two_step.png)

![Ablation](docs/figures/ablation.png)
![Cooldown tradeoff](docs/figures/cooldown_tradeoff.png)
![Expiry trade-off](docs/figures/expiry_tradeoff.png)
![Sell behaviour](docs/figures/sell_behavior.png)

## Try it: interactive demo

```bash
pip install -e ".[dev]"
ut-demo            # http://127.0.0.1:8001
```

**Live demo:** https://crossgame-ut-demo.vercel.app

Two toy games share one wallet on the **real ledger code**. Convert currency yourself (cooldown, lock and fees are visible), then run the same farming bots against a naive design and the controlled design:

![Demo: try it](docs/figures/demo_try_it.png)
![Demo: bot attack comparison](docs/figures/demo_attack.png)

With 20 bots over 14 days, the naive design leaks about 6,500 rupees of value and the controlled design about 320 (-95%). Refused attempts are listed by rule (cooldown, cap, import budget).

### Deploy it on Vercel

The demo is stateless (the browser keeps the action list and the server replays it on the real ledger), so it runs on serverless hosting.

1. Push this repo to GitHub.
2. On vercel.com choose **Add New, Project**, import `crossgame-ut`, keep Framework Preset **Other**, leave the build command empty, and click **Deploy**.
3. Or from a terminal: `npm i -g vercel && vercel --prod`.

`api/index.py` exposes the app, `vercel.json` routes every path to it, and `requirements.txt` lists only the three runtime dependencies. The attack comparison is capped at 40 bots and 20 days to stay inside the function time limit. The persistent ledger service (`ut-ledger`) needs a real disk and is not meant for Vercel; use the Dockerfile on Render, Railway or Fly for that.

## Rules enforced

| Rule | Purpose |
|---|---|
| One convertible currency per game | Keeps each economy's value in one place |
| Only path is game currency -> UT -> game currency | No player-to-player trading, no side markets |
| Selling **burns** currency, buying **mints** it | Supply moves between games instead of being created from nothing |
| Bid/ask fee | Makes round trips cost money |
| **Cooldown** per wallet | Rate-limits the exploit; the most effective control |
| **UT lock** after a sell | Delays spending of freshly converted value |
| **Per-conversion cap** (in days of a game's typical income) | Bounds the size of any single move |
| **Daily import budget** per game (fraction of its daily faucet) | Bounds how much foreign value a game absorbs per day |
| **Dynamic rates** from each game's money-supply index, slew-limited to 1% per day | Rates follow growth and inflation without jumping |
| One account per game per wallet; wallet linked to at least 2 games to convert | Identity and multi-account limits |

Design rule checked in the code: the fee must be at least as large as the worst-case rate drift inside one cooldown window (here 5% against 3.0%), otherwise rate movement alone creates a risk-free round trip.

## Architecture

```mermaid
flowchart LR
    subgraph Games
      GA[Game A server]
      GB[Game B server]
    end
    GA -- "snapshot (supply, faucet)<br/>sell / buy + idempotency key" --> API
    GB -- "snapshot / sell / buy" --> API
    API[FastAPI service] --> SVC[LedgerService<br/>rules + rate controller]
    SVC --> DB[(SQLite, WAL<br/>double-entry entries)]
    SVC -. "signed mint order" .-> GA
    SIM[Agent-based simulator] -. "same rate rules<br/>crossgame_ut.core" .-> SVC
```

- **`crossgame_ut.core`**: pure pricing rules (target rate, slew-limited step, spread, round-trip and drift checks), shared by the simulator and the ledger.
- **`crossgame_ut.sim`**: vectorised numpy simulator, experiments (scenarios, ablation, cooldown and bot sweeps), plots, and the `ut-sim` CLI.
- **`crossgame_ut.ledger`**: multi-asset double-entry ledger on SQLite with a FastAPI layer.

### Ledger guarantees

- **Double-entry, append-only.** Every transfer posts entries that sum to zero per asset (UT and one asset per game). Balances are verified against entries by `verify_integrity()`.
- **Idempotent.** Every conversion needs an idempotency key. A replay returns the stored result without moving money; reusing a key with a different request is rejected.
- **Serialised writes.** Writes run in `BEGIN IMMEDIATE` transactions, so concurrent requests cannot overspend a wallet or exceed an import budget.
- **Integer money.** UT is stored as integer micro-UT, with rounding that never favours the caller.
- **Signed mint orders.** A buy returns an HMAC-signed order that the game server verifies with `verify_order()` before minting.
- **Auth.** Game servers authenticate with `X-Game-Key`, admin routes with `X-Admin-Key`.

## Quickstart

```bash
git clone https://github.com/ajaypratapdevra/crossgame-ut.git && cd crossgame-ut
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"           # use ".[sim]" if you only want the simulator + plots

pytest                                  # 91 tests (rules, concurrency, fuzz, API, demo, simulator)
ut-demo                                 # interactive demo at http://127.0.0.1:8001
ut-sim reproduce --out docs             # re-run every experiment, rewrite figures + docs/results.md
python examples/demo_two_games.py       # walk through every rule against the ledger
```

Run the API:

```bash
export UT_ADMIN_KEY=change-me
ut-ledger --db ut_ledger.db --port 8000     # interactive docs at http://127.0.0.1:8000/docs
```

```bash
# register a game (admin), then use its returned secret as X-Game-Key
curl -s -X POST localhost:8000/games -H "X-Admin-Key: $UT_ADMIN_KEY" -H 'content-type: application/json' \
  -d '{"game_id":"quest","name":"Quest Online","nominal":0.005,"target_supply":5000,"income_ref":1000}'

curl -s -X POST localhost:8000/wallets -H 'content-type: application/json' -d '{"wallet_id":"alice"}'
curl -s -X POST localhost:8000/wallets/alice/links -H 'content-type: application/json' \
  -d '{"game_id":"quest","game_account_id":"alice_q"}'

curl -s -X POST localhost:8000/wallets/alice/sell -H "X-Game-Key: $QUEST_SECRET" -H 'content-type: application/json' \
  -d '{"game_id":"quest","units":1000,"idempotency_key":"sell-001"}'
```

Docker: `docker build -t crossgame-ut . && docker run -p 8000:8000 -e UT_ADMIN_KEY=change-me -v ut-data:/data crossgame-ut`.

### API

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/games` | admin | Register a game |
| POST | `/games/{id}/snapshot` | game | Daily economy report; moves the rate and import budget |
| GET | `/games/{id}/quote` | none | Rate, bid, ask, remaining import budget |
| GET | `/games/{id}/report` | none | Units minted and burned |
| POST | `/wallets` | none | Create a wallet |
| POST | `/wallets/{id}/links` | none | Link a game account (one per game) |
| GET | `/wallets/{id}` | none | Available and locked UT, cooldown state |
| POST | `/wallets/{id}/sell` | game | Game currency -> UT |
| POST | `/wallets/{id}/buy` | game | UT -> game currency; returns a signed mint order |
| GET | `/swap/quote` | none | How much of currency A a swap into N units of currency B costs |
| POST | `/wallets/{id}/swap` | source game | Currency A -> currency B in one atomic step; no UT held; returns a signed mint order |
| GET | `/audit/integrity`, `/audit/system` | admin | Recompute and check every invariant |

Errors are JSON with a stable `error` code (`cooldown_active`, `cap_exceeded`, `import_budget_exceeded`, `insufficient_funds`, and so on).

## Testing

91 tests cover the rate math, every ledger rule, idempotent replay, 16-thread concurrency (one execution per key, no overspend, import budget respected), a 600-step randomized fuzz that re-checks all invariants, the HTTP layer, the demo, and qualitative simulator regressions (bot extraction at least 10x lower with controls, deterministic seeds, rate slew limit). I also broke the cooldown, the negative-balance check and the import budget on purpose, and the suite failed each time.

## Limitations

Read these before quoting any number.

- **Every simulation parameter is an assumption** (`src/crossgame_ut/sim/config.py`). Results are directional, not predictions. Run the sensitivity sweeps before drawing conclusions about a real game.
- **Simplified behaviour.** Bots are one fixed strategy (farm A, cash into B). Real bot operators adapt, spread across wallets and mimic humans.
- **The import budget is a shared daily ceiling**, which is why extraction flattens, but it also means a large bot population could crowd out real players.
- **The ledger cannot see inside a game.** It trusts the game server to deduct currency before calling `sell` and to honour signed mint orders. A compromised game server is out of scope.
- **Wallet authentication is not implemented.** Wallet endpoints are open and the game key is the only credential. A real deployment needs player authentication.
- **SQLite and a single node.** The schema is plain SQL and ports to PostgreSQL, but that port is not done. The Docker image was written but not built in the development environment.
- **The ledger has no expiry operation yet.** The simulator shows the trade-offs; the swap removes the idle-UT problem instead. The swap result assumes players swap only at the moment of need; players who want to bank UT for later are not modelled.

## Roadmap

- Model players who bank UT deliberately, and test whether the 5-day swap cooldown holds up against bots that adapt
- Optional long-window token expiry in the ledger
- Net-flow-aware rate controller (react to the direction of conversions, not only money supply)
- Behavioural bot detection feeding per-wallet limits
- PostgreSQL backend with `SELECT ... FOR UPDATE`
- Player authentication and a minimal Unity or Godot SDK

## Repository layout

```
src/crossgame_ut/
  core/      shared rate rules
  sim/       simulator, experiments, plots, CLI
  ledger/    double-entry service, SQLite schema, FastAPI app
  sdk.py     client library for game servers (stdlib only)
  demo/      interactive demo: two toy games on the real ledger
tests/       pytest suite
docs/        DESIGN.md, results.md, figures/
examples/    ledger walkthrough and a real-HTTP game integration (integrate_game.py)
notebooks/   the original single-file Colab version with executed outputs
```

More detail: [`docs/DESIGN.md`](docs/DESIGN.md). Connecting a game: [`docs/INTEGRATION.md`](docs/INTEGRATION.md). The write-up: [`docs/CASE_STUDY.md`](docs/CASE_STUDY.md).

## License

MIT