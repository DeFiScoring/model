// Reply instructions appended to every prompt. They are boilerplate, so the
// contamination scan removes exactly these texts before it compares cases.
export const REPAIR_NOTE = "Return the complete new text of every file you change, as {\"files\": {\"path\": \"text\"}}. Do not add files or dependencies. Existing behaviour that the issue does not mention must stay the same.";
export const ANSWER_NOTE = "Reply with one JSON object: {\"answer\": {…}} holding exactly the listed fields, or {\"abstain\": \"<reason>\"} where the task allows it. A decimal(n) field is a string with exactly n decimals. Lists are in ascending text order unless the task says otherwise.";
export const withoutNotes = (prompt) => [REPAIR_NOTE, ANSWER_NOTE].reduce((s, n) => s.replace(`\n\n${n}`, ""), prompt);
