// One narrow adapter per service. Each builds the request from the service's
// own facts, runs the service call as the effect, and says how to find out
// what happened. The role-specific checks of each service still run.
//
// The modules of other owners are passed in and not imported, so this module
// adds no dependency on them.
import { digest } from '../lib/canonical.mjs';
import { DsiError } from '../lib/errors.mjs';
import { requestBinding } from '../../policy/capabilities/broker.mjs';
import { receiptProblem } from '../review/receipt.mjs';
import { MockGitHub } from '../review/mock-github.mjs';
import { submitDraft } from '../review/submit.mjs';
import { candidateDigest } from '../review/candidate.mjs';
import { buildBundle } from '../review/bundle.mjs';

const stop = (code) => { throw new DsiError('refused', code); };
const iso = (ms) => new Date(ms).toISOString();

/** The request that a person signs to let this exact bundle out as a draft. */
export function submissionRequest({ bundle, parts, permission, issue }) {
  const { author, verifier } = parts.envelope.receipt;
  return {
    operation: 'pr_submit', audience: 'review', purpose: permission.purpose, actor: permission.actor.id, task_id: permission.task_id, issue, repo: bundle.repo, revision: bundle.base_sha,
    input_digest: bundle.bundle_digest, patch_digest: candidateDigest(parts.candidate), subject: { kind: 'permission', digest: requestBinding(permission) }, authors: [author.id, verifier.id],
  };
}
/** broker must use ledger.brokerApprovals(). One envelope then covers the ledger and the broker. Mock transport only. */
export async function submitBundle({ ledger, envelope, issue, now, faults, ...args }) {
  const { parts, permission, transport, verifiers } = args;
  if (!(transport instanceof MockGitHub)) return { status: 'refused', code: 'live_transport_disabled' };
  const bundle = buildBundle(parts, { verifiers, now }); const head = [bundle.repo, bundle.head_branch];
  if (!bundle.ready) return { status: 'refused', code: 'bundle_not_ready' };
  return ledger.run(envelope, submissionRequest({ bundle, parts, permission, issue }), {
    scope: 'simulated',
    perform: ({ check }) => { const why = check(); if (why) stop(why); return submitDraft({ ...args, now, bundle_digest: bundle.bundle_digest, approval: envelope }); },
    // The mock answers at once and completely. A real service can lag, and then an empty answer proves nothing.
    probe: async () => ((await transport.findByHead(...head)).some((p) => p.bundle_digest === bundle.bundle_digest) ? 'done' : 'not_done'),
  }, { faults });
}

/**
 * Knowledge release (#8) and engineering memory (#27). admit(input) is the module's own admission function and
 * subjectOf(input) its own subject. authorsOf(input) gives the registered names of everyone who made or granted the
 * material. probe(input) tells after a failure whether something was stored; without it the outcome is unknown.
 * context: { purpose, actor, task_id, issue, repo, revision }
 */
export function createAdmission({ ledger, operation, admit, subjectOf, authorsOf, probe = null }) {
  const audience = { knowledge_admit: 'knowledge', experience_admit: 'memory' }[operation] ?? stop('operation_unknown');
  const requestFor = (input, context) => { const d = digest(subjectOf(input)); return { operation, audience, ...context, input_digest: d, patch_digest: null, subject: { kind: 'evidence', digest: d }, authors: authorsOf(input) }; };
  return Object.freeze({
    requestFor,
    admit: (input, envelope, context) => ledger.run(envelope, requestFor(input, context), { scope: 'local', perform: ({ decision }) => admit({ ...input, decision }), probe: () => probe?.(input) }),
  });
}

/**
 * The engineering scheduler (#16). openStore(authenticate) opens its task store with this module's check. The store
 * accepts an envelope only during a call below, because only then is the task known that the envelope must name.
 * verifiers: { [id]: { role, kind, public_key } } for receipts. host: { actor, purpose, issueOf(task_id) }
 */
export function createScheduler({ ledger, openStore, verifiers, host }) {
  let allowed = null;
  const store = openStore((envelope, { purpose }) => {
    if (allowed === null) stop('authenticator_context_missing');
    if (purpose === 'receipt') { const why = receiptProblem(envelope, verifiers); return why ? stop(why) : envelope.receipt; }
    return digest(envelope) === allowed.envelope ? allowed.decision : stop('envelope_not_authorized');
  });
  // Synchronous on purpose: no other call can see this context.
  const within = (envelope, decision, fn) => { allowed = { envelope: digest(envelope), decision }; try { return fn(); } finally { allowed = null; } };
  const base = (task) => ({ audience: 'scheduler', purpose: host.purpose, actor: host.actor, task_id: task.id, issue: host.issueOf(task.id), repo: task.target.repo, revision: task.target.base_sha });
  const candidateOf = (id, task) => ({ kind: task.mode === 'write' ? 'patch' : 'evidence', digest: store.candidate(id)?.digest ?? null });
  // From the store's own history, so a caller cannot leave an author out.
  const authorsOf = (id) => { const ids = [...new Set(store.events(id).filter((e) => ['leased', 'started', 'candidate_sealed'].includes(e.type)).map((e) => e.actor))]; return ids.length ? ids : [host.actor]; };
  const patchOf = (task, subject) => (task.mode === 'write' && subject.kind === 'patch' ? subject.digest : null);

  function reviewRequest(id, kind, receipt = null) {
    const task = store.get(id); const subject = candidateOf(id, task);
    if (!subject.digest) stop('nothing_to_review');
    return { operation: 'task_review', ...base(task), input_digest: digest({ kind, candidate: subject.digest, receipt: receipt ? digest(receipt) : null }), patch_digest: patchOf(task, subject), subject, authors: authorsOf(id) };
  }
  function resolveRequest(id, effects = {}) {
    const task = store.get(id); const sealed = candidateOf(id, task); const subject = sealed.digest ? sealed : { kind: 'task', digest: digest(task) };
    // The statement about unfinished writes is part of what the person signs.
    return { operation: 'task_resolve', ...base(task), input_digest: digest({ subject, state: digest(task), effects }), patch_digest: patchOf(task, subject), subject, authors: authorsOf(id) };
  }
  function adoptRequest(context) {
    const d = digest(store.rollback() ?? stop('nothing_was_restored'));
    return { operation: 'store_adopt', audience: 'scheduler', purpose: host.purpose, actor: host.actor, ...context, input_digest: d, patch_digest: null, subject: { kind: 'evidence', digest: d } };
  }
  const now = () => iso(ledger.authority.meta().last_seen_ms);
  const run = (envelope, request, fn, probe) => ledger.run(envelope, request, { scope: 'local', perform: ({ decision }) => within(envelope, decision, () => fn(now())), probe });
  return Object.freeze({
    store, reviewRequest, resolveRequest, adoptRequest,
    review: (id, kind, { envelope, receipt = null }) => run(envelope, reviewRequest(id, kind, receipt), (at) => store.review(id, kind, { decision: envelope, receipt }, at),
      () => (store.reviews(id).some((r) => r.kind === kind && digest(r.decision) === digest(envelope)) ? 'done' : 'not_done')),
    resolve(id, { envelope, effects = {} }) {
      const before = store.events(id).length;
      return run(envelope, resolveRequest(id, effects), (at) => store.resolve(id, envelope, at, { effects }), () => (store.events(id).length > before ? 'done' : 'not_done'));
    },
    adopt: (envelope, context) => run(envelope, adoptRequest(context), (at) => store.adoptRestored(envelope, at), () => (store.rollback() ? 'not_done' : 'done')),
  });
}

/**
 * The hosted fallback stub. hosted is createHosted() with a stub transport and consentSubject its own subject. The
 * ledger adds what the stub keeps only in memory: that a consent was used, also after a restart.
 */
export function createHostedGate({ ledger, hosted, consentSubject }) {
  const requestFor = (request, context) => { const d = digest(consentSubject(request)); return { operation: 'hosted_send', audience: 'hosted', ...context, input_digest: d, patch_digest: null, subject: { kind: 'permission', digest: d } }; };
  return Object.freeze({
    requestFor,
    async send(request, envelope, context, options) {
      let sent = null;
      const out = await ledger.run(envelope, requestFor(request, context), {
        scope: 'simulated',
        async perform({ check, decision }) {
          const why = check(); if (why) { sent = false; stop(why); }
          const r = await hosted.send(request, { ...options, decision, at: iso(ledger.authority.meta().last_seen_ms) });
          ({ sent } = r);
          // A reply that broke its limits still means that the data left.
          if (!r.ok && !r.sent) stop(r.code);
          if (r.ok !== true && ['provider_timeout', 'provider_unavailable'].includes(r.code)) stop(r.code);
          return r;
        },
        probe: () => (sent === false ? 'not_done' : 'unknown'),
      });
      return out;
    },
  });
}

/** Receipts and signed reviews use keys that belong to one person or tool. This derives them from the trust policy. */
export function directKeys(trust, now) {
  const out = {};
  for (const iss of Object.values(trust.policy.issuers)) {
    if (iss.principals.length !== 1) continue;
    const [id] = iss.principals; const who = trust.principal(id);
    const k = iss.keys.map((x) => trust.keyOf(x.keyid)).find((x) => x.status === 'active' && now >= x.from && now < x.to);
    if (k && who.status === 'active' && who.roles.length === 1) out[id] = { role: who.roles[0], kind: who.kind, public_key: k.key.export({ type: 'spki', format: 'pem' }) };
  }
  return out;
}
