"""Does a Hebrew text hold together?

The fast models slip now and then: a word that does not exist ("סקטות", "עלחוזים", "השבקים" for chips), or letters of
another alphabet in the middle of one. In the 10,104 texts they wrote from Dec 8 to 24 about one in a hundred was
broken like that, in ten alerts too, and of the companies' analyses four in a hundred. This module finds such words
with a word list and decides whether a correction (scan.mend) kept to the text it was given.

words_he.txt.gz: the 400,000 commonest Hebrew words, from the wordfreq project's list (Robyn Speer, CC BY-SA 4.0),
and the rarer names and terms this bot's own texts use. The words before the empty line are common enough to be
taken with a prefix ("וב", "שה") as well."""
import gzip
import re
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

LIST = Path(__file__).with_name("words_he.txt.gz")
PREFIXES = ("ו", "ה", "ב", "ל", "מ", "ש", "כ", "וה", "וב", "ול", "ומ", "וש", "וכ", "שה", "שב", "של", "שמ", "מה", "בה",
            "לה", "כש", "וכש", "שכ", "מש", "ומה", "ושה", "לכש", "כשה", "שבה", "ובה")
# places and the like which are only ever a slip here: "truce" came out as Paphos and as Papua
SLIPS = {"פפוס", "פפואה"}
SOUND = {"אנליסטית", "אנליסטיות", "אנליסטיים", "הסמה", "הסמות", "הסמת"}      # right, and missing from the list
WORD = re.compile(r"[א-ת](?:[א-ת'\"״׳]*[א-ת])?")
# a letter that is neither Hebrew nor Latin: Greek, Cyrillic, Armenian, Arabic, Indian, Thai, Georgian, Korean, Chinese
ALIEN = re.compile(r"[\u0370-\u058f\u0600-\u1cff\u3040-\u9fff\uac00-\ud7af]")
SAME = re.compile(r"\d+(?:[.,]\d+)*|[A-Za-z][A-Za-z0-9.&'-]*")
# one letter standing by itself, what is left of a cut word ("הסמנכ״ל ט כי") or the start of one written twice ("על ע עסקה"). Not a
# letter that counts ("צד ג", "אג"ח ד", "סעיף ב"), one before a figure, a name or a hyphen, or one with a mark of abbreviation
LONE = re.compile(r"(?<![\w'\"״׳’\-–־/.\u0591-\u05c7])(?<!צד )(?<!אגח )(?<!אג[\"״]ח )(?<!סדרה )(?<!סעיף )(?<!חלק )(?<!דרגה )(?<!נספח )(?<!כיתה )[א-ת](?![\w'\"״׳’)\-–־/.:\u0591-\u05c7])")
GLUED = re.compile(r"(?<=[א-ת])[A-Za-z]{1,2}(?![A-Za-z0-9])")          # "טראמp": part of the slip, not an English word


@lru_cache(maxsize=1)
def _lists():
    common, _, rest = gzip.decompress(LIST.read_bytes()).decode("utf-8").partition("\n\n")
    common = frozenset(common.split("\n"))
    return common, common | frozenset(rest.split("\n"))


def known(word):
    common, every = _lists()
    w = word.replace("״", '"').replace("׳", "'").strip("'\"")
    if len(w) <= 2 or '"' in w:                      # an acronym, or a letter or two
        return True
    bare = [w[len(p):] for p in PREFIXES if w.startswith(p) and len(w) - len(p) >= 3]
    if w in SLIPS or any(b in SLIPS for b in bare):
        return False
    return w in every or w in SOUND or any(b in common or b in SOUND for b in bare)


def broken(text):
    """The words of a text that no list knows, and those with a letter of another alphabet inside."""
    t = str(text or "")
    if not WORD.search(t):
        return []
    out = [w.strip("\"'.,:;!?()-–") for w in t.split() if ALIEN.search(w)]
    out += LONE.findall(t)
    return list(dict.fromkeys(out + [w for w in WORD.findall(ALIEN.sub("", t) if not out else " ".join(
        x for x in t.split() if not ALIEN.search(x))) if not known(w)]))


def _alike(a, b):
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.72


def kept_to_it(old, new):
    """Is this a correction of the old text and nothing else: the same figures and English words, fewer broken words
    than before, and no other word changed beyond its form ("המסחרי" may become "המסחרית" beside a corrected noun)?"""
    if not new or not WORD.search(new) or ALIEN.search(new):
        return False
    if sorted(SAME.findall(ALIEN.sub(" ", GLUED.sub("", old)))) != sorted(SAME.findall(new)):
        return False
    was, now = broken(old), broken(new)
    a, b = (t.replace("״", '"').replace("׳", "'").split() for t in (old, new))        # other quote marks are no change
    bad, changed = " ".join(was), 0
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            changed += max(i2 - i1, j2 - j1)
            sound = [w for w in a[i1:i2] if len(w) > 1 and w.strip(".,:;!?()\"'") not in bad and not any(x in w for x in was)]
            if any(not any(_alike(w, x) for x in b[j1:j2]) for w in sound):
                return False
    return len(now) < len(was) and changed <= 2 * len(was) + 1
