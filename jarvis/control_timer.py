"""Control mode: which timers does he mean, and on which day does a reminder ring? (2026-12-22, attack 7)

"Cancel the pasta timer" and Claude cancelled all, the medicine with it. "Remind me tomorrow at 9" and it rang
tonight. So both are read from his words here, in code. What his words don't settle is one question; what is
cancelled is named in the box and can be put back. Pure: no Windows, no clock of its own."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from . import control_said as cs
from .control_number import _found
from .control_words import roman

MOST_DAYS = 366

# ---- the day

_WEEK = {**{n: i for i, n in enumerate(cs._DAYS)},
         **{w: i for i, names in enumerate((r"somv\w+|somw\w+|somav\w+", r"mangal ?[vw]\w+|mangalav\w+", r"budh ?[vw]\w+|budhav\w+",
                                            r"guru ?[vw]\w+|guruv\w+|brihaspat\w+|veervar|virvar", r"shukra ?[vw]\w+|shukr[vw]\w+|juma",
                                            r"shani ?[vw]\w+", r"ravi ?[vw]\w+|it[vw]a+r")) for w in (names,)}}
_NEAR = ((2, r"day after tomorrow|par+so\w*"), (1, r"tomorrow|tomorow|tmrw|tmr|kal"), (0, r"today|tonight|aaj|this (?:morning|afternoon|evening)"))
_MON = "|".join(f"{m[:3]}(?:{m[3:]})?" if m != "may" else m for m in "january february march april may june july august september october november december".split())
_ANY = re.compile("|".join([*(rf"(?P<n{n}>\b(?:{p})\b)" for n, p in _NEAR),
                            *(rf"(?P<w{i}>\b(?:{p})\b)" for i, p in enumerate(
                                "|".join(k for k, v in _WEEK.items() if v == d) for d in range(7))),
                            rf"(?P<md>\b(?P<mdd>\d{{1,2}})(?:th)?(?: of)? (?P<mdm>{_MON})\b)",
                            rf"(?P<mm>\b(?P<mmm>{_MON}) (?:the )?(?P<mmd>\d{{1,2}})(?:th)?\b(?! ?(?:baje|o ?clock|[ap]m)))",
                            r"(?P<th>\b(?:on |for )?the (?P<thd>\d{1,2})th\b|\b(?P<tkd>\d{1,2})(?:th)? tari\w+)",
                            r"(?P<in>\b(?:in |after )?(?P<ind>\d{1,3}) (?:days?|din|(?P<inw>weeks?|haft\w+))(?: baad| mein| me| from now)?\b)",
                            r"(?P<wk>\bnext week\b|\bagl[ei] haft\w+|\bin a week\b|\b1 haft\w+ (?:baad|mein|me)\b|\ba week from now\b)",
                            r"(?P<vague>\bnext month\b|\bweekend\b|\bend of (?:the |this )?(?:week|month|year)\b|\b(?:in|after) a (?:couple of|few) (?:days|weeks)\b|\bagl[ei] mahin\w+|\bnext year\b)"]))
REPEATS = re.compile(r"\b(?:every ?(?:day|night|morning|evening|week|month|hour|\d+|" + "|".join(cs._DAYS) + r")|daily|weekly|monthly|roz\w*|har (?:din|roz|raat|subah|sham|shaam|hafte|\w+var))\b")
_NIGHT = re.compile(r"\b(?:tonight|night|raa?t)\b")


def _line(words: str) -> str:
    """His words with every number in digits and "5th" kept as such."""
    s = re.sub(r"\b(twenty|thirty)?[ -]?(" + "|".join(cs._ORDINAL) + r")\b", lambda m: "" .join(
        [" ", str(cs._ORDINAL[m[2]] + ({"twenty": 20, "thirty": 30}[m[1]] if m[1] else 0)), "th"]), roman(words).lower().replace(chr(0x2019), "'"))
    s = re.sub(r"(\d)(?:st|nd|rd)\b", r"\1th", s)
    out = []
    for piece in re.split(r"(\b\d+th\b|'s\b)", s):
        if re.fullmatch(r"\d+th|'s", piece):
            out.append(piece)
            continue
        got, rest = _found(piece)
        nums = iter(got)
        out.append(" ".join(f"{next(nums)[0]:g}" if t == "#" else t for t in rest))
    return re.sub(r" 's\b", "'s", " ".join(" ".join(out).split()))


def days(words: str, today: date, text: str = "") -> tuple[list[date], bool]:
    """(each day on which he may want it, is one of them too vague to tell). text: what the reminder says: a day in
    there ("pack for Monday", "tomorrow's meeting") is no day to ring."""
    # "On 31/12" lost its slash and rang today (2026-12-25).
    words = re.sub(r"\b([0-3]?\d)/(1[0-2]|0?[1-9])\b(?! ?(?:an?|of|hours?|min\w*)\b)",
                   lambda m: f"{m[1]} {cs._MONTHS[int(m[2]) - 1]}", str(words))
    line, inside, out, vague = _line(words), _line(text), [], False
    for m in _ANY.finditer(line):
        after, before = line[m.end():], line[:m.start()]
        if re.match(r"'s\b| (?:wal[aeio]|valo|val[aei])\b| (?:ka|ki|ke)\b(?! (?:liye|lie) (?:\w+ ){0,3}(?:remind\w*|alarm|yaa?d|laga\w*|set))", after) or \
                re.search(r"\b(?:not|nahi|nahin|about|regarding|than)(?: on)? $", before) or \
                re.search(r"\b(?:for|by|till|until|before)(?: the)? $", before) and re.search(rf"\b{re.escape(m[0])}\b", inside) and \
                not re.search(r"\b(?:remind\w*|alarm|timer|it|one|that) for $", before):
            continue
        kind = next(k for k in m.groupdict() if m[k] == m[0])
        if kind == "vague":
            vague = vague or m[0] not in inside
            continue
        if kind[0] == "n":
            d = today + timedelta(int(kind[1]))
        elif kind[0] == "w" and kind != "wk":
            ahead = (int(kind[1]) - today.weekday()) % 7
            d = today + timedelta(ahead or (0 if before.endswith("this ") else 7))
            if re.search(r"\bweek from (?:this |next )?$", before):
                d += timedelta(7)
        elif kind == "wk":
            if re.match(r" (?:on )?(?:%s)\b" % "|".join(_WEEK), after) or re.search(r"\b(?:%s) $" % "|".join(_WEEK), before):
                continue                         # "Monday next week"
            d = today + timedelta(7)
        elif kind == "in":
            d = today + timedelta(int(m["ind"]) * (7 if m["inw"] else 1))
        elif kind == "th":
            d = _next(today, int(m["thd"] or m["tkd"]))
        else:
            d = _next(today, int(m["mdd"] or m["mmd"]), cs._MONTHS.index((m["mdm"] or m["mmm"])[:3]) + 1)
        if d is None:
            vague = True
        elif d not in out:
            out.append(d)
    return out, vague


def _next(today: date, day: int, month: int = 0) -> date | None:
    """The next day of that number (in that month), today counted."""
    for k in range(0, 24):
        y, m = divmod(today.year * 12 + today.month - 1 + k, 12)
        if month and m + 1 != month:
            continue
        try:
            d = date(y, m + 1, day)
        except ValueError:
            continue
        if d >= today:
            return d
    return None


def due(words, at: str, now: datetime, text: str = "", day: str = "", then: date | None = None) -> tuple[datetime | None, str]:
    """(when it rings, a question). (None, "") = today, as the timers do it themselves. words: his hearings; day: the
    one Claude gave; then: the day of the reminder that this one takes the place of."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(at or ""))
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        return None, ""
    today, got, vague, seen = now.date(), [], False, ""
    for w in words:
        got, vague = days(w, today, text)
        seen = _line(w)
        if got or vague:
            break
    given = None
    try:
        given = date.fromisoformat(str(day or "").strip())
    except ValueError:
        pass
    if len(got) == 1:
        d = got[0]
    elif given is not None and (not got or given in got):
        d = given
    elif got or vague:
        return None, f"Which day: {' or '.join(day_text(x, today) for x in got)}?" if got else "Which day should I remind you?"
    elif then is not None and then > today:
        d = then
    else:
        return None, ""
    hour = int(m[1])
    if d == today:
        return None, ""
    if hour < 5 and any(_NIGHT.search(_line(w)) for w in words):
        d += timedelta(1)                        # "kal raat 1 baje": the night that begins on that day
    when = now.replace(year=d.year, month=d.month, day=d.day, hour=hour, minute=int(m[2]), second=0, microsecond=0)
    if when <= now:
        return None, f"{day_text(d, today)} at {_clock(when)} is over. When should I remind you?"
    if (d - today).days > MOST_DAYS:
        return None, "That is more than a year away. Which day should I remind you?"
    return when, ""


def _clock(t: datetime) -> str:
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'am' if t.hour < 12 else 'pm'}"


def day_text(d: date, today: date) -> str:
    named = f"{d:%a} {d.day} {d:%b}" + (f" {d.year}" if d.year != today.year and (d - today).days > 60 else "")
    return {0: "today", 1: f"tomorrow ({named})"}.get((d - today).days, named)


def when_text(t: datetime, today: date) -> str:
    return f"{day_text(t.date(), today)} at {_clock(t)}"


# ---- which ones to cancel. A record: {"id", "kind": "timer" or "reminder", "name", "text", "label", "words"}

_SOFT = frozenset("""the a an my me timer timers reminder reminders remind alarm alarms cancel stop delete remove kill clear drop off turn end of
for to in at on and or it that this one ones is are was set please jarvis now just band karo kar do de hata hatao wala wali wale vala vali vale ka ki ke ko
mera meri mere yaad yad dila dilana dilao laga lagao minute minutes min mins hour hours second seconds no not make done all every both hai aur ek baje
about from with call called named count down up get got its i you he she we have need want""".split())
_EACH = re.compile(r"\b(?:all|every\w*|each|both|sab\w*|saa?r[aei]|dono\w*|teeno\w*|everything|any|the rest|baa?ki\w*|timers|reminders|alarms|"
                   r"them|these|those|two|three|four|five|clear|reset)\b")
_TIMER = re.compile(r"\b(?:timers?|alarms?|countdown|stopwatch)\b")
_REMIND = re.compile(r"\b(?:remind\w*|yaa?d)\b")
_LATEST = re.compile(r"\b(?:it|that|this|no|nahi|nahin|na|arre?|actually|instead|sorry|wait|make|isko|usko|ise|use|last|latest|just now|abhi)\b")


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W_]+", _line(text)) if w not in _SOFT}


def _like(a: str, b: str) -> bool:
    return a == b or len(a) > 3 and len(b) > 3 and re.sub("(?:es|s|ing)$", "", a) == re.sub("(?:es|s|ing)$", "", b)


def _names(r: dict, said: set[str]) -> int:
    """How many of these words name this one?"""
    long = (r.get("seconds") or 0) / 60 or r.get("minutes") or 0
    own = _words(" ".join(str(r.get(k) or "") for k in ("name", "text", "label", "words"))) | {f"{long:g}", f"{long / 60:g}"} - {"0"}
    return sum(any(_like(w, o) for o in own) for w in said)


def _best(recs: list[dict], said: set[str]) -> list[dict]:
    n = [_names(r, said) for r in recs]
    return [r for r, k in zip(recs, n) if k and k == max(n)]


def takes_off(said) -> bool:
    """Does he order one off himself ("cancel that and set ten"), rather than a change of it ("ten more minutes")?"""
    return any(re.search(r"\b(?:cancel|stop|delete|remove|kill|clear|off|end|band|hata\w*)\b", _line(str(h)))
               for h in (said, getattr(said, "alt", "")) if h)


def repeat_stays(recs: list[dict], name: str, words) -> tuple[list[dict], bool]:
    """(the ones that repeat and stay whatever goes, did he say all). A daily one goes only when his own words name it,
    or say reminder and not all: "stop everything" and "stop the timer" ended it for good (review 2026-12-25)."""
    now = " . ".join(_line(w) for w in words if w)
    own, every = _words(now), bool(_EACH.search(now))
    if not REPEATS.search(now):              # "cancel everything for the day" names no daily one
        own -= {"day", "days"}
    return [r for r in recs if r.get("repeat") and not _names(r, own) and (every or not (
        _REMIND.search(now) or name and not _TIMER.search(now) and _names(r, _words(name))))], every


def only_reminders(words) -> bool:
    now = " . ".join(_line(w) for w in words if w)
    return bool(_REMIND.search(now)) and not _TIMER.search(now)


def listed(recs) -> str:
    names = [r["label"] for r in recs]
    names = [*names[:6], f"{len(names) - 6} more"] if len(names) > 7 else names
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def to_change(recs: list[dict], name: str, words, latest: str = "") -> tuple[dict | None, str]:
    """(the one to change, or a question). Without a name in the step or in his words it is the newest."""
    spoken = _best(recs, _words(" . ".join(_line(w) for w in words if w)))
    hits = recs
    if name:
        asked = _words(name)
        hits = [r for r in recs if asked and asked == _words(str(r.get("name") or r.get("text") or ""))] or _best(recs, asked)
        if not hits:
            return None, f"No timer or reminder called \"{name}\". Set now: {listed(recs)}."
    both = [r for r in hits if r in spoken]
    if spoken and not both:                      # his words name another one than the step
        return None, f"Which one: {listed([*hits, *spoken])}?"
    hits = both or hits
    new = [r for r in hits if r["id"] == latest]
    return (hits[0] if len(hits) == 1 else new[0], "") if len(hits) == 1 or new else (None, f"Which one: {listed(hits)}?")


_BUT = re.compile(r"\b(?:except(?: for)?|but(?: not)?(?! (?:cancel|stop|delete|remove|clear|turn|end|kill)\b)|besides|apart from|other than|excluding|(?<!to )keep(?! (?:all|every|the rest)\b)) (?P<a>[^.]+?)"
                  r"(?= and (?:cancel|stop|delete|remove|clear|turn|end|kill)\b| \.|$)|"
                  r"(?P<b>[^.]+?) (?:ko )?(?:chh?od ?(?:ke|kar)|ke (?:alawa|ilawa|siva))\b")


def meant(recs: list[dict], name: str, every: bool, words, request: str = "", latest: str = "") -> tuple[list[dict], str, bool]:
    """(the ones that go, a question or "", is it a yes / no question). words: what he said now, in each hearing;
    request: the order that goes on; latest: the id of the one set last in this talk."""
    now = " . ".join(_line(w) for w in words if w)
    # "All but the pasta timer" ended that one too, and "keep the pasta timer, cancel the rest" only that one (2026-12-25).
    stay = [r for m in _BUT.finditer(now) for r in _best(recs, _words(m["a"] or m["b"]))]
    if stay:
        recs = [r for r in recs if r not in stay]
        if not recs:
            return [], f"Nothing else is set than {listed(stay)}.", False
    own, kinds = _words(_BUT.sub(" ", now) if stay else now), [r for r in recs if (_TIMER.search(now) and r["kind"] != "reminder") or (_REMIND.search(now) and r["kind"] == "reminder")]
    spoken = _best(recs, own)
    if name and not every:
        asked = _words(name)
        exact = [r for r in recs if asked and asked == _words(str(r.get("name") or r.get("text") or ""))]
        hits = exact or _best(recs, asked) or ([r for r in kinds if len(kinds) == 1] if not asked else [])
        if not hits:
            return [], f"No timer or reminder called \"{name}\". Set now: {listed(recs)}.", False
        if len(hits) > 1:
            hits = [r for r in hits if r in spoken] or hits
        if len(hits) > 1 and not _EACH.search(now):
            return hits, f"Which one: {listed(hits)}?", False
        if spoken and not any(r in spoken for r in hits):       # his words name another one
            return hits, f"Cancel {listed(hits)}?", True
        return hits, "", False
    if len(recs) == 1:
        only = recs[0]
        other = _TIMER.search(now) and not _REMIND.search(now) and only["kind"] == "reminder"
        return recs, f"Only {only['label']} is set. Cancel it?" if other and only not in spoken and only["id"] != latest else "", bool(other)
    if _EACH.search(now):
        some = spoken if spoken and not re.search(r"\b(?:all|every\w*|sab\w*|saa?r[aei])\b", now) else kinds or recs
        return some, "", False
    if spoken:
        return (spoken, "", False) if len(spoken) == 1 else (spoken, f"Which one: {listed(spoken)}?", False)
    if len(kinds) == 1:
        return kinds, "", False
    new = [r for r in recs if r["id"] == latest]
    if new and _LATEST.search(now) and (not kinds or new[0] in kinds):
        return new, "", False
    if request and request not in words:
        return meant(recs, "", every, [request], "", latest)
    return (recs, f"Cancel all {len(recs)}: {listed(recs)}?", True) if every else (kinds or recs, f"Which one: {listed(kinds or recs)}?", False)
