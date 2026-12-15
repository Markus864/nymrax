---
name: graph-engineering
description: Decide when an agent workflow should be a graph (nodes, edges, shared state, checkpoints) instead of one model running in a loop, and how to build one. Use when designing or fixing a multi-step agent pipeline (departments, approval flows, content pipelines, outreach flows), when an agent repeats or skips steps, loses track of where it is, burns calls retrying, or needs a human approval in the middle; also for knowledge-graph vs plain search questions.
---

# Graph engineering

Source: "Graph Engineering Visually Explained" (the.synthetic.mind, 2026). The name is
new, the idea is old: move the bookkeeping out of the model and into the code around it.
The model does the hard thinking. The workflow keeps track of state, routing, limits and
approvals.

## Loop vs graph

- **Loop:** one model, a set of tools, and every turn it looks at the history and picks
  the next action. Great for a narrow job (read bug, edit, run tests, repeat until green).
- **Where loops break:** add security review, docs, PR, wait for CI, deploy. Now the
  model has to remember what it already did. It redoes finished work, skips steps,
  argues with itself about whether it's done, or deploys twice, because nothing outside
  the model recorded that the deploy happened.
- **Graph:** the workflow itself records what happened, what's allowed next, and what
  must be true before moving on.

## The three parts

1. **Nodes:** one step each. A node can be an agent, a plain function (run tests), a
   validator, an API call (deploy), or a **person** who approves. Not every node needs a model.
2. **Edges:** how you move between nodes. Fixed (code -> test) or conditional (tests
   fail -> back to code; pass -> security review). Deploy isn't reachable until tests AND
   review have passed.
3. **State:** a typed record every node reads from and writes to: files changed,
   tests_passed, review_done, deployed, revision_count. Facts live in fields, not in a long chat.

A graph is not the same as "multi-agent". It can have one agent used in three places,
several agents, or no model at all. What makes it a graph is the state plus the routing rules.

## Why it's worth it (the numbers)

- **Reliability:** 10 steps at 95% each = about 60% end to end (0.95^10). Add a validator
  and one retry per node: each node fails only if both tries fail (5% x 5% = 0.25%), so
  99.75% per node and about 97.5% end to end. Same model, you just catch failures where they happen.
- **Context:** a loop re-reads the whole history every turn, so total tokens grow roughly
  with steps squared. In a graph each node gets only what it needs (the writer gets plan +
  research, the evaluator gets draft + rubric), so it grows close to linearly. That means
  fewer tokens and less junk for the model to wade through.
- **Hard limits:** "revise at most 2 times" in a prompt is a suggestion. A revision counter
  in state, checked before the edge back to `revise`, closes the path for real. No quiet
  runaway of model calls.
- **Checkpoints:** at a human node, save state and pause. The reviewer comes back an hour
  or a day later and the graph resumes there without re-running the planner/researcher/writer.
- **You can inspect it:** how many revisions, why it moved, where it is right now.

## When to use a graph

Use one when the job has any of:
- several stages, branches, or a fixed order that must hold,
- an approval or human step in the middle,
- state that has to survive a long run or a restart,
- actions that must never happen twice (deploy, post, send, pay),
- retries that need a hard cap.

Stay with a plain loop when the job is small, has a few tools, and "done" is obvious
(tests pass). Don't turn every agent into a graph.

## How to build one (any language)

1. **Write the state first.** A dataclass/TypedDict (Python) or struct (Rust) with every
   fact the workflow needs: inputs, outputs of each step, flags, counters, `status`.
   A field you leave out is information that disappears between steps.
2. **List the nodes.** For each one: which state fields it reads, which it writes, and
   whether it needs a model. If it doesn't need judgment, make it a plain function.
3. **Draw the edges.** Fixed edges plus conditional edges written as small functions of
   the state (`if s.tests_passed: return "review"`). Put every limit here (counters, budgets).
4. **Validator + one retry on every model node.** Check the output's shape and the basic
   facts before anything downstream uses it.
5. **Persist state after every node** (JSON file, SQLite, Postgres). That's your checkpoint,
   your audit log and your crash recovery.
6. **Human nodes pause and exit.** Write state, notify (Slack/approval queue), stop. Resume
   by loading state and continuing from that node.
7. **Idempotency:** check the flag before any outward action (`if s.deployed: skip`).

Minimal Python shape (no framework needed):

```python
from dataclasses import dataclass, field, asdict
import json, pathlib

@dataclass
class S:
    topic: str
    plan: str = ""
    evidence: list = field(default_factory=list)
    draft: str = ""
    feedback: str = ""
    passed: bool = False
    revisions: int = 0
    node: str = "plan"

NODES = {"plan": plan, "research": research, "write": write,
         "evaluate": evaluate, "revise": revise, "human": human_review}

def route(s: S) -> str:
    if s.node == "plan": return "research"
    if s.node == "research": return "write"
    if s.node in ("write", "revise"): return "evaluate"
    if s.node == "evaluate":
        if s.passed: return "human"
        return "revise" if s.revisions < 2 else "human"   # hard cap lives here
    return "end"

def run(s: S, ckpt: pathlib.Path):
    while s.node != "end":
        NODES[s.node](s)                                 # node reads/writes state
        if s.node == "human" and not s.passed:
            ckpt.write_text(json.dumps(asdict(s))); return   # pause for a person
        s.node = route(s)
        ckpt.write_text(json.dumps(asdict(s)))           # checkpoint every step
```

Frameworks that do this for you: LangGraph (Python/JS: StateGraph, conditional edges,
checkpointers, interrupts for human-in-the-loop). Use one if the project already does;
otherwise the 40-line version above is often enough.

## Knowledge graphs (the other use of "graph")

Store relationships, not just documents: queue -> chose Postgres -> replaced Redis design
-> because of outage X. Worth it only when the answer depends on following links. If the
answer sits in one document, plain search is enough. Watch the error chain: 85%-accurate
links over 5 hops are only right about 44% of the time (0.85^5), so validate the edges.
## Where it fits in Nymrax

- **Router and approvals:** the router, the work queue and the approval queue already form a
  small graph with a human node. Keep "approved", "sent" and "posted" as state fields so
  nothing goes out twice.
- **Content pipeline:** draft -> review -> you approve -> publish to each platform. Give every
  platform its own node and its own `posted_<platform>` flag.
- **Troubleshooting assistants:** symptom -> gather facts -> hypotheses -> checks the software
  can run itself -> checks for a person (human node) -> result. State holds what was already
  checked so nobody repeats a step.
- Design traps: a missing state field loses information; a wrong edge makes the workflow
  reliably do the wrong thing every time. Review the graph, not just the prompts.
