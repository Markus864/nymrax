# Contributing

Thanks for helping. Small, focused pull requests are easiest to review.

1. Fork, then `pip install -e ".[dev]"`.
2. Make your change. New services follow [docs/extending.md](docs/extending.md): one file in
   `src/nymrax/integrations/`, demo mode, outward actions gated, a test and a docs page.
3. `pytest -q` and `ruff check src tests` pass.
4. Run `python scripts/generate_examples.py` if you changed an integration's secrets or settings.
5. Open the pull request with what it does and how you checked it.

Rules for anything merged here:

- No personal data, real account ids, keys, hostnames or IP addresses in code, tests or docs.
- Official APIs only for social platforms.
- No auto-approve paths around the approval gate.
- Tests make no network calls.

By contributing you agree your work is licensed under Apache-2.0.
