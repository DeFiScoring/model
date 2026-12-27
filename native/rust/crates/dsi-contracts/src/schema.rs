//! A validator for the JSON Schema keywords that `contracts/schemas` uses. A schema with another keyword is refused,
//! so a rule can never be ignored. The names and places of the problems are those of the JavaScript version (Ajv).
use std::collections::{BTreeMap, BTreeSet};

use regex::{Regex, RegexBuilder};
use serde_json::{Map, Value};

use crate::error::{DsiError, Kind, Result};

const KNOWN: [&str; 25] = [
    "$defs",
    "$id",
    "$ref",
    "$schema",
    "additionalProperties",
    "anyOf",
    "const",
    "description",
    "enum",
    "if",
    "items",
    "maxItems",
    "maxLength",
    "maximum",
    "minItems",
    "minLength",
    "minimum",
    "oneOf",
    "pattern",
    "properties",
    "required",
    "then",
    "title",
    "type",
    "uniqueItems",
];
const TYPES: [&str; 7] = ["array", "boolean", "integer", "null", "number", "object", "string"];

type Check = fn(&str) -> bool;
/// Patterns that need a look ahead, which linear-time engines do not have. The text has to be exactly this one.
const PATHS: [(&str, Check); 2] = [
    (r"^(?!/)(?!.*(?:^|/)\.{1,2}(?:/|$))(?!.*//)(?!.*/$)[^\u0000-\u001f\u007f\u2028\u2029\\]+$", |s| is_plain_path(s) && !s.ends_with('/')),
    (r"^(?!/)(?!.*(?:^|/)\.{1,2}(?:/|$))(?!.*//)[^\u0000-\u001f\u007f\u2028\u2029\\*?]+$", |s| is_plain_path(s) && !s.contains(['*', '?'])),
];

/// A repository-relative path without a dot segment, an empty segment, a backslash, a line separator or a control character. It may end in one slash.
#[must_use]
pub fn is_plain_path(s: &str) -> bool {
    let bad = |c: char| c < ' ' || matches!(c, '\u{7f}' | '\u{2028}' | '\u{2029}' | '\\');
    let body = s.strip_suffix('/').unwrap_or(s);
    !body.is_empty() && !s.contains(bad) && body.split('/').all(|part| !matches!(part, "" | "." | ".."))
}

enum Pattern {
    Regex(Regex),
    Check(Check),
}

/// A closed set of schemas that can refer to each other by file name.
pub struct Registry {
    schemas: BTreeMap<String, Value>,
    patterns: BTreeMap<String, Pattern>,
}

fn broken(code: &str, what: &str) -> DsiError {
    DsiError::with(Kind::Internal, code, what)
}

impl Registry {
    /// Reads schemas as `(file name, text)`.
    ///
    /// # Errors
    /// `internal` for an unknown keyword, a pattern that is not supported or a reference that leads nowhere.
    pub fn new(files: &[(&str, &str)]) -> Result<Self> {
        let mut out = Self { schemas: BTreeMap::new(), patterns: BTreeMap::new() };
        for (name, text) in files {
            out.schemas.insert((*name).to_owned(), crate::json::parse(text.as_bytes())?);
        }
        let mut patterns = BTreeMap::new();
        for (name, schema) in &out.schemas {
            out.check(name, schema, &mut patterns)?;
        }
        out.patterns = patterns;
        Ok(out)
    }

    fn check(&self, file: &str, schema: &Value, patterns: &mut BTreeMap<String, Pattern>) -> Result<()> {
        let map = schema.as_object().ok_or_else(|| broken("schema_not_supported", file))?;
        for (key, value) in map {
            if !KNOWN.contains(&key.as_str()) {
                return Err(broken("schema_keyword_not_supported", key));
            }
            let ok = match key.as_str() {
                "$ref" => value.as_str().and_then(|r| self.resolve(file, r)).is_some(),
                "type" => value.as_str().is_some_and(|t| TYPES.contains(&t)),
                "additionalProperties" => *value == Value::Bool(false),
                "uniqueItems" => *value == Value::Bool(true),
                "enum" | "required" => value.is_array(),
                "maxItems" | "minItems" | "maxLength" | "minLength" => value.is_u64(),
                "minimum" | "maximum" => value.is_number(),
                "pattern" => {
                    let text = value.as_str().unwrap_or_default();
                    let compiled = match PATHS.iter().find(|(p, _)| *p == text) {
                        Some((_, f)) => Pattern::Check(*f),
                        None => Pattern::Regex(RegexBuilder::new(text).unicode(false).build().map_err(|_| broken("schema_pattern_not_supported", text))?),
                    };
                    patterns.insert(text.to_owned(), compiled);
                    true
                }
                "properties" | "$defs" => {
                    let parts = value.as_object().ok_or_else(|| broken("schema_not_supported", key))?;
                    parts.values().try_for_each(|s| self.check(file, s, patterns))?;
                    true
                }
                "items" | "if" | "then" => self.check(file, value, patterns).map(|()| true)?,
                "anyOf" | "oneOf" => {
                    let parts = value.as_array().ok_or_else(|| broken("schema_not_supported", key))?;
                    parts.iter().try_for_each(|s| self.check(file, s, patterns))?;
                    true
                }
                _ => true,
            };
            if !ok {
                return Err(broken("schema_not_supported", key));
            }
        }
        Ok(())
    }

    fn resolve<'a>(&'a self, file: &'a str, reference: &'a str) -> Option<(&'a str, &'a Value)> {
        let (name, pointer) = reference.split_once('#').unwrap_or((reference, ""));
        let (name, schema) = self.schemas.get_key_value(if name.is_empty() { file } else { name })?;
        schema.pointer(pointer).map(|s| (name.as_str(), s))
    }

    /// The problems of a value as `schema:PLACE:KEYWORD`. An empty set means that it is valid.
    ///
    /// # Errors
    /// `internal` when there is no schema with this name.
    pub fn problems(&self, name: &str, value: &Value) -> Result<BTreeSet<String>> {
        let (file, schema) = self.resolve(name, name).ok_or_else(|| broken("schema_unknown", name))?;
        let mut run = Run { registry: self, found: Vec::new() };
        run.visit(file, schema, value, "");
        Ok(run.found.into_iter().map(|(at, key)| format!("schema:{}:{key}", if at.is_empty() { "/" } else { &at })).collect())
    }
}

struct Run<'a> {
    registry: &'a Registry,
    found: Vec<(String, &'static str)>,
}

fn is_type(name: &str, value: &Value) -> bool {
    match name {
        "array" => value.is_array(),
        "boolean" => value.is_boolean(),
        "integer" => value.is_i64() || value.is_u64() || value.as_f64().is_some_and(|f| f.fract() == 0.0),
        "null" => value.is_null(),
        "number" => value.is_number(),
        "object" => value.is_object(),
        "string" => value.is_string(),
        _ => false,
    }
}

impl<'a> Run<'a> {
    fn add(&mut self, at: &str, key: &'static str) {
        self.found.push((at.to_owned(), key));
    }

    /// True when the value fits. Its problems stay in `found`.
    fn visit(&mut self, file: &'a str, schema: &'a Value, value: &Value, at: &str) -> bool {
        let before = self.found.len();
        let Some(s) = schema.as_object() else { return false };
        if let Some((file, target)) = s.get("$ref").and_then(Value::as_str).and_then(|r| self.registry.resolve(file, r)) {
            self.visit(file, target, value, at);
        }
        if s.get("type").and_then(Value::as_str).is_some_and(|t| !is_type(t, value)) {
            self.add(at, "type");
            return false;
        }
        if s.get("const").is_some_and(|c| c != value) {
            self.add(at, "const");
        }
        if s.get("enum").and_then(Value::as_array).is_some_and(|e| !e.contains(value)) {
            self.add(at, "enum");
        }
        self.combine(file, s, value, at);
        match value {
            Value::Number(_) => self.number(s, value, at),
            Value::String(text) => self.text(s, text, at),
            Value::Array(list) => self.array(file, s, list, at),
            Value::Object(map) => self.object(file, s, map, at),
            _ => {}
        }
        self.found.len() == before
    }

    fn combine(&mut self, file: &'a str, s: &'a Map<String, Value>, value: &Value, at: &str) {
        for (key, most) in [("anyOf", usize::MAX), ("oneOf", 1)] {
            let Some(parts) = s.get(key).and_then(Value::as_array) else { continue };
            let before = self.found.len();
            let mut fits = 0;
            for part in parts {
                fits += usize::from(self.visit(file, part, value, at));
                if fits > most || (fits == 1 && most > 1) {
                    break;
                }
            }
            if fits >= 1 && fits <= most {
                self.found.truncate(before);
            } else {
                self.add(at, if most == 1 { "oneOf" } else { "anyOf" });
            }
        }
        if let (Some(cond), Some(then)) = (s.get("if"), s.get("then")) {
            let before = self.found.len();
            let holds = self.visit(file, cond, value, at);
            self.found.truncate(before);
            if holds && !self.visit(file, then, value, at) {
                self.add(at, "if");
            }
        }
    }

    fn number(&mut self, s: &Map<String, Value>, value: &Value, at: &str) {
        let limit = |key| s.get(key).and_then(Value::as_f64);
        let n = value.as_f64().unwrap_or(f64::NAN);
        if limit("minimum").is_some_and(|m| n < m || n.is_nan()) {
            self.add(at, "minimum");
        }
        if limit("maximum").is_some_and(|m| n > m || n.is_nan()) {
            self.add(at, "maximum");
        }
    }

    fn text(&mut self, s: &Map<String, Value>, text: &str, at: &str) {
        let size = text.chars().count() as u64;
        self.size(s, size, "minLength", "maxLength", at);
        if let Some(pattern) = s.get("pattern").and_then(Value::as_str) {
            let fits = match self.registry.patterns.get(pattern) {
                Some(Pattern::Regex(r)) => r.is_match(text),
                Some(Pattern::Check(f)) => f(text),
                None => false,
            };
            if !fits {
                self.add(at, "pattern");
            }
        }
    }

    fn size(&mut self, s: &Map<String, Value>, size: u64, least: &'static str, most: &'static str, at: &str) {
        if s.get(least).and_then(Value::as_u64).is_some_and(|n| size < n) {
            self.add(at, least);
        }
        if s.get(most).and_then(Value::as_u64).is_some_and(|n| size > n) {
            self.add(at, most);
        }
    }

    fn array(&mut self, file: &'a str, s: &'a Map<String, Value>, list: &[Value], at: &str) {
        self.size(s, list.len() as u64, "minItems", "maxItems", at);
        if s.contains_key("uniqueItems") && (1..list.len()).any(|i| list[..i].contains(&list[i])) {
            self.add(at, "uniqueItems");
        }
        if let Some(items) = s.get("items") {
            for (i, v) in list.iter().enumerate() {
                self.visit(file, items, v, &format!("{at}/{i}"));
            }
        }
    }

    fn object(&mut self, file: &'a str, s: &'a Map<String, Value>, map: &Map<String, Value>, at: &str) {
        let names = s.get("properties").and_then(Value::as_object);
        if s.get("required").and_then(Value::as_array).is_some_and(|r| r.iter().filter_map(Value::as_str).any(|k| !map.contains_key(k))) {
            self.add(at, "required");
        }
        if s.contains_key("additionalProperties") && map.keys().any(|k| !names.is_some_and(|n| n.contains_key(k))) {
            self.add(at, "additionalProperties");
        }
        for (name, part) in names.into_iter().flatten() {
            if let Some(v) = map.get(name) {
                self.visit(file, part, v, &format!("{at}/{}", name.replace('~', "~0").replace('/', "~1")));
            }
        }
    }
}
