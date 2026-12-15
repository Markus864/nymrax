"""HTTP server: API for apps and surfaces, plus the dashboard.

Start it with ``nymrax serve``. It also starts the background services you
turned on: the job scheduler, the Slack listener, camera watching and the
voice loop. Every API route except ``/health`` needs
``Authorization: Bearer <NYMRAX_API_TOKEN>`` (``nymrax setup`` creates one).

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

import hmac
import logging
import threading
from importlib import resources
from typing import Any, Callable
from urllib.parse import urlparse

from flask import Flask, Response, jsonify, request

from .. import __version__, config
from ..approvals import gate, queue
from ..cost import guard
from ..departments import all_departments
from ..integrations import base as integrations
from ..work import dispatcher
from ..work import queue as work_queue
from . import core

log = logging.getLogger("nymrax.server")


def _authorized() -> bool:
    token = config.secret("NYMRAX_API_TOKEN")
    if not token:
        # No token set: only direct local callers. A reverse proxy on this machine makes every
        # remote caller look local, so anything forwarded is refused until a token is set.
        forwarded = request.headers.get("X-Forwarded-For") or request.headers.get("Forwarded")
        return request.remote_addr in {"127.0.0.1", "::1"} and not forwarded
    sent = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    return hmac.compare_digest(sent, token)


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
        body = request.get_json(force=True, silent=True) or {}
        text = str(body.get("text", "")).strip()
        if not text:
            return jsonify({"error": "text is required"}), 400
        return jsonify(core.handle(text, surface=str(body.get("surface", "api")),
                                   session=str(body.get("session", ""))))

    @app.get("/status")
    def status() -> Any:
        s = config.load()
        integ = []
        for info in integrations.all_integrations():
            on = s.demo or integrations.enabled(info.name)
            integ.append({"name": info.name, "label": info.label, "category": info.category, "enabled": on})
        return jsonify({
            "version": __version__, "demo": s.demo, "assistant": s.get("assistant_name"),
            "model": {"provider": s.get("model.provider"), "name": s.get("model.name")},
            "spend": guard.status(),
            "departments": [{"key": d.key, "label": d.label, "tier": d.tier} for d in all_departments().values()],
            "integrations": integ,
            "pending_approvals": len(queue.list_pending()),
        })

    @app.get("/approvals")
    def approvals() -> Any:
        return jsonify({"pending": [r.to_dict() for r in queue.list_pending()],
                        "recent": [r.to_dict() for r in queue.list_recent(20)]})

    @app.post("/approvals/<queue_id>/<verb>")
    def decide(queue_id: str, verb: str) -> Any:
        body = request.get_json(force=True, silent=True) or {}
        try:
            if verb == "approve":
                rec = queue.approve(queue_id, via="dashboard", reason=body.get("reason", ""))
                return jsonify({"record": rec.to_dict(), "execution": gate.execute_approved(queue_id)})
            if verb == "reject":
                return jsonify({"record": queue.reject(queue_id, via="dashboard",
                                                       reason=body.get("reason", "")).to_dict()})
        except (KeyError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"error": "verb must be approve or reject"}), 400

    @app.get("/work")
    def work_list() -> Any:
        return jsonify({"items": work_queue.list_items(limit=200)})

    @app.post("/work")
    def work_add() -> Any:
        b = request.get_json(force=True, silent=True) or {}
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
    return app


def _avatar_routes(app: Flask) -> None:
    @app.post("/avatar/start")
    def avatar_start() -> Any:
        if not (config.load().demo or integrations.enabled("avatar")):
            return jsonify({"error": "the avatar integration is off"}), 400
        from ..integrations import avatar

        return jsonify(avatar.start_avatar_session())

    @app.post("/avatar/stop")
    def avatar_stop() -> Any:
        from ..integrations import avatar

        b = request.get_json(force=True, silent=True) or {}
        return jsonify(avatar.stop_avatar_session(str(b.get("session_id", ""))))

    @app.get("/avatar/sessions")
    def avatar_sessions() -> Any:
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
    if host not in {"127.0.0.1", "localhost", "::1"} and not config.secret("NYMRAX_API_TOKEN"):
        raise SystemExit(f"Refusing to listen on {host} without NYMRAX_API_TOKEN. "
                         "Run `nymrax setup` (it creates one) or add it to your .env.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    started = start_services()
    log.info("Nymrax %s on http://%s:%s (dashboard: /dashboard/) services: %s", __version__, host, port,
             ", ".join(started))
    waitress_serve(create_app(), host=host, port=port, threads=8)
