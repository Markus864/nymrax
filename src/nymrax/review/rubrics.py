"""What a reviewer checks, per kind of content. Override any of these under ``review.rubrics`` in config."""
from __future__ import annotations

from .. import config

DEFAULT_RUBRICS: dict[str, str] = {
    "post": ("A public post (social network, blog, newsletter) that goes out under the owner's name. Check every "
             "stated fact, number, name, date, product claim and news item; nothing may overstate what something "
             "can do or what a source said. No private details, keys or personal data. Spelling, grammar and tone "
             "must fit the house rules. Flag anything legally risky (endorsements, medical or financial advice, "
             "copied material, accusations). Jokes and opinions are fine; only check what is stated as fact."),
    "reply": ("A reply to a comment or message, posted under the owner's name. It must answer what was asked, "
              "promise nothing the owner has not agreed to, add no private details, and stay civil. Check any fact "
              "it states. Do not flag casual wording."),
    "script": ("A script for a video or audio piece. Check every claim, step, number and name in it; steps must be in "
               "a sensible and safe order; anything said as fact must be true. Check that it reads aloud in the "
               "time the piece allows and that no line contradicts another."),
    "email": ("An email or direct message to a real person. Check the facts, dates, amounts and names; it must not "
              "commit the owner to anything unplanned, reveal private or internal information, include secrets, or "
              "sound hostile by accident. Check the greeting and sign-off, and that it is going to the right kind of "
              "recipient."),
}

DEFAULT_PICTURE_RUBRICS: dict[str, str] = {
    "images": ("These are the finished images of a post (a single picture or carousel slides). Check like an editor: "
               "every word readable, nothing cut off or overlapping, no typos or garbled letters, numbers and page "
               "order right, drawings and diagrams matching what the text says, nothing private visible (faces of "
               "bystanders, addresses, screens with data, keys)."),
    "frames": ("These are frames sampled in order from a video, plus its cover if given. Many pictures may be "
               "AI-made. Check like someone who knows the real thing: objects must be physically possible (hands "
               "with five fingers, parts that connect, nothing passing through solid objects), text readable and "
               "spelled right, labels not garbled, and the picture must match what the script says at that point. "
               "Ignore normal style choices and motion blur."),
}


def normalize(kind: str) -> str:
    """Map a free-form kind ('x post', 'threads reply to a comment', 'send_message') to a rubric key."""
    k = (kind or "").lower()
    if any(w in k for w in ("reply", "comment", "respon")):
        return "reply"
    if any(w in k for w in ("script", "video", "short", "narration", "voiceover")):
        return "script"
    if any(w in k for w in ("email", "e-mail", "mail", "dm", "direct message", "message")):
        return "email"
    return "post"


def rubric_for(kind: str) -> str:
    custom = config.load().get("review.rubrics") or {}
    for key in ((kind or "").strip().lower(), normalize(kind)):
        if isinstance(custom, dict) and str(custom.get(key) or "").strip():
            return str(custom[key]).strip()
    return DEFAULT_RUBRICS[normalize(kind)]


def picture_rubric(kind: str) -> str:
    custom = config.load().get("review.picture_rubrics") or {}
    key = "frames" if "frame" in (kind or "").lower() or "video" in (kind or "").lower() else "images"
    if isinstance(custom, dict) and str(custom.get(key) or "").strip():
        return str(custom[key]).strip()
    return DEFAULT_PICTURE_RUBRICS[key]
