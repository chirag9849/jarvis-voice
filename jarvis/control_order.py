"""Control mode: does the "allowed" of an order still count after a look made for that order?
(Owner's full access, the coordinator's rule of 22 Dec 2026; full_access.md section 8.)

Nearly every new button needs a look first, and what was read may try to turn Claude. So here
nothing Claude says counts. The step, as the live screen shows it, is held against the words he
spoke before anything was read: what kind of step, the thing, every other name, number and address
in the line he would be shown, the text that goes out, and the page it is on. Whatever isn't
understood here is asked. Pure: words in, yes or no out. control_allow.ahead_counts calls it, after
its own checks (his words name every target, and only one thing fits).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .control_parts import Step
from .control_words import NOES, in_full, roman, site_words


@dataclass(frozen=True)
class Facing:
    """The page or window in front: which one, and its title without a count of new messages."""
    id: str = ""
    title: str = ""
    site: str = ""
    open: frozenset = field(default=frozenset(), compare=False)      # ids of all that was open then


_DELETES = r"delete|remove|trash|bin|recycle|throw|get rid|hata\w*|mita\w*"
_SENDS = r"tell|message|msg|text|send|e?mail|write|reply|answer|say|ask|ping|whatsapp|inform|" \
         r"bol\w*|bhej\w*|likh\w*|bata\w*|let(?= (?:\w+ ){1,4}know\b)"
_POSTS = r"post|comment|tweet|publish|reply|write|share"
_STARTS = r"open|run|start|launch|install|kho+l\w*|chala\w*"
# How a waiting step's own line begins, and the words of an order for it.
_KINDS = [(re.compile(a), re.compile(rf"\b(?:{b})\b")) for a, b in (
    (r"Send the mail\b|Send \"", _SENDS), (r"Post \"", _POSTS), (r"Run \"", r"run|execute|chala\w*"),
    (r"Open \"", _STARTS), (r"Move to the Recycle Bin: ", _DELETES),
    (r"Close ", r"close|shut|quit|exit|band"),
    (r"Turn the PC off$", r"turn off|switch off|power off|shut ?down|turn \w+ \w+ off"),
    (r"Restart the PC$", r"restart|reboot"), (r"Sign out of Windows", r"sign out|log out|log off"))]
_UNSAVED = re.compile(r"\bwithout sav\w+|\bdon ?t save\b|\bdo not save\b|\bdiscard\b|\bbina save\b")
_NO = re.compile(r"\b(?:no|not|don|dont|never|without|nahin?|mat|stop|cancel|wait|except|but|instead|"
                 r"unless|if|when|after|before|until|later)\b")
# Words that say nothing by themselves, in a text of his that Claude puts in order. Never a no among
# them, and nobody: who owes, gives or tells whom is what a text says ("you owe me", "I owe you").
_SMALL = frozenset("""a an the it is am are was were be been being will would shall of in on at and or
so that this these those as do does did have has had ll m re s ve d hi hello hey dear""".split())
# The same in a name or a label.
_LITTLE = _SMALL | frozenset("""i you he she we they me him her us them my your his our their its to for
from with by""".split())
_FILE = re.compile(r"\.\w{1,5}$")
_QUOTE = re.compile(r"\"([^\"]*)\"")


def _w(text) -> list[str]:
    t = re.sub(r"(?<=[a-z])(?=[A-Z])|[_\W]+", " ", roman(text))
    return t.lower().split()


# How a chat or mail app names itself in its own title.
_APPS = frozenset(_w("WhatsApp Telegram Gmail Google Outlook Messenger Slack Discord Microsoft Teams "
                     "mail inbox web"))


def _in_turn(words: list[str], order: str) -> bool:
    """All of these in his order, and in the order he said them: "Arun owes Riya" is another text
    than "Riya owes Arun"."""
    his = iter(order.split())
    return all(w in his for w in words)


def _runs(label: str, order: str) -> bool:
    """The label, whole and in a row, in his order."""
    return bool(_w(label)) and f" {' '.join(_w(label))} " in f" {' '.join(_w(order))} "


_PRESS = r"(?:press|click|tap|hit|push|choose|select|tick|dabao|daba do)(?: (?:on|the|button))*"


# ---- what he dictated: whole, or he is asked ---------------------------------------------------

# Sounds and articles: the only words that may be missing in the middle of what he dictated.
_FILL = frozenset("a an the um uh hmm er erm".split())
# Put in front of a mail or a message by whoever writes it: it says nothing.
_HELLO = frozenset("hi hello hey dear".split())
# How the order for it is put, before and after it. N: whom it goes to, P: the app or page, X: another
# person he names with him ("tell Asha and Ravi hi").
_TELL = r"(?:tell|inform|ask|ping|whatsapp|text|message|msg|mail|email|reply|answer|say|let|comment)"
_GIVE = r"(?:send|write|drop|leave|shoot|give|post|type|put|publish|share|reply|comment|tweet|run|execute|enter)"
_HV = r"(?:kar|karo|kardo|bol\w*|bhej\w*|likh\w*|bata\w*|kah\w*|keh\w*|daal\w*|type|post|reply|message)"
_HI_DO = r"(?: (?:do|de|dena|dedo|dijiye|kar|karo|kardo|na))*"
_TO = r"(?: (?:to )?(?:the |my |our )?(?:X (?:(?:and|aur) )?)*N(?: (?:(?:and|aur) )?[XN])*)"
_ON = r"(?: (?:on|in|via|over|through) (?:the |this |his |her |N |P )?" \
      r"(?:P|N|chat|group|mail|inbox|page|box|thread|channel)(?: chat| group)?)"
_WHAT = r"(?: (?:a |an |the |my |quick |P )*(?:message|msg|text|reply|mail|email|note|comment|sms|line))"
_LINK = r"(?: (?:that|saying|says|with|reading|ki|to|to say|and say|about|(?:with )?(?:the )?subject))"


def _way(rx: str) -> re.Pattern:
    return re.compile(re.sub(r"\bP\b", "(?:P|whatsapp|mail|email)", rx))


_AHEAD = [_way(a) for a in (
    rf"{_TELL}(?:{_TO}|{_ON}| back)*(?: know)?(?:{_ON})?{_LINK}?",
    rf"{_GIVE}(?:{_TO}|{_ON}|{_WHAT}| back| here| this| it)*{_LINK}?",
    rf"(?:N|P)(?: (?:ko|ke|ki|pe|par|mein|me|chat|group|N|P))*(?: (?:ek|zara|jara))*"
    rf"(?: (?:message|msg|mail|reply|text|whatsapp))?(?: {_HV}{_HI_DO})?(?: (?:ki|ke))?",
    rf"(?:message|msg|mail|reply|text|whatsapp|{_HV}){_HI_DO}(?: N(?: ko)?)?(?: (?:ki|ke))?")]
_AFTER = _way(rf"(?:{_TO}|{_ON}| (?:P|N) (?:pe|par|mein|me)| here| please| allowed?)*")
_AFTER_HI = _way(rf"(?: (?:N|P)(?: (?:ko|pe|par|mein|me))?)*(?: (?:message|msg|mail|reply|text))?"
                 rf"(?: {_HV}{_HI_DO})?(?: please| allowed?)*")
_AND_SEND = re.compile(r"(?: (?:and|then|aur|phir))+ (?:(?:press|hit) (?:enter|send)|"
                       r"(?:send|post|submit|bhej)(?: do| de)?(?: it)?)")
_BETWEEN = re.compile(r"(?: (?:and|with|the|saying|that|say|body|text|message|reading|subject|about|is))*")
_DOES = re.compile(r"(?:is|are|am|was|were|has|have|had|will|would|can|could|does|did|should|may|might|must)$")
_VERB_OF = re.compile(rf"(?:{_TELL}|{_GIVE}|{_HV})$")
_NOUNS = frozenset("mail email message msg text reply answer comment post whatsapp share".split())
_ITS = frozenset("the this that my his her open read".split())        # ... "the mail" is no order to mail
_POLITE = frozenset("""hey hi jarvis please ok okay yes yeah can could would will you i want need to just go ahead so now
quickly also allowed allow abhi zara jara bhai yaar arre ab um uh and then aur phir""".split())


def _at(ws: list[str], order: list[str], start: int = 0) -> tuple[int, int] | None:
    """Where these words stand in his order, one after the other and nothing but fillers between: (from, to)."""
    ws = [w for w in ws if w not in _FILL]
    for i in range(start, len(order)):
        j, k = i, 0
        while k < len(ws) and j < len(order):
            if order[j] == ws[k]:
                k += 1
            elif order[j] not in _FILL or j == i:
                break
            j += 1
        if ws and k == len(ws):
            while i > start and order[i - 1] in _FILL:
                i -= 1
            return i, j
    return None


def _his_text(text: str, order) -> bool:
    """Only his words, one after the other as he said them, with none of them left out in between."""
    ws = in_full(text)
    return not [w for w in ws if w not in _FILL] or _at(ws, in_full(order)) is not None


def _whole(texts: list[str], step: Step, said) -> bool:
    """Is this all that he dictated, word for word? What is left of his order is then only the order for it
    ("tell Rohan that", "Rohan ko bol do ki"). Any other word left over, a "not", a time or a name least of
    all, may turn the text round: he is asked."""
    order, at = in_full(said), 0
    left: list[list[str]] = []
    for t in texts:
        ws = in_full(t)
        got = _at(ws, order, at) or (_at(ws[1:], order, at) if ws and ws[0] in _HELLO else None)
        if got is None:
            return False
        left.append(order[at:got[0]])
        at = got[1]
    left.append(order[at:])
    who = {w for t in step.targets for n in ((t,) if isinstance(t, str) else t) for w in in_full(n)}
    where = {w for t in step.place for n in ((t,) if isinstance(t, str) else t) for w in (*in_full(n), *_w(n))}
    where = (where | (_APPS if step.known else set())) - _NOUNS
    names = {w for n in re.findall(r"(?<=\w )[A-Z][a-z]+", str(said)) for w in in_full(n)} - who - where
    first = in_full(texts[0])[:1]
    if not first or _DOES.match(first[0]):
        names = set()                            # "tell Rohan and Meera is coming": Meera belongs to it

    def marked(words: list[str]) -> str:
        out: list[str] = []
        for i, w in enumerate(words):
            k = "N" if w in who else "P" if w in where else "X" if w in names else w
            if not (out and k == out[-1] and k in "NPX" and w not in words[:i]):
                out.append(k)
        return " ".join(out)
    if not all(_BETWEEN.fullmatch("".join(f" {w}" for w in p)) for p in left[1:-1]):
        return False
    ahead, after = left[0], left[-1]
    rest = f" {marked(after)}" if after else ""
    verb = False
    for i in range(len(ahead) + 1):
        a = marked(ahead[i:])
        if any(p.fullmatch(a) for p in _AHEAD) and _leads(ahead[:i]):
            verb = any(_VERB_OF.match(w) for w in ahead[i:])
            break
    else:
        if ahead and not _leads(ahead):
            return False
    if not verb:                                 # "main late hoon Rohan ko bol do"
        return bool(after) and _AFTER_HI.fullmatch(rest) is not None
    if re.match(r"(?:type|write|put|enter|reply|likh)", a):
        rest = _AND_SEND.sub("", rest, count=1)
    return _AFTER.fullmatch(rest) is not None


def _leads(words: list[str]) -> bool:
    """What comes before the order for it: nothing, "can you please", or another order with "and" after it."""
    if all(w in _POLITE for w in words):
        return True
    return words[-1] in ("and", "then", "aur", "phir") and NOES.isdisjoint(words) and not any(
        _VERB_OF.match(w) and not (w in _NOUNS and i and words[i - 1] in _ITS) for i, w in enumerate(words))


def not_his(said) -> list[str]:
    """What Claude put, ticked, chose or pressed on the page for this order that isn't his word:
    a Submit takes all of it along."""
    order = getattr(said, "request", "") or said
    his = set(_w(order)) | _LITTLE
    typed = list(getattr(said, "typed", ()))
    return [f'"{t}"' for t in typed if not _his_text(t, order) or _turned(typed, order)] + \
        [c for c in getattr(said, "chosen", ()) if not (_QUOTE.search(c) and set(
            _w(re.sub(r"^\w+ed(?= \")", lambda m: _DID.get(m[0], ""), c))) <= his)]


def dictated(said) -> Counter:
    """The words of his order that are the text he dictated, where that was typed as he said it."""
    typed = list(getattr(said, "typed", ()))
    if not_his(said):
        return Counter()
    return sum((Counter(_w(t)) | Counter(in_full(t)) for t in typed), Counter())


def _turned(typed: list, order) -> bool:
    """Did a no of his, or a number, stay out of all that was typed? Then it may say something else."""
    left = Counter(in_full(order)) - Counter(w for t in typed for w in in_full(t))
    return any(w in NOES or w.isdigit() for w in left)


_DID = {"Unticked": "untick"}


def orders(word: str, line: str) -> bool:
    """Is this a word for what the line would do ("bhej" for a line that sends)?"""
    return any(a.match(line) and b.fullmatch(word) for a, b in _KINDS)


def pressed(label: str, order: str) -> bool:
    """Did he name this button as the button ("press Allow", "submit it")?"""
    return bool(_w(label)) and re.search(
        rf"\b{_PRESS} {re.escape(' '.join(_w(label)))}(?!\w)", " ".join(_w(order))) is not None or \
        sends_off(label, order)


_SENT_OFF = re.compile(r"(?:please |now |just |also )*(?:(?:submit|send)(?: (?:it|this|that|(?:the |this |that )?form))?|"
                       r"(?:(?:ise|usko|isko|use|form) )?(?:submit|send|jama|bhej)(?: (?:kar|karo|kardo|do|de|dena|bhi))+)"
                       r"(?: (?:please|now|too|allowed?))*")


def sends_off(label: str, order: str) -> bool:
    """Does a piece of his order say nothing but that the form goes off ("submit it", "submit kar de")? For a
    button that says just "Submit" that is as good as "press Submit"."""
    return _w(label) == ["submit"] and any(_SENT_OFF.fullmatch(" ".join(_w(c))) for c in re.split(
        r"[.;:!?\n,]+|\b(?:and|then|aur|phir)\b", str(order), flags=re.I))


def without_label(step: Step, said) -> list[str]:
    """The words of his order without the button's own label, where he said that whole: the "all"
    of "Accept all" is no "all" of an order."""
    ws, mine = _w(said), _w(step.button)
    if mine and (pressed(step.button, said) or len(mine) > 1 and _runs(step.button, said)):
        for i in range(len(ws) - len(mine) + 1):
            if ws[i:i + len(mine)] == mine:
                return ws[:i] + ws[i + len(mine):]
    return ws


def of_label(target, step: Step, said) -> bool:
    """Is this target the button he named by its label?"""
    names = (target,) if isinstance(target, str) else target
    return bool(step.button) and pressed(step.button, said) and \
        any(_w(n) and set(_w(n)) <= set(_w(step.button)) for n in names)


# Words of closing without saving that name nothing: what else a piece says is an app or a document.
_SHUTS = frozenset("""close shut quit exit end band karo kar do please now just also save saved saving
don t dont not discard bina without press click any changes change work anything everything window
app file document lose""".split())
_VERB = re.compile(r"\b(?:close|shut|quit|exit|save|discard|band|open|keep|leave)\b")


def _pieces(order: str) -> list[str]:
    """His order in pieces, each with its own verb: "save Word / close Excel without saving"."""
    out: list[str] = []
    for p in re.split(r"\b(?:and|then|but|aur|phir|lekin)\b|[,.;!?]", order):
        if out and p.strip() and (not _VERB.search(re.sub(_UNSAVED, " ", p)) and not _UNSAVED.match(p.strip())
                                  or not _VERB.search(out[-1])):
            out[-1] += f" {p}"
        elif p.strip():
            out.append(p)
    return out


def _lets_go(said, step: Step) -> bool:
    """Is the unsaved work of this very app the one he wants to lose? "Without saving" belongs to
    what its own piece of the order names; one that names nothing goes with the piece before."""
    text = re.sub(r"(?<=\w)['\u2019](?=\w)", " ", roman(said).lower())
    mine = {w for n in (*step.place, *step.targets, *_QUOTE.findall(step.line))
            for x in ((n,) if isinstance(n, str) else n) for w in _w(x)} - _SHUTS
    pieces = _pieces(text)
    for i, p in enumerate(pieces):
        if not _UNSAVED.search(" ".join(_w(p))):
            continue
        for q in reversed(pieces[:i + 1]):
            named = set(_w(q)) - _SHUTS - _LITTLE - {"allow", "allowed", "hey", "jarvis", "all"}
            if named:
                return bool(named & mine)        # another app's: this one he may want to keep
        return True                              # "close it without saving": the one in front
    return False


def names_it(name: str, said) -> bool:
    """Is this the name of a site or an app as he said it? "morningbrew.com" for "Morning Brew"."""
    ws, his = _w(name), _w(said)
    ws = [w for w in ws if w not in ("https", "http", "www", "com")]
    return bool(ws) and (_in_turn(ws, " ".join(his)) or len(ws) == 1 and any(
        "".join(his[i:i + n]) == ws[0] for n in range(2, 5) for i in range(len(his))))


def deletes(name: str, said) -> bool:
    """Is a file with this name to be deleted, plainly and now, in his words?"""
    rest = " ".join(w for w in _w(said) if w not in _w(name))
    return re.search(rf"\b(?:{_DELETES})\b", rest) is not None and not _NO.search(rest)


def _place(step: Step, his: set, began: Facing | None, now: Facing | None,
           reached: tuple = ()) -> tuple[bool, set]:
    """(may it happen on this page or in this app?, the words that name it). Yes on the page that
    was in front when he gave the order, where he named it, and in a chat, a mail or an app of the
    PC when the step names a person or a thing too. Another web page may be the wrong one."""
    names = [set(_w(n)) for p in step.place for n in ((p,) if isinstance(p, str) else p)]
    words = set().union(*names, _APPS if step.known else ())
    if began is not None and began.id and began == now:
        return True, words | set(_w(began.title))
    sites = [set(site_words(n)) for p in step.place for n in ((p,) if isinstance(p, str) else p)]
    if any(set() < n - {"com", "www", "exe"} <= his for n in (*names, *sites)):
        return True, words
    if now is not None and now.id and now.id in reached:
        return True, words | set(_w(now.title))  # this order opened it, by a name he said
    thing = any(set(_w(n)) - set(_w(step.button)) for t in step.targets
                for n in ((t,) if isinstance(t, str) else t))
    return step.known and thing, words


# The line's own words, which control_hands writes around what is on the screen. Any other word may
# be a name, however it is written.
_FRAME = frozenset("""in on to with where open is it installs or runs may be a program don t know what
does isn saved lost from and here i the""".split())


def _names(text: str) -> list[str]:
    """What in this piece of the line may name something: all that isn't the line's own words."""
    rest = _QUOTE.sub(" ", text)
    return _QUOTE.findall(text) + [t for t in rest.split() if not (
        set(_w(t)) <= _FRAME and re.fullmatch(r"[a-zI'\u2019]*[,.:;]?|", t))] + \
        re.findall(r"[\u20b9$\u20ac\u00a3@]", rest)


def _all_his(name: str, his: set, step: Step) -> bool:
    if re.search(r"[\u20b9$\u20ac\u00a3@]", name):
        return False                             # an amount or an address: he reads it himself
    ws = [w for w in _w(_FILE.sub("", name.strip())) if w not in _LITTLE]
    if set(ws) <= his or "".join(ws) in his:     # "WhatsApp" is two words here
        return True
    for t in step.targets:                       # "vlc-3.0.20-win64.exe", when he said "VLC"
        if not isinstance(t, str) and ws in [_w(n) for n in t] and any(
                _w(n) and set(_w(n)) <= his for n in t):
            return True
    return False


def _parts(step: Step, line: str) -> list[list[str]]:
    """The text that goes out, in the ways he may have said it: a mail's subject and its words, either first.
    A mail's words may stand there twice, once from its box and once as they were typed."""
    m = re.match(r"Send the mail(?: \"([^\"]*)\")?", line)
    if m is None:
        return [[step.text]]
    ws, head = in_full(step.text), in_full(m[1] or "")
    if ws[:len(head)] != head:
        return [[step.text]]
    body = ws[len(head):]
    half = len(body) // 2
    if half and body[:half] == body[half:]:
        body = body[:half]
    if not head or not body:
        return [[" ".join(head or body)]]
    return [[" ".join(head + body)], [m[1], " ".join(body)], [" ".join(body), m[1]]]


def ordered(step: Step, said, began: Facing | None = None, now: Facing | None = None) -> bool:
    """Is this step, in all its parts, the one his own words ordered?"""
    order, line = " ".join(_w(said)), step.line.rstrip("?. ")
    his = set(order.split())
    if step.money or step.for_good or step.files or not step.targets:
        return False                             # a file picked from a list keeps its own rule
    if re.match(r"Press |Post ", line) and not_his(said):
        return False                             # a Submit takes along what was put there for him
    if step.text and not any(_whole(p, step, said) for p in _parts(step, line)):
        return False                             # words go out that aren't his, or some of his don't
    out, left = Counter(_w(step.text)) | Counter(in_full(step.text)), []
    if re.match(r"Press ", line):                # what was typed for this order, his words all of it
        out += dictated(said)
    for w in reversed(without_label(step, said)):        # his order without the text he dictates
        if out[w] > 0:
            out[w] -= 1
        elif w not in ("allow", "allowed"):
            left.append(w)
    head = " ".join(reversed(left))
    press = re.match(r"Press \"([^\"]*)\"", line)
    if press and _UNSAVED.search(" ".join(_w(press[1]))) or "isn't saved is lost" in line:
        if not _lets_go(said, step):
            return False
    elif _NO.search(head):
        return False                             # a no, or a condition: he is asked
    elif press:
        if not step.button and not re.search(rf"\b(?:{_POSTS}|{_DELETES})\b", order) or \
                not set(_w(press[1])) - set(_w(step.button)) <= his | _LITTLE:
            return False                         # not all of the label: "Accept, and pay Riya 500"
    elif not any(a.match(line) and b.search(order) for a, b in _KINDS):
        return False
    if re.match(r"Close |Turn the PC|Restart the PC|Sign out of W", line):
        return True                              # these name every thing they act on as a target
    ok, place = _place(step, his, began, now, getattr(said, "reached", ()))
    if not ok:
        return False
    first = _QUOTE.search(line)                  # the button, the text or the file itself
    rest = line[first.end():] if first else re.sub(r"^Send the mail\b", "", line)
    if first and not press and not _all_his(first[1], his | set(_w(step.text)), step):
        return False
    return all(_all_his(n, his | place, step) for n in _names(rest))
