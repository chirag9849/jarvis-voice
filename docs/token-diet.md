# Token diet: why the orchestrator chat burns so many tokens (14 Dec 2026)

Measured on this cloud chat's own transcripts (session cadd16b0, 2 to 13 Dec 2026), main chat plus 292 helpers.
Prices: Relay's table (`relay/turn_cost.py`). API-equivalent cost, not what his plan bills.

## What was measured

| Part | Calls | Input-side tokens | Mean context per call |
|---|---|---|---|
| Main chat | 4,474 | 1.24 billion | 277,000 |
| Helpers (292) | 20,768 | 4.36 billion | 210,000 |

- Main chat: 107 compactions, each at about 370,000 tokens; the context after a compaction never fell below 150,000.
- A general-purpose helper starts at 130,500 tokens before it does anything; an Explore helper (no CLAUDE.md) at 65,800.
- Helper calls by model: Opus 14,946, Fable 1,690, Sonnet 4,097, Haiku 35.
- Cost: about US$2,770 in 11 days; helpers about US$2,100 (76%). Cache writes 46%, cache reads 36%, output 18%.

## The causes, largest first

1. **No settings apply to this chat.** A multi-repo cloud chat starts in /home/user, which has no
   `.claude/settings.json`. So the Sonnet helper setting, the compaction window and Relay's cloud hooks
   (helpers to Sonnet unless "OPUS NEEDED") never load, and helpers inherit Opus or Fable.
   Helpers on Sonnet alone would cut about a third of the cost.
2. **Eleven CLAUDE.md files ride in every call.** About 235 KB, roughly 65,000 tokens, in each main call and each
   general-purpose helper call (the 64,700-token gap between the two helper kinds). That is about 27% of all tokens.
   Most of it is history ("on 22 Nov at 12:58 ...") that belongs in docs read on demand.
3. **The notes ritual.** 1,299 of the 4,474 main calls touch the notes files (OPEN_ITEMS, JARVIS_RULES, PROGRESS,
   Relay LOG and RULES, SUBAGENTS_RULES); they carry 29% of the main chat's tokens. The same event is written
   in up to six places, each a separate call that re-reads 200,000+ tokens.
4. **Helpers are long and broad.** Median 57 calls each; read-only work rarely uses the half-size Explore helper.
5. **The notes files grew without a cleanse.** JARVIS_RULES 521 KB, OPEN_ITEMS 333 KB, Relay LOG 323 KB,
   SUBAGENTS_RULES 276 KB, Relay RULES 241 KB, PROGRESS 202 KB. Rules that say "read X before any work" invite
   whole-file reads.

## The fix

1. Cloud settings for the multi-repo chat: the environment's setup script writes `/home/user/.claude/settings.json`
   (Sonnet helpers, compaction window, Relay's cloud hooks).
2. Every CLAUDE.md becomes an index of at most 6 KB: what the repo is, the few rules that apply everywhere, and one
   line per area pointing to `.claude/rules/<area>.md`. Each area file carries `paths:` so Claude Code loads it only
   when a file in that area is touched. Nothing is deleted: detail moves word for word.
3. Rule books get the same shape: an index of rule numbers with one line each, full text by topic, prompt log
   archived weekly (`tools/rulebook_archive.py`).
4. One call per prompt for notes: one script appends the prompt-log line, the progress line and the open-items entry,
   checks them, commits and pushes.
5. Helpers: Explore for anything read-only, a narrow brief, Sonnet unless the work needs more.
6. A weekly cleanse (`notes_hygiene`): size budget per file, duplicates across files, stale entries, the index
   rebuilt, and proposed moves; a shrink goes through the archive move or the owner's guard words.

Status: diagnosis done 14 Dec; items 2 and 3 wait on the owner's guard words for each notes file.
