# Design notes

## 1. Problem

Independent games have isolated economies. A shared universal token (UT) could let value move between them, but any conversion path is also an exploit path: farm the easy game, convert, spend in the hard game. The design question is which controls make the path safe without making it useless.

Out of scope on purpose: cash in or out, crypto, discounted selling pools, and player-to-player trading.

## 2. Mechanism

```
game currency (A) --sell--> UT --buy--> game currency (B)
   burned in A                          minted in B
```

- Each game exposes exactly one convertible currency.
- `rate` is the UT value of one unit of a game's currency. It follows the game's **supply index** (money supply per active player divided by the developer's healthy target): `target = nominal * index^-k`, clipped to `[0.25, 4] * nominal`. The live rate moves toward the target with smoothing (`ema = 0.2`) and a hard slew limit (1% per daily snapshot).
- Prices are `bid = rate * (1 - fee/2)` when selling and `ask = rate * (1 + fee/2)` when buying.

### Controls and why each exists

| Control | Default | Threat addressed |
|---|---|---|
| Fee (spread) | 5% | Round-trip arbitrage; rate drift between legs |
| Cooldown | 3 days per wallet | Rapid repeated extraction |
| UT lock | 2 days after a sell | Instant re-spending of fresh value |
| Per-conversion cap | 2 days of a game's typical income | One oversized move |
| Daily import budget | 10% of the game's smoothed daily faucet | A game flooded with foreign value |
| Slew-limited rates | 1% per day | Rate manipulation, sudden jumps |
| Account linking | 1 account per game per wallet; at least 2 linked games | Multi-account abuse, one-sided wallets |

**Rate design rule.** A round trip is risk-free profit if rate drift inside one cooldown window exceeds the fee. With slew `s` and cooldown `c` days the worst-case drift is `(1+s)^c - 1`. Defaults: 3.03% against a 5% fee. `core.rates.worst_case_drift` and a unit test enforce the relationship.

## 3. Ledger model

Multi-asset, double-entry, append-only. Assets: `UT`, and `G:<game>` per game.

| Account | Asset | May go negative | Meaning |
|---|---|---|---|
| `w:<wallet>:ut` | UT | no | Spendable UT |
| `w:<wallet>:ut_locked` | UT | no | UT inside the lock period |
| `sys:ut:issuer` | UT | yes | Counterparty for UT creation; its negation is UT outstanding |
| `sys:ut:fee_sink` | UT | no | Collected fees |
| `sys:g:<game>:ext` | `G:<game>` | yes | The game's own books |
| `sys:g:<game>:burned` | `G:<game>` | no | Cumulative currency burned by sells |
| `sys:g:<game>:minted` | `G:<game>` | yes | Cumulative currency minted by buys (negative) |

**Sell** of `u` units at rate `v` and fee `f`:

```
G asset: ext -u, burned +u
UT:      issuer -gross, wallet(locked or spendable) +net, fee_sink +fee      (gross = net + fee)
```

**Buy** of `u` units:

```
UT:      wallet -cost, issuer +gross, fee_sink +fee                          (cost = gross + fee)
G asset: ext +u, minted -u
```

### Invariants checked by `verify_integrity()`

1. Entries sum to zero per transfer and per asset.
2. Stored balances equal the sum of entries for every account.
3. No non-negative account is below zero.
4. Every entry's asset matches its account's asset.
5. Each asset's balances net to zero across the system.
6. Each wallet's locked balance equals its open lock records.

### Concurrency and idempotency

- Every write transaction starts with `BEGIN IMMEDIATE`, so writers are serialised. This is what makes the import budget and wallet balance checks race-free.
- The idempotency key is unique per wallet. A stored request hash distinguishes a legitimate replay (return the stored response) from key reuse with a different request (reject).
- Replays skip cooldown and budget checks because they do not move money again.

### Trust boundary

The ledger records UT and converts rates; the game server owns player balances. `sell` is called only after the game has deducted the currency; `buy` returns a signed mint order that the game verifies and executes. A game server that lies is outside the threat model. Wallet-level authentication is not implemented.

## 4. Simulation method

- Population: 4,000 real players, 40% present in both games (only they can convert), 12% payers, a fraction of Game A members join over time.
- Game A is easy and inflates (income grows 0.3% per day); Game B is scarce and stable.
- Daily loop (vectorised): update rates, earn, buy (UT to currency), sell (currency to UT), store purchases, spending, upkeep sink.
- Attackers: bots farm only Game A at 5x a normal player's income, sell everything, and buy Game B currency up to the cap.
- 180 days, 3 seeds. Deterministic per seed.

### Metric definitions

| Metric | Definition |
|---|---|
| Supply index | Mean balance of real members divided by 5 days of income, averaged over the last 60 days |
| F2P unmet demand | Value of demand a free player could not meet, divided by total F2P demand, last 60 days |
| Bot extraction | Units of Game B currency bots obtained through conversion, valued at store price, per day |
| Real buy fill | Units real players received divided by units they requested |
| Real conversion volume | Value of both legs of real players' conversions per day |
| UT float | UT in wallets plus UT still locked at the end of the run |

### Calibration

The model starts every game at the healthy level and shows a transient dip in the first ~25 days while balances settle; read the late-horizon values. The sink rate (2% per day) was chosen so that the isolated Game B economy is roughly stable, which gives the comparisons a fair baseline.

## 5. What the results do and do not support

- Supported: with the shared bot behaviour, controls cut extraction by about 98%, and the cooldown is the dominant control; extraction scales linearly with bots without controls.
- Supported: the player-side benefit is small in this model.
- Not supported: any claim about a specific real game, about bots that adapt, or about arbitrage (no rate-manipulation attacker is simulated).
- The lock, fee and dynamic-rate controls show no effect on the bot metric here. That is a statement about this metric and this attacker, not proof they are useless.

## 5b. The UT pile-up: three experiments

Unspent UT accumulates (about 50,000 Rs-equivalent by day 180 in the headline scenario). Three experiments looked at it:

1. **Idle expiry (UT burned after N days without any conversion): does not work.** Even a 14-day window only reduced the float from 55,770 to 49,440. Every sell resets the "last conversion" clock, and the holders are active players who keep selling more than they spend, so they never go idle. This was my first design and the simulation disproved it.
2. **Age-based expiry (each unit of UT expires N days after it becomes spendable, oldest spent first): works, at a real cost.** It cuts the float (60 days: 29,150; 30 days: 17,234) and flattens growth, and it has no effect on bots, who spend immediately. But real players lose value: 10% of their conversion volume at 120 days, 31% at 60 days, 45% at 30 days. "Use it or lose it" on value players earned is a trust problem; if used, prefer a long window with warnings.
3. **The pile-up is mostly behavioural.** In the model, players sell surplus with a 30% daily chance even when they have nothing to buy. Cutting that chance to 0 (sell only when you need something) reduces the float by about 95% (55,770 to 2,664) while real buy fill rate and F2P unmet demand do not change. Whether real players behave like the 30% case is unknown and is the first thing to measure in a pilot.

**Implication for the product.** Offer conversion as a single atomic "swap" at the point of need (spend Game A currency on a Game B item) rather than as a separate "sell into a wallet" step, so players rarely hold UT at all. Keep expiry as an optional long-window safety net. The ledger now implements the swap (`LedgerService.swap`, `POST /wallets/{id}/swap`): one transfer burns the source currency, mints the destination currency and routes the UT through the issuer and fee sink, so a wallet never holds UT. The caller asks for N units of the destination currency and the ledger charges the smallest source amount that pays for them, which keeps rounding dust under one source unit. Cooldown, links, the source-side cap and the destination-side import budget all apply. It does not implement expiry yet because the data says the swap design matters more.

## 5c. Testing the swap: it fixes the pile-up and quietly weakens the cooldown

The swap (burn currency A and mint currency B in one transfer, so no UT is held) was added to the simulator and compared against the two-step flow, with the same fee, cap, import budget and 5% bots (`sweep` in `docs/results.md`).

| design | UT outstanding (day 180) | real buy fill | bot extraction (Rs/day) |
|---|---:|---:|---:|
| two-step, as modelled | 53,796 | 99.4% | 156 |
| two-step, sell only at need | 2,400 | 99.4% | 157 |
| one-step swap, 3-day cooldown | 0 | 99.1% | **233** |
| one-step swap, 5-day cooldown | 0 | 99.5% | 142 |

Two results, one of them unwelcome:

1. **The swap removes the pile-up outright at no visible cost to real players.** UT outstanding is zero by construction and the buy fill rate is unchanged.
2. **At the same 3-day cooldown it lets bots extract 49% more.** A sell-then-buy is two conversions and so spends two cooldowns before a bot can go again; a swap does the same job in one. Bot throughput roughly rises by the ratio.

The fix is a longer cooldown for swaps. The sweep shows 5 days brings extraction to 142 Rs/day, below the two-step design's 156, while real players' fill rate stays at 99.5%. The ledger therefore has `Rules.swap_cooldown_days` (default: same as `cooldown_days`; recommended 5 when swaps are offered).

What this does not show: real players convert less often under a 5-day swap cooldown (about 212 versus 258 Rs/day of conversion volume at 3 days), and the model assumes players swap only at the moment of need. Players who want to bank UT for later are not modelled.

## 6. Extensions

1. Model swaps in the simulator to measure their effect on the pile-up; optional long-window age-based expiry in the ledger (lot-level FIFO accounting).
2. A rate controller that reacts to net conversion flows.
3. An adaptive bot (multi-wallet, human-like timing) and a rate-manipulation attacker.
4. PostgreSQL, wallet authentication, and an SDK for a real engine.
