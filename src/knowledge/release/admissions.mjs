// The private log of admissions: which record was admitted by which decision, and under which context.
//
// The release gate reads it to ask the authority about each record. An entry proves nothing by itself.
import { digest, fail } from "../../intake/kit.mjs";
import { openJournal } from "../../memory/journal.mjs";
import { admissionSubject, admit, checkRecord, recordId, subjectOfRecord } from "./record.mjs";

/** The subject before #67. It did not cover family, original IDs and the instruction warning. It is only used to recognise an old decision. */
const subjectV1 = ({ candidate: c, grant, framing }) => ({ schema: "dsi.admission-subject.v1", candidate_id: c.candidate_id, citation: c.citation, passage_digest: c.passage_digest, source_state: c.source_state, access_class: c.access_class, lineage: c.lineage, grant: digest(grant), framing });
/** Which subject a decision was made for: "v2", "v1" or null. A v1 decision admits nothing. A person has to see the added fields. */
export function decisionVersion(decision, input) {
  const d = decision?.subject?.digest;
  return d === digest(admissionSubject(input)) ? "v2" : d === digest(subjectV1(input)) ? "v1" : null;
}

export function openAdmissionLog({ dir, watermark }) {
  const log = openJournal({ dir, watermark }), entries = () => log.entries().map((e, i) => ({ ...e, decision_id: i + 1 }));
  return Object.freeze({
    entries,
    next: () => log.entries().length + 1,
    /** Admitted records. A later admission of the same passage replaces the earlier one. */
    records: () => [...new Map(entries().map((e) => [e.record.record_id, e.record])).values()],
    /** The admissionOf() port of unprovenAdmissions(), from the log as it is now. */
    port() {
      const all = new Map(entries().map((e) => [`${e.record.record_id} ${e.record.data.decision_digest}`, e]));
      return (record) => { const e = all.get(`${record?.record_id} ${record?.data?.decision_digest}`); return e ? { context: e.context, decision_digest: e.record.data.decision_digest, decision_id: e.decision_id } : null; };
    },
    has: (input) => { const id = recordId(input.candidate), subject = digest(admissionSubject(input)); return entries().some((e) => e.record.record_id === id && digest(subjectOfRecord(e.record)) === subject); },
    add({ record, context }) {
      checkRecord(record);
      // The number of the decision is its position, so two writers cannot use one twice.
      log.append({ type: "admission", record, context }, (all) => all.length + 1 === record.provenance.decision_id || fail("admission_number_taken", "admit it again"));
    },
  });
}

/**
 * The parts that createAdmission() of src/authority/adapters.mjs asks for. A record is written down inside the effect of
 * the ledger. After a crash, probe() finds out whether it was, so that the decision is not used for nothing.
 * This log is for real admissions, so `simulated` in the input has no effect.
 * input also has `context` and `authors`, the registered names of the exporter and of who gave the grant.
 */
export const loggedAdmission = (log) => ({
  operation: "knowledge_admit", subjectOf: admissionSubject, authorsOf: (input) => input.authors,
  admit(input) {
    const record = admit({ ...input, simulated: false, decision_id: log.next() });
    log.add({ record, context: { ...input.context, authors: input.authors } });
    return record;
  },
  probe: (input) => (log.has(input) ? "done" : "not_done"),
});
