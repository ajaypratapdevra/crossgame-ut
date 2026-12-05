# Case study: a universal token for moving currency between games

Ajay Pratap Devra

## The problem

Players earn currency in one game and want value in another. Letting them convert is a feature, but a conversion path is also an extraction channel: farming bots earn currency where it is cheap to earn and cash it out where it is expensive. The goal was a closed-loop design with no cash, no crypto and no player-to-player trading, where each game has one convertible currency and every conversion goes game currency, to a universal token (UT), to game currency.

## The design

Selling burns currency in the source game and buying mints it in the destination game. Five controls sit on that path: a fee (5%), a per-wallet cooldown (3 days), a lock on newly received UT (2 days), a cap per conversion (two days of typical income) and a daily import budget for each game (10% of what its players earn). Rates move slowly with each game's money supply, so a flooded economy cannot be drained at yesterday's price. The fee must be at least the worst-case rate drift inside one cooldown window (5% against 3.03%), or the rate controller becomes an arbitrage source.

Two pieces of software came out of it, built to be checked against each other:

- **A simulator.** 4,000 agents, two games, bots that farm the easy game and cash into the hard one, 180 simulated days, reproducible from one command.
- **A ledger service.** A double-entry, append-only ledger in SQLite with integer micro-UT, idempotency keys, signed mint orders, an integrity audit, a FastAPI service and a stdlib client library for game servers.

A live demo runs the same ledger code in the browser.

## What the simulation found

- With no controls, bot extraction grows linearly with the bot population (26,000 Rs/day at 20% bots). With all controls it flattens at about 200 Rs/day. At 5% bots that is 6,570 against 158 Rs/day, a 97.6% cut.
- The cooldown does most of the work. Removing it alone brings extraction back about 4x. The fee, dynamic rates and the lock had no visible effect on bots; their job is stability, which the simulation does not test.
- Security costs convenience: a 3-day cooldown cuts real players' conversion volume by about 25%.
- Unspent UT piles up to about 50,000 Rs-equivalent. Expiring idle UT does not help, because every sale resets the clock. Age-based expiry works but costs real players 10% to 45% of their conversion volume.

## The part I got wrong, and fixed

Most of the pile-up came from simulated players selling with nothing to buy. The fix I proposed was a one-step swap that never lets UT reach a wallet. I built it in the ledger and then tested it in the simulator.

It worked on the problem: UT outstanding fell to zero and real players' buy fill rate stayed at 99%. It also made the system easier to attack. At the same 3-day cooldown, bots extracted 49% more (233 against 156 Rs/day), because a sell-then-buy spends two cooldowns and a swap spends one. A longer swap cooldown fixes it: at 5 days extraction is 142 Rs/day with a 99.5% fill rate. The ledger now has a separate `swap_cooldown_days` rule for exactly this.

## Engineering notes

- 91 tests, including a concurrent-writer test and random-use tests that check the ledger's invariants after every run. Key tests were mutation-checked, meaning I broke the code on purpose to confirm the test fails.
- A lost network response cannot charge a player twice: the client library retries with the same idempotency key, and the ledger returns the original result.
- GitHub Actions runs the tests on three Python versions, builds the Docker image and runs a real-HTTP integration example on every push.

## Limits

Every simulation number comes from assumptions in `src/crossgame_ut/sim/config.py`, not from real player data. Bots here are one fixed strategy; adaptive bots would likely do better against any fixed rule set. The swap result assumes players swap only when they need something. The ledger has no expiry operation. The client library has been tested against a test server, not a game engine. Nothing here has been used by a real game. And whether a design like this is legal depends on how it is used: a closed-loop token earned in play and spent in games is a different question from one that can be bought or cashed out.

## What I would do next

Pilot with two real games and a few hundred opted-in players, watch net minted versus burned per game, start with tight limits and loosen them with data, and model players who bank UT on purpose.
