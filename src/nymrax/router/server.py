"""HTTP server: API for apps and surfaces, plus the dashboard.

Start it with ``nymrax serve``. It also starts the background services you
turned on: the job scheduler, the Slack listener, camera watching and the
voice loop. Every API route except ``/health`` needs a bearer token
(``nymrax setup`` creates both):

* ``NYMRAX_API_TOKEN``   a client of your assistant (n8n, a phone app, a script). It may
  ask, read status and file approval requests. The server gives it surface ``api``, which
  is NOT trusted: it cannot approve, start coding agents or billed sessions, add jobs or
  run tools that change things.
* ``NYMRAX_OWNER_TOKEN`` you. The dashboard asks for this one. The server gives it surface
  ``dashboard`` (trusted). Keep it out of n8n, apps and anything that forwards traffic.

The surface is decided here from the token, never from the request body. With neither token
set, only direct loopback calls are accepted and they count as ``api`` (read/ask only).

Routes
------
GET  /health                         liveness, no auth
POST /ask            {text, surface?, session?}  -> router answer
GET  /status                         model, spend, departments, integrations
GET  /approvals                      pending + recent
POST /approvals/<id>/approve|reject  {reason?}
GET  /work                           jobs
POST /work           {dept, goal, tier?, schedule?, title?}
POST /avatar/start   POST /avatar/stop {session_id}   GET /avatar/sessions
POST /vision/ask     multipart {image, question}  -> {answer}  (glasses / phone camera)
GET  /dashboard/                     the web dashboard
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import threading
from dataclasses import dataclass
from importlib import resources
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from flask import Flask, Response, g, jsonify, request

from .. import __version__, config
from ..approvals import gate, queue
from ..cost import guard
from ..departments import all_departments
from ..integrations import base as integrations
from ..work import dispatcher
from ..work import queue as work_queue
from . import core

log = logging.getLogger("nymrax.server")


@dataclass(frozen=True)
class Principal:
    """Who is calling, as decided by the server from the credential (never from the request)."""
    name: str       # "owner", or "api:<8 hex of the token's hash>" so each token has its own sessions
    surface: str    # the router surface this caller gets
    owner: bool


_LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_QUEUE_ID = re.compile(r"^apv-[A-Za-z0-9-]{1,64}$")


def _bearer() -> str:
    return request.headers.get("Authorization", "").removeprefix("Bearer ").strip()


def _match(sent: str, token: str) -> bool:
    # An unset token must never match a missing header (compare_digest("", "") is True).
    return bool(sent) and bool(token) and hmac.compare_digest(sent.encode(), token.encode())


def _principal() -> Optional[Principal]:
    api, owner = config.secret("NYMRAX_API_TOKEN"), config.secret("NYMRAX_OWNER_TOKEN")
    if api and owner and hmac.compare_digest(api.encode(), owner.encode()):
        log.error("NYMRAX_API_TOKEN and NYMRAX_OWNER_TOKEN are the same value; refusing every call.")
        return None
    sent = _bearer()
    if _match(sent, owner):
        return Principal("owner", "dashboard", True)
    if _match(sent, api):
        return Principal("api:" + hashlib.sha256(api.encode()).hexdigest()[:8], "api", False)
    if not api and not owner:
        # No token set: only direct local callers, and they are NOT the owner. A reverse proxy on
        # this machine makes every remote caller look local, so anything forwarded is refused; and a
        # web page using DNS rebinding arrives here too, so the Host header must be a loopback name.
        forwarded = request.headers.get("X-Forwarded-For") or request.headers.get("Forwarded")
        host = urlparse("//" + request.host).hostname or ""
        if request.remote_addr in {"127.0.0.1", "::1"} and not forwarded and host in _LOOPBACK:
            return Principal("api:local", "api", False)
    return None


def current_principal() -> Principal:
    p = getattr(g, "principal", None)
    if p is None:  # only reachable if a route skipped the guard
        raise PermissionError("not authenticated")
    return p


def _authorized() -> bool:
    p = _principal()
    g.principal = p
    return p is not None


def _owner_only() -> Optional[Any]:
    """A 403 response unless the caller holds the owner token."""
    if not current_principal().owner:
        return jsonify({"error": "this needs the owner token (NYMRAX_OWNER_TOKEN)"}), 403
    return None


def json_body() -> Optional[dict[str, Any]]:
    """The request's JSON object, or None when the body is not one (callers answer 400)."""
    body = request.get_json(force=True, silent=True)
    if body is None and not request.get_data():
        return {}
    return body if isinstance(body, dict) else None


def _bad_body() -> Any:
    return jsonify({"error": "send a JSON object as the request body"}), 400


def create_app() -> Flask:
    app = Flask("nymrax")

    @app.before_request
    def _guard() -> Any:
        open_paths = ("/health", "/dashboard")
        if request.path.startswith(open_paths):
            return None
        # Refuse calls from other websites open in your browser (cross-site requests).
        origin = request.headers.get("Origin")
        if origin and urlparse(origin).netloc != request.host:
            return jsonify({"error": "cross-origin requests are not allowed"}), 403
        if (request.method == "POST" and request.content_length
                and request.mimetype not in {"application/json", "multipart/form-data"}):
            return jsonify({"error": "send JSON (Content-Type: application/json)"}), 415
        if not _authorized():
            return jsonify({"error": "unauthorized"}), 401
        return None

    @app.get("/health")
    def health() -> Any:
        s = config.load()
        return jsonify({"ok": True, "version": __version__, "demo": s.demo,
                        "model": f"{s.get('model.provider')}/{s.get('model.name')}"})

    @app.post("/ask")
    def ask() -> Any:
        body = json_body()
        if body is None:
            return _bad_body()
        text = str(body.get("text", "")).strip()
        if not text:
            return jsonify({"error": "text is required"}), 400
        who = current_principal()
        # The surface comes from the credential. A "surface" in the body is ignored on purpose.
        return jsonify(core.handle(text, surface=who.surface, user=who.name,
                                   session=str(body.get("session", ""))[:128]))

    @app.get("/status")
    def status() -> Any:
        s = config.load()
        integ = []
        for info in integrations.all_integrations():
            on = s.demo or integrations.enabled(info.name)
            integ.append({"name": info.name, "label": info.label, "category": info.category, "enabled": on})
        return jsonify({
            "version": __version__, "demo": s.demo, "assistant": s.get("assistant_name"),
            "role": "owner" if current_principal().owner else "api",
            "model": {"provider": s.get("model.provider"), "name": s.get("model.name")},
            "spend": guard.status(),
            "departments": [{"key": d.key, "label": d.label, "tier": d.tier} for d in all_departments().values()],
            "integrations": integ,
            "pending_approvals": len(queue.list_pending()),
        })

    @app.get("/approvals")
    def approvals() -> Any:
        def view(r: Any) -> dict[str, Any]:
            d = r.to_dict()
            d["has_action"] = bool(r.payload.get("gate"))
            d["executed"] = bool(queue.exec_state(r.queue_id, r).get("executed"))
            if not current_principal().owner:  # the exact text and arguments are for the owner
                d = {k: d[k] for k in ("queue_id", "action_kind", "summary", "requested_by", "status",
                                       "created_at", "has_action", "executed", "attempts") if k in d}
            return d
        return jsonify({"pending": [view(r) for r in queue.list_pending()],
                        "recent": [view(r) for r in queue.list_recent(20)]})

    @app.post("/approvals/<queue_id>/<verb>")
    def decide(queue_id: str, verb: str) -> Any:
        # Whoever holds only the API token may file and ask; deciding is the owner's alone.
        refused = _owner_only()
        if refused:
            return refused
        body = json_body()
        if body is None:
            return _bad_body()
        # Strict shape: a decision is an id, a verb and an optional text reason. Nothing else.
        if verb not in {"approve", "reject"} or not _QUEUE_ID.match(queue_id):
            return jsonify({"error": "verb must be approve or reject, on a request id like apv-123-abcd"}), 400
        if set(body) - {"reason"} or not isinstance(body.get("reason", ""), str):
            return jsonify({"error": "the only field allowed is reason (text)"}), 400
        reason = body.get("reason", "")[:500]
        try:
            if verb == "approve":
                rec = queue.approve(queue_id, by="owner", via="dashboard", reason=reason)
                return jsonify({"record": rec.to_dict(), "execution": gate.execute_approved(queue_id)})
            if verb == "reject":
                return jsonify({"record": queue.reject(queue_id, by="owner", via="dashboard",
                                                       reason=reason).to_dict()})
        except (KeyError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"error": "verb must be approve or reject"}), 400

    @app.get("/work")
    def work_list() -> Any:
        return jsonify({"items": work_queue.list_items(limit=200)})

    @app.post("/work")
    def work_add() -> Any:
        refused = _owner_only()  # a job can carry a tier and a schedule: the owner's call
        if refused:
            return refused
        b = json_body()
        if b is None:
            return _bad_body()
        if b.get("dept") not in all_departments() or not b.get("goal"):
            return jsonify({"error": "dept (a known department) and goal are required"}), 400
        try:
            item_id = work_queue.enqueue(dept=b["dept"], goal=b["goal"], title=b.get("title", ""),
                                         tier=b.get("tier", "readonly"),
                                         trigger_kind="scheduled" if b.get("schedule") else "manual",
                                         schedule=b.get("schedule"), requested_by="dashboard")
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"id": item_id})

    _avatar_routes(app)

    @app.get("/dashboard/")
    @app.get("/dashboard")
    def dashboard() -> Response:
        html = resources.files("nymrax.dashboard").joinpath("index.html").read_text(encoding="utf-8")
        return Response(html, mimetype="text/html")

    from . import vision_api

    vision_api.register(app)
    from . import openai_compat
    openai_compat.register(app)
    from . import review_api
    review_api.register(app)
    return app


def _avatar_routes(app: Flask) -> None:
    @app.post("/avatar/start")
    def avatar_start() -> Any:
        refused = _owner_only()  # starts a billed session
        if refused:
            return refused
        if not (config.load().demo or integrations.enabled("avatar")):
            return jsonify({"error": "the avatar integration is off"}), 400
        from ..integrations import avatar

        return jsonify(avatar.start_avatar_session())

    @app.post("/avatar/stop")
    def avatar_stop() -> Any:
        refused = _owner_only()
        if refused:
            return refused
        from ..integrations import avatar

        b = json_body()
        if b is None:
            return _bad_body()
        return jsonify(avatar.stop_avatar_session(str(b.get("session_id", ""))))

    @app.get("/avatar/sessions")
    def avatar_sessions() -> Any:
        refused = _owner_only()
        if refused:
            return refused
        from ..integrations import avatar

        return jsonify(avatar.active_sessions())


def _background(name: str, target: Callable[[], Any]) -> None:
    def run() -> None:
        try:
            target()
        except Exception as exc:
            log.error("%s stopped: %s: %s", name, exc.__class__.__name__, exc)

    threading.Thread(target=run, name=f"nymrax-{name}", daemon=True).start()


def start_services() -> list[str]:
    """Start the scheduler and every enabled always-on integration."""
    s = config.load()
    started = ["scheduler"]
    dispatcher.seed_defaults()
    dispatcher.start_background()
    if s.demo:
        return started
    services = {
        "slack": ("slack", "run_listener"),
        "cameras": ("cameras", "run_camera_watch"),
        "voice": ("voice", "run_voice_loop"),
    }
    for integ, (module, func) in services.items():
        cfg = s.integration(integ)
        if cfg.get("enabled") and cfg.get("run_with_server", integ == "slack"):
            mod = __import__(f"nymrax.integrations.{module}", fromlist=[func])
            _background(integ, getattr(mod, func))
            started.append(integ)
    return started


def serve(host: str | None = None, port: int | None = None) -> None:
    from waitress import serve as waitress_serve

    s = config.load()
    host = host or s.get("server.host", "127.0.0.1")
    port = int(port or s.get("server.port", 9101))
    api, owner = config.secret("NYMRAX_API_TOKEN"), config.secret("NYMRAX_OWNER_TOKEN")
    if host not in {"127.0.0.1", "localhost", "::1"} and not (api or owner):
        raise SystemExit(f"Refusing to listen on {host} without NYMRAX_API_TOKEN / NYMRAX_OWNER_TOKEN. "
                         "Run `nymrax setup` (it creates both) or add them to your .env.")
    if api and owner and api == owner:
        raise SystemExit("NYMRAX_API_TOKEN and NYMRAX_OWNER_TOKEN must be different values: the API token "
                         "is for clients (n8n, apps) and must never be able to approve anything.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    started = start_services()
    log.info("Nymrax %s on http://%s:%s (dashboard: /dashboard/) services: %s", __version__, host, port,
             ", ".join(started))
    waitress_serve(create_app(), host=host, port=port, threads=8)
