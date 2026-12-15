"""Social scheduling layer: post queue, slot book, due-slot publisher, stats, learned voice, replies.

Everything outward still goes through the approval gate (``nymrax.approvals``). Nothing in this
package posts by itself. Job kinds are registered in :mod:`nymrax.social.jobs`.

Modules
* ``post_queue``      pre-written, pre-reviewed posts per platform
* ``slot_book``       collision-free posting times and a resource lock
* ``publisher``       claims due slots and files each post for approval; multi-platform repost state
* ``stats``           daily per-platform stats into SQLite and a vault note
* ``voice_learning``  signals (what did well) and the nightly learned-voice note
* ``replies``         per-comment reply drafts, reviewed and filed for approval
* ``jobs``            the scheduler job kinds
"""
