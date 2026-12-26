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
  const bundle = buildBundle(parts, { verifiers, now, withdrawn: (id, key) => args.broker.withdrawn(id, key) }); const head = [bundle.repo, bundle.head_branch];
  if (!bundle.ready) return { status: 'refused', code: 'bundle_not_ready' };
  return ledger.run(envelope, submissionRequest({ bundle, parts, permission, issue }), {
    scope: 'simulated',
    perform: ({ check }) => { const why = check(); if (why) stop(why); return submitDraft({ ...args, identityOf: ledger.trust.identityOf, now, bundle_digest: bundle.bundle_digest, approval: envelope }); },
    // The mock answers at once and completely. A real service can lag, and then an empty answer proves nothing.
    probe: async () => ((await transport.findByHead(...head)).some((p) => p.bundle_digest === bundle.bundle_digest) ? 'done' : 'not_done'),
  }, { faults });
}

/** What the task store writes down when a person has settled a task. */
const SETTLED = ['human_returned', 'human_approved', 'human_denied'];

/** Lets an envelope through only during one synchronous call, and only the one that the ledger has just accepted. */
function doorway() {
  let allowed = null;
  return {
    open: () => allowed,
    within(value, fn) { allowed = value; try { return fn(); } finally { allowed = null; } },
  };
}

/**
 * Knowledge release (#8) and engineering memory (#27). admit(input) is the module's own admission function and
 * subjectOf(input) its own subject. authorsOf(input) gives the registered names of everyone who made or granted the
 * material. probe(input) tells after a failure whether something was stored; without it the outcome is unknown.
 * ready(input) can name a reason to refuse, for example a rights grant that nobody signed. It is asked before the
 * decision is used and again right before the effect.
 * admit() receives the envelope and `authenticate`, and has to ask it. A service that takes its check when it is opened,
 * like the memory store, gets the `authenticate` of the returned object there. Any other call of that check is refused,
 * and so is an admission that never asked.
 * context: { purpose, actor, task_id, issue, repo, revision }
 */
export function createAdmission({ ledger, operation, admit, subjectOf, authorsOf, probe = null, ready = () => null }) {
  const audience = { knowledge_admit: 'knowledge', experience_admit: 'memory' }[operation] ?? stop('operation_unknown');
  const requestFor = (input, context) => { const d = digest(subjectOf(input)); return { operation, audience, ...context, input_digest: d, patch_digest: null, subject: { kind: 'evidence', digest: d }, authors: authorsOf(input) }; };
  const door = doorway();
  const authenticate = (envelope, { purpose, subject }) => {
    const a = door.open(); if (a === null) stop('authenticator_context_missing');
    if (purpose !== operation || digest(envelope) !== a.envelope || digest(subject) !== a.subject) stop('envelope_not_authorized');
    a.confirm(); a.asked = true; return a.decision;
  };
  return Object.freeze({
    requestFor, authenticate,
    async admit(input, envelope, context) {
      const why = ready(input); if (why) return { status: 'refused', code: why };
      let started = false; const request = requestFor(input, context);
      const perform = async ({ decision, confirm }) => {
        const now = ready(input); if (now) stop(now); started = true;
        const visit = { envelope: digest(envelope), subject: request.input_digest, decision, confirm, asked: false };
        const out = await door.within(visit, () => admit({ ...input, decision: envelope, authenticate }));
        // The service took the material without checking who decided. That must not be recorded as a signed admission.
        return visit.asked ? out : stop('authentication_missing');
      };
      return ledger.run(envelope, request, { scope: 'local', perform, asks: true, probe: () => (started ? probe?.(input) : 'not_done') });
    },
  });
}

/**
 * Rights grants (#8). A grant names two people as plain text. Here the reviewer it names has to sign it, and both have
 * to be registered: personOf(name) gives the registered name or null. The grant is then usable until somebody withdraws
 * the reviewer, the key or the decision. checkGrant is the module's own check.
 */
export function createRights({ ledger, checkGrant, personOf }) {
  const registered = (name) => { const id = personOf(name); return id !== null && ledger.trust.principal(id) ? id : stop('person_not_registered'); };
  const requestFor = (grant, context) => { const d = digest(checkGrant(grant)); return { operation: 'rights_grant', audience: 'knowledge', ...context, input_digest: d, patch_digest: null, subject: { kind: 'evidence', digest: d }, authors: [registered(grant.granted_by)] }; };
  return Object.freeze({
    requestFor,
    /** Keep the request beside the grant. It is the reference to the record and proves nothing by itself. */
    async grant(grant, envelope, context) {
      const request = requestFor(grant, context); const reviewer = registered(grant.reviewer);
      const out = await ledger.run(envelope, request, { scope: 'local', perform: ({ decision }) => (decision.decided_by.id === reviewer ? { grant: request.input_digest } : stop('signer_is_not_the_named_reviewer')), probe: () => 'not_done' });
      return { ...out, request };
    },
    /** Null when this exact grant was signed and still stands. */
    problem(grant, request) {
      if (request?.operation !== 'rights_grant' || request.input_digest !== digest(grant)) return 'grant_not_signed';
      const why = ledger.standing(request); return why === 'not_recorded' ? 'grant_not_signed' : why;
    },
  });
}

/**
 * Research gaps (#30). open(authenticate) opens the queue with this check. authorsOf(gap, record_ids) names everyone
 * who made the records that are meant to answer the gap. context as in createAdmission.
 */
export function createResearch({ ledger, open, closureSubject, authorsOf }) {
  const door = doorway();
  const queue = open((envelope, { purpose, subject }) => {
    const a = door.open(); if (a === null) stop('authenticator_context_missing');
    if (purpose !== 'gap_close' || digest(envelope) !== a.envelope || digest(subject) !== a.subject) stop('envelope_not_authorized');
    a.confirm(); a.asked = true; return a.decision;
  });
  const at = () => iso(ledger.authority.meta().last_seen_ms);
  const closedWith = (gap_id, record_ids) => queue.list({ at: at(), status: 'closed' }).some((i) => i.gap.id === gap_id && digest([...i.record_ids].sort()) === digest([...record_ids].sort()));
  const requestFor = ({ gap_id, record_ids }, context) => {
    // A closed gap keeps its request, so a repeated delivery finds the record instead of an error.
    const item = ['open', 'covered', 'closed'].flatMap((status) => queue.list({ at: at(), status })).find((i) => i.gap.id === gap_id) ?? stop('gap_not_open');
    const d = digest(closureSubject(item.gap, record_ids));
    return { operation: 'gap_close', audience: 'research', ...context, input_digest: d, patch_digest: null, subject: { kind: 'evidence', digest: d }, authors: authorsOf(item.gap, record_ids) };
  };
  return Object.freeze({
    queue, requestFor,
    close(input, envelope, context) {
      const request = requestFor(input, context);
      return ledger.run(envelope, request, {
        scope: 'local', asks: true, perform: ({ decision, confirm }) => {
          const visit = { envelope: digest(envelope), subject: request.input_digest, decision, confirm, asked: false };
          door.within(visit, () => queue.close({ ...input, decision: envelope, at: at() }));
          return visit.asked ? { closed: input.gap_id } : stop('authentication_missing');
        },
        probe: () => (closedWith(input.gap_id, input.record_ids) ? 'done' : 'not_done'),
      });
    },
  });
}

/**
 * The engineering scheduler (#16). openStore(authenticate) opens its task store with this module's check. The store
 * accepts an envelope only during a call below, because only then is the task known that the envelope must name.
 * returnSubject(task, effects): what that store wants a person to sign for a stopped task. Pass its own export if it has one.
 * verifiers: { [id]: { role, kind, public_key } } for receipts. host: { actor, purpose, issueOf(task_id) }
 */
export function createScheduler({ ledger, openStore, verifiers, host, returnSubject = (task) => task }) {
  let allowed = null;
  const store = openStore((envelope, { purpose }) => {
    if (allowed === null) stop('authenticator_context_missing');
    if (purpose === 'receipt') {
      const why = receiptProblem(envelope, verifiers); if (why) stop(why);
      const { id } = envelope.receipt.verifier; const { key_id } = verifiers[id]; const { authority, trust } = ledger;
      if ((key_id && authority.isRevoked('signing-key', key_id)) || trust.aliasesOf(id).some((n) => authority.isRevoked('actor', n))) stop('verifier_withdrawn');
      return envelope.receipt;
    }
    if (digest(envelope) !== allowed.envelope) stop('envelope_not_authorized');
    allowed.confirm(); allowed.asked = true; return allowed.decision;
  });
  // Synchronous on purpose: no other call can see this context.
  // The store compares names. Two names of one person are still one reviewer.
  const newReviewer = (id, kind, by) => { if (store.reviews(id).some((r) => r.kind !== kind && ledger.trust.identityOf(r.reviewer) === ledger.trust.identityOf(by))) stop('reviewer_counted_twice'); };
  const within = (envelope, { decision, confirm }, fn) => {
    const mine = { envelope: digest(envelope), decision, confirm, asked: false }; allowed = mine;
    try { const out = fn(); return mine.asked ? out : stop('authentication_missing'); } finally { allowed = null; }
  };
  // The store refuses before it commits, so after a refusal nothing of this call is there, whatever others did meanwhile.
  const watched = (fn) => { const seen = { refused: false }; return { seen, fn: (...a) => { try { return fn(...a); } catch (e) { seen.refused = e?.kind === 'refused'; throw e; } } }; };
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
    const task = store.get(id); const sealed = candidateOf(id, task); const subject = sealed.digest ? sealed : { kind: 'task', digest: digest(returnSubject(task, effects)) };
    // Whoever reviewed does not settle the disagreement either, under any name. The authority compares identities.
    const judged = [...new Set([...authorsOf(id), ...store.reviews(id).map((r) => r.reviewer)])];
    // The statement about unfinished writes is part of what the person signs.
    return { operation: 'task_resolve', ...base(task), input_digest: digest({ subject, state: digest(task), effects }), patch_digest: patchOf(task, subject), subject, authors: judged };
  }
  function adoptRequest(context) {
    const d = digest(store.rollback() ?? stop('nothing_was_restored'));
    return { operation: 'store_adopt', audience: 'scheduler', purpose: host.purpose, actor: host.actor, ...context, input_digest: d, patch_digest: null, subject: { kind: 'evidence', digest: d } };
  }
  const now = () => iso(ledger.authority.meta().last_seen_ms);
  const run = (envelope, request, fn, probe) => ledger.run(envelope, request, { scope: 'local', asks: true, perform: (x) => within(envelope, x, () => fn(now(), x.decision)), probe });
  return Object.freeze({
    store, reviewRequest, resolveRequest, adoptRequest,
    review: (id, kind, { envelope, receipt = null }) => run(envelope, reviewRequest(id, kind, receipt), (at, decision) => { newReviewer(id, kind, decision.decided_by.id); return store.review(id, kind, { decision: envelope, receipt }, at); },
      () => (store.reviews(id).some((r) => r.kind === kind && digest(r.decision) === digest(envelope)) ? 'done' : 'not_done')),
    resolve(id, { envelope, effects = {} }) {
      const before = store.events(id).length; const w = watched((at, decision) => { w.seen.at = at; w.seen.by = decision.decided_by.id; return store.resolve(id, envelope, at, { effects }); });
      // Only a settlement by this signer in this moment is this one. Somebody else can have settled the task meanwhile.
      return run(envelope, resolveRequest(id, effects), w.fn, () => (!w.seen.refused && store.events(id).slice(before).some((e) => SETTLED.includes(e.type) && e.actor === w.seen.by && e.at === w.seen.at) ? 'done' : 'not_done'));
    },
    // The store does not say who adopted it. If this call failed without a refusal, a person has to say how it ended.
    adopt(envelope, context) { const w = watched((at) => store.adoptRestored(envelope, at)); return run(envelope, adoptRequest(context), w.fn, () => (w.seen.refused || store.rollback() ? 'not_done' : 'unknown')); },
  });
}

/**
 * The hosted fallback stub. open(guard) returns createHosted({ transport: guard(stub), ... }) and consentSubject is its
 * own subject. The ledger adds what the stub keeps only in memory: that a consent was used, also after a restart. The
 * guarded transport carries nothing outside send(), so a direct call with an unsigned decision reaches nobody.
 */
export function createHostedGate({ ledger, open, consentSubject }) {
  const door = doorway();
  // One consent carries one call. The service decides what is in it; the gate cannot read that.
  const guard = (transport) => Object.freeze({ stub: transport?.stub === true, send(x) { const a = door.open(); if (a === null) stop('authenticator_context_missing'); if (a.used) stop('consent_already_used'); a.used = true; return transport.send(x); } });
  const hosted = open(guard);
  const requestFor = (request, context) => { const d = digest(consentSubject(request)); return { operation: 'hosted_send', audience: 'hosted', ...context, input_digest: d, patch_digest: null, subject: { kind: 'permission', digest: d } }; };
  return Object.freeze({
    requestFor, hosted,
    async send(request, envelope, context, options) {
      let sent = null;
      const out = await ledger.run(envelope, requestFor(request, context), {
        scope: 'simulated',
        async perform({ check, decision }) {
          const why = check(); if (why) { sent = false; stop(why); }
          const r = await door.within({ used: false }, () => hosted.send(request, { ...options, decision, at: iso(ledger.authority.meta().last_seen_ms) }));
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

/**
 * Receipts and signed reviews use keys that belong to one person or tool. This derives them from the trust policy. Each
 * entry names its key, so that broker.withdrawn(name, key_id) also finds a key that was withdrawn since.
 */
export function directKeys(trust, now) {
  const out = {};
  for (const iss of Object.values(trust.policy.issuers)) {
    if (iss.principals.length !== 1) continue;
    const [id] = iss.principals; const who = trust.principal(id);
    const k = iss.keys.map((x) => trust.keyOf(x.keyid)).find((x) => x.status === 'active' && now >= x.from && now < x.to);
    if (k && who.status === 'active' && who.roles.length === 1) out[id] = { role: who.roles[0], kind: who.kind, key_id: k.keyid, public_key: k.key.export({ type: 'spki', format: 'pem' }) };
  }
  return out;
}
