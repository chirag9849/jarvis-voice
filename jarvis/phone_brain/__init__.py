"""Share a link, a PDF, a photo or text from his phone to the Jarvis Telegram bot: it is filed
in Second Brain (2026-12-25, from the tested prototype "phone-to-brain").

- classify: something to keep, an order, or unclear (ask with buttons).
- bot + inbox: Jarvis's side, standard library only; jarvis.telegram_link talks to it.
- worker (+ save, links): a separate process run by Second Brain's own Python, so pages and
  files from outside are never opened inside Jarvis, and the note is written by Second
  Brain's own code. It gets no bot token and has no way to give Jarvis an order.

No Second Brain on this PC, or `[telegram_link] second_brain = false`: off, silently.
"""
