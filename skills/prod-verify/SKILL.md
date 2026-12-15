---
name: prod-verify
description: Verify a change through its real entry point before you say it works or take any outward action - read the actual files, confirm the symbols and settings the change depends on exist, run a read-only dry run first, then run the real thing and check the observable result. Use before restarting a service, committing, seeding data, or firing anything with a side effect (a message, a post, a payment, an email), and whenever a handoff note claims "it works" or "it's a no-op".
---

# Prod-verify (no false positives)

A passing test of a copy is not proof that the real thing works. Never report "done" or "works"
until you have seen it work through the same door a real user or job uses. Never trust a handoff
note's "it works" or "it's harmless": notes go stale. Read the current code.

## Steps

1. **Read before acting.** Open the actual files on disk. Confirm that every function, setting,
   table and file the new code relies on exists with the signature you think it has.
2. **Import or load it the way production does.** Use the same interpreter, virtual environment,
   config folder and working directory the service uses, not a random shell session.
   ```
   <production python> -c "import <the_module>; print('OK')"
   ```
3. **Predict side effects read-only first.** If the entry point can send a message, write state,
   spend money or call an API, first run the read-only function it wraps (list what it would
   touch, or run with a dry-run flag) and look at the result. Only run the side-effecting entry
   point once you are sure it will not misfire.
4. **Then run the real entry point** and confirm the observable outcome: the row exists, the file
   was written, `/health` answers, the message arrived in the test channel. A synthetic instance
   built in your own shell does not count.
5. **Say exactly what you checked.** "Ran the real job once against the test account; it created
   one draft and sent nothing" is a report. "Should work" is not.

If a read-only prediction shows something unexpected, stop and tell the owner before anything
fires.

## Common traps

- Checking a different copy of the code than the one that runs (an old install, another folder).
- Code that is only loaded at start: a restart is needed before your change is live.
- A dry run that skips the one branch you changed.
- Declaring success from "no error" when nothing was actually written.
