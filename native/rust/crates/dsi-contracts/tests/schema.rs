//! A schema that the validator does not understand completely is refused.
#![allow(clippy::unwrap_used, clippy::panic)]
use dsi_contracts::schema::Registry;
use serde_json::json;

fn code(schema: &str) -> String {
    Registry::new(&[("a.json", schema)]).err().map(|e| e.code).unwrap_or_default()
}

#[test]
fn what_is_not_supported_is_refused() {
    for (schema, want) in [
        (r#"{"type":"object","format":"date"}"#, "schema_keyword_not_supported"),
        (r#"{"properties":{"a":{"not":{}}}}"#, "schema_keyword_not_supported"),
        (r#"{"additionalProperties":{"type":"string"}}"#, "schema_not_supported"),
        (r#"{"type":["string","null"]}"#, "schema_not_supported"),
        (r#"{"$ref":"b.json"}"#, "schema_not_supported"),
        (r##"{"$ref":"#/$defs/a"}"##, "schema_not_supported"),
        (r#"{"pattern":"^(?=a)"}"#, "schema_pattern_not_supported"),
        (r#"{"items":true}"#, "schema_not_supported"),
        (r#"{"maxLength":-1}"#, "schema_not_supported"),
    ] {
        assert_eq!(code(schema), want, "{schema}");
    }
    assert_eq!(Registry::new(&[]).unwrap().problems("a.json", &json!(1)).unwrap_err().code, "schema_unknown");
}

#[test]
fn a_pointer_is_escaped() {
    let r = Registry::new(&[("a.json", r#"{"properties":{"a/b~c":{"type":"null"}}}"#)]).unwrap();
    assert_eq!(r.problems("a.json", &json!({"a/b~c": 1})).unwrap().into_iter().collect::<Vec<_>>(), ["schema:/a~1b~0c:type"]);
}
