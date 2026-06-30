# DRW March Madness Trading Bot

An automated trading system built for DRW's March Madness Trading Tournament (March–April 2025). The bot prices live win-probability contracts for NCAA tournament games and trades them on DRW's exchange platform in real time.

## What it does

Each game in the tournament is traded as a contract that pays out based on how far a team advances. The bot's job is to estimate the fair value of that contract *during* a live game — updating continuously as the score changes — and trade against the exchange whenever its own estimate diverges enough from the market price to clear a required edge.

The system is built around four pieces:

**Live data extraction** — polls ESPN's public scoreboard API every 5 seconds for score, game clock, and game state, independent of the exchange's own order book feed.

**Fair value model** — converts score differential, pre-game KenPom-implied spread, and time remaining into a live win probability using a normal-approximation model, then converts that win probability into a dollar fair value based on the tournament's round-by-round payout structure (back-solving the implied expected value of advancing from the pre-game price).

**Execution engine** — compares live fair value to the current market bid/ask. If the edge clears a dynamic threshold (which scales with the market's own bid-ask spread), it sizes a position proportionally to how much edge is available and sweeps multiple levels of the order book to estimate a realistic fill price rather than assuming execution at the top of book.

**Position and risk management** — once a position is open, the bot manages it through four states depending on how the edge evolves: scaling in further if the edge improves, a soft exit (selling down gradually) if edge decays into a neutral zone, and a panic exit (aggressively flattening) if edge collapses or goes negative. All fills are logged with markouts at 10s, 20s, 30s, and 300s post-trade to evaluate execution quality after the fact.

## Architecture

```
main.py               Manages the WebSocket connection to
                      the exchange, tracks fills, and runs the ESPN polling loop
                      alongside the live order book stream

espn_network.py       pulls live scores from ESPN, maps them to tracked teams,
                      and computes time remaining and live spread vs. pre-game spread

fv_calculator.py      the pricing model — win probability from score state,
                      fair value from win probability and round payouts

orderexecution.py     the decision engine — when to enter, scale, exit, or panic,
                      position sizing, order book sweeping, and markout tracking

trading_client.py     low-level exchange connectivity (WebSocket, order placement,
                      position sync)

config.py             environment switches between TEST and LIVE risk parameters
```

## Why it's built this way

The two data sources — ESPN for the underlying game state and the exchange for the tradeable market — are deliberately kept independent and run as separate async loops feeding into shared state. This means a slow or failed ESPN poll never blocks order execution, and the bot can keep quoting off its last known fair value while it waits for the next score update.

Risk is handled at the position level : the four-state system (entry → scale-in → soft exit → panic exit) means the bot's aggressiveness changes based on how its edge is evolving, not just whether it currently has a position. This mirrors how a market maker manages inventory against a moving fair value rather than treating every trade as independent.

## Result

Built and traded live during the tournament; the markout logging (`track_markouts`) was used throughout to check whether fills were being picked off or were holding edge after execution, which fed back into tuning the required-edge threshold over the course of the tournament.

---
