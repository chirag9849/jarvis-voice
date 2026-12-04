"""The Suite: one installer and one app window for Jarvis, Second Brain and the agents.

This is public code. The same files serve a friend with a PIN (friend mode) and anyone else (open mode). The mode is
chosen by two files next to this one: activation_public.json and invite.json. With both, friend mode. With neither,
open mode. With only one of them the Suite refuses to run, so a half-copied pack never turns the PIN check off.

All the logic lives here in plain Python (standard library only), so it can be tested without Windows. The
PowerShell files only draw windows and call `python -m suite ...`.
"""

__version__ = "1.0"
