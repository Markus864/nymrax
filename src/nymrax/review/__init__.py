"""Independent review of outward content before it can be approved.

``review(text, kind=...)`` for words, :mod:`nymrax.review.pictures` for images and video. The scheduler job
lives in ``nymrax.review.jobs`` (import it where you start the scheduler; it is not imported here).
"""
from .tech_review import Review, review

__all__ = ["Review", "review"]
