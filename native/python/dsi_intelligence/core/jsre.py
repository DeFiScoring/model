"""Regular expressions with the meaning that the legacy rules were tested with.

Python differs in four places that matter for a check: `$` also matches before a final newline, `\\d`, `\\w` and `\\b` cover
all of Unicode, `\\s` covers another set, and lookbehind has a fixed width. The `regex` package supports the last one.

Without the flag `u`, ECMAScript never lets a letter outside ASCII equal one inside it when case is ignored. This engine
does (U+017F equals s, U+212A equals k), so those letters and the shorthand classes leave the case-insensitive mode.
A back reference with ignored case still folds them. No rule uses one.
"""

from __future__ import annotations

from functools import lru_cache

import regex

SPACE = r"\t-\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_WORD, _DIGIT = "0-9A-Za-z_", "0-9"
# The same classes negated, as ranges. A negated shorthand inside a set would otherwise follow the Unicode rules of the engine.
_NOT_WORD, _NOT_DIGIT = r"\x00-/:-@\[-\^`\{-\U0010ffff", r"\x00-/:-\U0010ffff"
_NOT_SPACE = (
    r"\x00-\x08\x0e-\x1f\x21-\x9f\xa1-\u167f\u1681-\u1fff\u200b-\u2027\u202a-\u202e\u2030-\u205e\u2060-\u2fff"
    r"\u3001-\ufefe\uff00-\U0010ffff"
)
_EDGE = f"(?:(?<=[{_WORD}])(?![{_WORD}])|(?<![{_WORD}])(?=[{_WORD}]))"
_INSIDE = f"(?:(?<=[{_WORD}])(?=[{_WORD}])|(?<![{_WORD}])(?![{_WORD}]))"
_NEWLINE = r"\n\r\u2028\u2029"


@lru_cache(maxsize=4096)
def js(pattern: str, flags: str = "") -> regex.Pattern[str]:
    """Compiles an ECMAScript pattern. flags: i, m, s, u (g and y belong to the call and are not accepted)."""
    if set(flags) - set("imsu"):
        raise ValueError("unsupported regex flags")
    out, i, inside, start = [], 0, False, 0
    exact = "i" in flags and "u" not in flags
    while i < len(pattern):
        c, two = pattern[i], pattern[i : i + 2]
        if c == "\\":
            i += 2
            known = _escape(two[1], inside)
            if "i" in flags and two[1] in "SWD" and inside:
                raise ValueError("a negated class inside a set has no safe form here when case is ignored")
            if "i" in flags and two[1] in "wWsSdDbB" and not inside:
                known = f"(?-i:{known})"
            if two[1] in "pPk" and pattern[i : i + 1] in ("{", "<"):
                end = pattern.index("}" if pattern[i] == "{" else ">", i) + 1
                known, i = f"(?P={pattern[i + 1 : end - 1]})" if two[1] == "k" else two + pattern[i:end], end
            if known is None and two[1] == "u" and pattern[i : i + 1] == "{":
                end = pattern.index("}", i)
                known, i = regex.escape(chr(int(pattern[i + 1 : end], 16))), end + 1
            out.append(two if known is None else known)
            continue
        i += 1
        if inside:
            # In this engine a doubled operator or a nested bracket would mean a set operation.
            if c == "]":
                inside = False
                if exact:
                    out[start:] = [_apart("".join(out[start:]) + "]")]
                    continue
            elif c == "[" or (c in "&|~" and pattern[i : i + 1] == c):
                c = "\\" + c
        elif c == "[":
            inside, start = True, len(out)
            if pattern[i : i + 2] == "^]":
                c, i, inside = r"[\s\S]", i + 2, False
            elif pattern[i : i + 1] == "]":
                c, i, inside = r"(?!)", i + 1, False
        elif c == "." and "s" not in flags:
            c = f"[^{_NEWLINE}]"
        elif c == "$":
            c = f"(?=[{_NEWLINE}]|\\Z)" if "m" in flags else r"\Z"
        elif c == "^":
            c = f"(?:(?<=[{_NEWLINE}])|\\A)" if "m" in flags else r"\A"
        elif pattern[i - 1 : i + 2] == "(?<" and pattern[i + 2 : i + 3] not in ("=", "!"):
            end = pattern.index(">", i) + 1
            c, i = "(?P" + pattern[i + 1 : end], end
        elif exact and c in "sSkK":
            c = f"(?-i:[{c.lower()}{c.upper()}])"
        out.append(c)
    f = regex.VERSION0 | (regex.IGNORECASE if "i" in flags else 0) | (regex.DOTALL if "s" in flags else 0)
    return regex.compile("".join(out), f)


def _apart(cls: str) -> str:
    """The set, with the two letters outside ASCII that would equal s or k compared as they are."""
    if all(bool(regex.match(cls, c, regex.V0 | regex.I)) == bool(regex.match(cls, c, regex.V0)) for c in "\u017f\u212a"):
        return cls
    return f"(?:(?-i:(?![\u017f\u212a])){cls}|(?-i:(?=[\u017f\u212a]){cls}))"


def _escape(c: str, inside: bool) -> str | None:
    if c == "s":
        return SPACE if inside else f"[{SPACE}]"
    if c == "w":
        return _WORD if inside else f"[{_WORD}]"
    if c == "d":
        return _DIGIT if inside else f"[{_DIGIT}]"
    if c in "SWD":
        cls = {"S": _NOT_SPACE, "W": _NOT_WORD, "D": _NOT_DIGIT}[c]
        return cls if inside else f"[{cls}]"
    if c == "b":
        return r"\x08" if inside else _EDGE
    if c == "B":
        return _INSIDE
    return "/" if c == "/" else None
