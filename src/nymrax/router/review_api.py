"""HTTP endpoint for the independent reviewer, so other tools (an n8n flow, a script) can ask it.

Wire it into the server with one line in ``create_app``::

    from . import review_api
    review_api.register(app)

Routes (owner token only; the server's before_request guard applies first)
-------------------------------------------------------------------------
POST /tech_review          JSON {kind, text, link?, sources?, limits?, label?, fix?}
    -> {verdict, notes, text, fixed, issues, reviewer, unreviewed, seconds}
       ``fixed`` is true when the text was rewritten. ``fix: false`` reports without rewriting.
       When no reviewer is available the answer is verdict HOLD with unreviewed true: treat it as "do not post".
GET  /tech_review/health   which reviewers are up, and why the others are down

There is deliberately no endpoint that reads files from disk.
"""
from __future__ import annotations

from typing import Any

from flask import Flask, jsonify, request

from ..review import health, reviewers, tech_review

MAX_TEXT = 60000


def register(app: Flask) -> None:
    from .server import current_principal

    @app.post("/tech_review")
    def tech_review_route() -> Any:
        if not current_principal().owner:
            return jsonify({"error": "owner token required"}), 403
        body = request.get_json(silent=True) or {}
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            return jsonify({"error": "text is required"}), 400
        if len(text) > MAX_TEXT:
            return jsonify({"error": f"text is over {MAX_TEXT} characters"}), 413
        fix = body.get("fix")
        res = tech_review.review(
            text, kind=str(body.get("kind") or "post")[:60], fix=None if fix is None else bool(fix),
            link=str(body.get("link") or "")[:500], sources=str(body.get("sources") or "")[:20000],
            limits=str(body.get("limits") or "")[:500], label=str(body.get("label") or "")[:120])
        out = res.to_dict()
        out["fixed"] = res.verdict == "FIXED"
        return jsonify(out)

    @app.get("/tech_review/health")
    def tech_review_health() -> Any:
        if not current_principal().owner:
            return jsonify({"error": "owner token required"}), 403
        state = health.entries()
        return jsonify({"enabled": tech_review.enabled(), "mode": "report_only" if tech_review.report_only() else "fix",
                        "reviewers": [{"key": r.key, "up": not health.is_down(r.key),
                                       "why": state.get(r.key, {}).get("why", ""),
                                       "down_until": health.down_until(r.key) or None}
                                      for r in reviewers.build_chain("text")],
                        "picture_reviewers": [r.key for r in reviewers.build_chain("picture")]})
