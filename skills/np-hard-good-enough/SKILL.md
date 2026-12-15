---
name: np-hard-good-enough
description: Spot problems that blow up when you try every combination (NP-hard search: scheduling, routing, packing, assignment, tuning many settings, picking the best mix of options, fitting model weights) and solve them the practical way - a fast checker plus a good-enough search with a stop rule - instead of brute force. Use when a script loops over itertools.product/permutations, when runtime multiplies with every extra item, when someone asks for "the optimal" plan, or when building generate-and-verify agent loops.
---

# NP-hard: stop searching for perfect, get good fast

Source: "Training is NP-hard (and why gradient descent works anyway)", Machine Learning
from Scratch part 46 (TikTok, 2026).

## The ideas in one screen

- **P** = problems a computer solves quickly: time grows like a power of the input
  (n squared: 10 items ~100 steps, 1,000 items ~1,000,000 steps, still instant).
- **Trying every combination** doubles (or multiplies) the work with every extra item.
  At 1,000 items no computer ever finishes.
- **NP** = problems where a proposed answer is quick to **check**, even if finding it is
  hard. Sudoku: filling it is hard, checking a filled grid takes seconds. Everything in P
  is in NP (solve it yourself and compare).
- **P vs NP** = is everything that's quick to check also quick to solve? Open Millennium
  Prize problem ($1M). Most researchers think no.
- **NP-complete** = the hardest problems in NP. Blum & Rivest (1988): finding weights that
  fit every training example is NP-complete, even for a 3-neuron on/off network.
- **Why training works anyway:** gradient descent never searches for the perfect weights.
  It walks downhill on the error and stops when the weights are good enough. The proof is
  about the worst possible cases; real data is usually much friendlier.
- **The demo numbers:** 7 weights x 10 values each = 10 million combinations, 25 s of CPU;
  every extra weight multiplied the time by 10 (5 weights 0.23 s, 6 weights 2.5 s,
  7 weights 25 s). Gradient descent beat the best grid answer after **17 steps**, and after
  1,000 steps its error was a third lower (0.0100 vs 0.0148).

## Rules for agents

1. **Count before you loop.** Before any brute-force loop (`itertools.product`,
   `permutations`, nested loops over options), compute the number of combinations
   (`values ** settings`, `n!`). If it's over ~10 million, don't run it. Pick a method below.
2. **Time two sizes.** Run with n and n+1. If the time multiplies (x2, x10) instead of
   adding, it's exponential. It will not finish at real size. Stop and switch.
3. **Ask "is good enough fine?"** Almost always yes (shift schedules, routes, ad mixes,
   tag layouts, job plans). Say up front what "good enough" means as a number or a pass/fail
   check, plus a time or step budget.
4. **Build the checker first.** NP problems are cheap to check. Write `score(answer)` or
   `is_valid(answer)` before writing the solver. The checker is also your test.
5. **Search smart, not everything.** In order of reach:
   - smooth number settings -> gradient descent / `scipy.optimize.minimize`
   - discrete choices -> greedy first, then local search (swap two things, keep it if the
     score improves), simulated annealing, random restarts
   - many constraints (schedules, assignment, packing, routing) -> a solver: Google OR-Tools
     (CP-SAT, routing), `pulp` for linear programs. These handle the worst of it for you.
6. **Always keep a stop rule:** score target reached, no improvement for N steps, or the
   time budget is used up. Return the best answer found so far, with its score.
7. **Never promise "optimal"** for a big NP-hard problem. Say "best found in X seconds,
   score Y", and say how it compares to the simple baseline.

## Generate-and-verify (how this fits agent work)

Checking is cheap, solving is hard. Same shape for LLM agents: let the model propose,
let code check. A test suite, a linter, a schema validator, a compile, a simulator run, a
rubric score. Retry with the checker's feedback, capped. This is the validator-plus-retry
node from the `graph-engineering` skill. The checker is what makes the output trustworthy,
not the generator.
## Where it shows up in Nymrax

- Ranking which checks to try first when troubleshooting: a scored greedy order, not every
  possible order.
- Content scheduling (posts across several platforms with daily limits): greedy fill plus swap
  improvements, not every permutation.
- Tuning (control-loop gains in a simulator, video encode settings, model hyperparameters):
  coordinate or gradient-style search with a budget, not a full grid.
- Outreach mixes, shift planning, layouts, routing: OR-Tools if the constraints are real;
  greedy if they are loose.

## Minimal patterns

```python
import math, itertools
combos = 10 ** 7                      # values ** settings
if combos > 10_000_000:
    raise SystemExit("too many to brute force - use local search or a solver")

# local search with a stop rule
import random
def improve(start, score, neighbors, budget=5000, patience=300):
    best, best_s, stale = start, score(start), 0
    for _ in range(budget):
        cand = random.choice(neighbors(best))
        s = score(cand)
        if s < best_s: best, best_s, stale = cand, s, 0
        else: stale += 1
        if stale >= patience: break
    return best, best_s
```
