//! Patterns with the meaning that they had in the legacy checks. Every search takes linear time, so a hostile file of the
//! largest size cannot hold up a verifier.
use regex::Regex;

const SPACE: &str = r"\t\n\x0b\x0c\r \u{a0}\u{1680}\u{2000}-\u{200a}\u{2028}\u{2029}\u{202f}\u{205f}\u{3000}\u{feff}";

/// `\s` there.
pub fn space(c: char) -> bool {
    matches!(c, '\t'..='\r' | ' ' | '\u{a0}' | '\u{1680}' | '\u{2000}'..='\u{200a}' | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}' | '\u{feff}')
}
/// What ends a line there.
pub fn line_end(c: char) -> bool {
    matches!(c, '\n' | '\r' | '\u{2028}' | '\u{2029}')
}
pub fn word(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '_'
}
/// Spaces, words, digits and their borders as there: only ASCII letters count, but every Unicode space.
#[allow(clippy::expect_used)] // Each pattern is a constant, and the tests build all of them.
pub fn regex(p: &str) -> Regex {
    let p = p.replace(r"\s", &format!("[{SPACE}]")).replace(r"\w", "[0-9A-Za-z_]").replace(r"\d", "[0-9]").replace(r"\b", r"(?-u:\b)");
    Regex::new(&p).expect("a constant pattern")
}

/// Looks at a match again. None when it does not count, else its end.
type Look = fn(&str, &regex::Captures) -> Option<usize>;
pub struct Pattern {
    re: Regex,
    look: Option<Look>,
}
impl Pattern {
    pub fn new(p: &str) -> Self {
        Self { re: regex(p), look: None }
    }
    pub fn checked(p: &str, look: Look) -> Self {
        Self { re: regex(p), look: Some(look) }
    }
    /// The next match from `at` on, as start and end.
    pub fn next(&self, s: &str, mut at: usize) -> Option<(usize, usize)> {
        loop {
            let c = self.re.captures_at(s, at)?;
            let m = c.get(0)?;
            match self.look {
                None => return Some((m.start(), m.end())),
                Some(f) => {
                    if let Some(end) = f(s, &c) {
                        return Some((m.start(), end));
                    }
                }
            }
            at = after(s, m.start());
        }
    }
    /// Matches that do not overlap.
    pub fn count(&self, s: &str) -> usize {
        let (mut n, mut at) = (0, 0);
        while let Some((_, end)) = self.next(s, at) {
            (n, at) = (n + 1, end);
        }
        n
    }
}
/// The place behind the character at `i`.
pub fn after(s: &str, i: usize) -> usize {
    s[i..].chars().next().map_or(s.len() + 1, |c| i + c.len_utf8())
}
