# Integrate your game

This is the path a studio follows to connect a game to the ledger. Allow about an hour for a first working version.
A runnable version of everything below is in [`examples/integrate_game.py`](../examples/integrate_game.py).

## What you build, and what you do not

Your game server keeps owning its own currency. The ledger owns only the exchange: it decides whether a
conversion is allowed (cooldown, caps, import budget), prices it, and records it in a double-entry log.

```
Player -> your game server -> ledger  (sell / buy / swap)
                 |                |
          your database     signed mint order  ->  your game server grants currency
```

| Who | Trusts | Because |
|---|---|---|
| Ledger | your game's key (`X-Game-Key`) | only your server can call sell/buy/swap for your game |
| Your server | the ledger's signed mint order | it checks an HMAC signature made with your secret before granting currency |
| Anyone else | nothing | clients never talk to the ledger directly |

The ledger cannot see inside your game. If your server deducts currency and then lies about it, the ledger cannot
tell. That boundary is the reason the SDK makes the deduct-first, refund-on-refusal pattern the default.

## Steps

1. **Run a ledger.** `ut-ledger --host 0.0.0.0 --port 8000` (set `UT_ADMIN_KEY` and `UT_DB`) or the Docker image.
2. **Register your game** (once, with the admin key). You choose three numbers:
   - `nominal`: UT per unit of your currency when your economy is healthy (for example 0.005 UT per Gold).
   - `target_supply`: currency a typical active player holds when things are healthy.
   - `income_ref`: what a typical player earns per day. Conversion caps are expressed in days of this.
   The response contains your game's `secret`. It is shown once. Put it in your server's configuration.
3. **Report once a day.** Send average currency held per active player and total currency earned that day.
   Rates move slowly in response, and the daily import budget is a fraction of the earned total.
4. **Link players** who opt in: one wallet, one account per game. A wallet needs at least two linked games to convert.
5. **Wire the three flows** below.

```python
from crossgame_ut.sdk import GameServerClient, UTError, UnknownOutcome

ut = GameServerClient("https://ledger.example.com", "quest", game_secret)

# sell: your currency -> UT
ut.sell(wallet_id, 1000, deduct=db.deduct_gold, refund=db.add_gold)

# buy: UT -> your currency (granted only after the signature is verified)
ut.buy(wallet_id, 5, grant=db.grant_from_order)

# swap: one step, no UT left in the wallet. The source game deducts and calls the ledger,
# the destination game's server redeems the order it receives.
result = ut.swap(wallet_id, "arena", 5, deduct=db.deduct_gold, refund=db.add_gold)
arena_ut.redeem(result["mint_order"], arena_db.grant_from_order)
```

## Rules your code must follow

- **Deduct first, then call.** Never call sell without having already taken the currency from the player.
  The SDK refunds only when the ledger refuses, because a refusal means nothing happened.
- **Never refund on `UnknownOutcome`.** It means the network failed after the request may have been processed.
  Retry with the same `idempotency_key`; the ledger returns the original result instead of charging twice.
- **Make granting idempotent on `order_id`.** The same mint order can reach you twice. Store granted order ids.
- **Keep the secret server-side.** It authenticates your calls and signs your mint orders.
- **Do not let clients choose the price.** Quote from the ledger; do not compute rates in your client.

## Errors you should expect

| `error` | HTTP | What it means for the player |
|---|---|---|
| `cooldown_active` | 429 | They converted recently. `retry_after_seconds` says when they can try again. |
| `cap_exceeded` | 422 | Too much in one go. `max_units` is the limit. |
| `import_budget_exceeded` | 429 | The destination game has reached today's intake. `remaining` says how much is left. |
| `insufficient_funds` | 409 | Not enough UT. |
| `not_linked` | 403 | The wallet has no account in this game, or fewer than two linked games. |
| `idempotency_conflict` | 422 | The same key was reused for a different request. |
| `unauthorized` | 401 | Wrong game key. |

## A sensible rollout

1. Pilot with two games that agree to link, and a few hundred opted-in players.
2. Watch the ledger's `/audit/system` and each game's `/games/{id}/report` daily: net minted versus burned per game
   shows which way value is flowing.
3. Start with tight limits (a small `cap_days`, a small `imp_frac`) and loosen them with data.
4. Measure how many players hold idle UT. If it is high, push them toward swaps.

Scope reminder: this ledger holds no cash and has no deposits or withdrawals. Adding either would be a separate
legal question this project does not address.
