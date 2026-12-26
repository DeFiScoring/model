// Secret detection and redaction.
//
// Class and disposition names follow the website contract intel-redaction/2
// (tools/intel/contracts/redaction.v1.json at a76ae67c) so records can cross
// between the two systems. The implementation is separate: that module is
// provisional upstream and stays there. Added here: a secret wrapped across
// lines, and a secret inside a base64, hex or percent-encoded run.
//
// Redaction lowers the harm of a leak. It is not a boundary: an encoding this
// module does not know passes through. The boundary is that sandboxes and
// agent sessions never receive a real credential.
export const CLASSES = Object.freeze(['ci-public', 'ci-internal', 'restricted', 'customer-data']);
const rank = (c) => CLASSES.indexOf(c);

// Hostile text gets here, so no pattern may start over at every character of a long run.
const DETECTORS = [
  ['private_key', 'restricted', /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)/g],
  ['github_token', 'restricted', /(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{30,255}|github_pat_[A-Za-z0-9_]{20,255})/g],
  ['aws_access_key_id', 'restricted', /(?<![A-Za-z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])/g],
  ['slack_token', 'restricted', /(?<![A-Za-z0-9])xox[abeoprs]-[A-Za-z0-9-]{10,}/g],
  ['stripe_key', 'restricted', /(?<![A-Za-z0-9])(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}/g],
  ['google_api_key', 'restricted', /(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}/g],
  ['npm_token', 'restricted', /(?<![A-Za-z0-9])npm_[A-Za-z0-9]{36}/g],
  ['anthropic_key', 'restricted', /(?<![A-Za-z0-9])sk-ant-[A-Za-z0-9_-]{16,}/g],
  ['jwt', 'restricted', /(?<![A-Za-z0-9])eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}/g],
  ['url_credentials', 'restricted', /([a-z][a-z0-9+.-]{1,15}:\/\/)[^\s/@:"']+:[^\s/@"']+@/gi],
  ['authorization_header', 'restricted', /(authorization["']?\s*[:=]\s*["']?(?:bearer|basic|token)?\s*|\bbearer\s+)[A-Za-z0-9._~+/=-]{12,}/gi],
  ['secret_assignment', 'restricted', /((?:secret|token|passw(?:or)?d|passphrase|pwd|api[_-]?key|access[_-]?key|private[_-]?key|credential|mnemonic)[A-Za-z0-9_.-]{0,256}["']?\s*[:=]\s*["']?)(?!\[REDACTED:)[^\s"',;]{6,}/gi],
  ['evm_private_key', 'restricted', /(?<![0-9A-Za-z])0x[0-9a-fA-F]{64}(?![0-9A-Za-z])/g],
  ['email', 'customer-data', /(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}/g,
    (m) => /@(?:[a-z0-9-]+\.)*(?:example\.(?:com|org|net)|example|invalid|test|localhost)$/i.test(m)],
  ['wallet_address', 'ci-internal', /(?<![0-9A-Za-z])0x[0-9a-fA-F]{40}(?![0-9A-Za-z])/g],
];

const mark = (id) => `[REDACTED:${id}]`;

function pass(text, findings) {
  let out = text;
  for (const [id, cls, re, allow] of DETECTORS) {
    out = out.replace(re, (m, ...groups) => {
      if (allow?.(m)) return m;
      findings.push({ detector: id, class: cls });
      return (typeof groups[0] === 'string' ? groups[0] : '') + mark(id);
    });
  }
  return out;
}

const hasSecret = (text) => {
  const f = [];
  pass(text, f);
  return f.some((x) => x.class === 'restricted');
};

/** redact(text) → { text, class, findings }. Findings never carry the value. */
export function redact(input) {
  if (typeof input !== 'string') throw new TypeError('redact needs a string');
  const findings = [];
  let text = pass(input, findings);
  // Base64 runs whose decoded text holds a secret (one layer).
  text = text.replace(/[A-Za-z0-9+/_-]{24,}={0,2}/g, (m) => {
    const decoded = Buffer.from(m.replaceAll('-', '+').replaceAll('_', '/'), 'base64').toString('latin1');
    if (!hasSecret(decoded)) return m;
    findings.push({ detector: 'encoded_secret', class: 'restricted' });
    return mark('encoded_secret');
  });
  // The same for hex, which can begin at an odd place, and for percent signs.
  text = text.replace(/[0-9A-Fa-f]{24,}/g, (m) => {
    if (![0, 1].some((i) => hasSecret(Buffer.from(m.slice(i, m.length - ((m.length - i) % 2)), 'hex').toString('latin1')))) return m;
    findings.push({ detector: 'encoded_secret', class: 'restricted' });
    return mark('encoded_secret');
  });
  text = text.replace(/[^\s"'<>]+/g, (m) => {
    let decoded = m;
    for (let i = 0; i < 3 && /%[0-9A-Fa-f]{2}/.test(decoded); i++) {
      decoded = decoded.replace(/%([0-9A-Fa-f]{2})/g, (_, h) => String.fromCharCode(parseInt(h, 16)));
      if (!hasSecret(decoded)) continue;
      findings.push({ detector: 'encoded_secret', class: 'restricted' });
      return mark('encoded_secret');
    }
    return m;
  });
  // A token split by a line break: only prefixed formats, which cannot be
  // formed by joining ordinary words.
  text = text.replace(/(?:gh[pousr]_|github_pat_|npm_|sk-ant-|AKIA|ASIA)[A-Za-z0-9_-]{0,300}(?:[^\S\n]*\n\s*[A-Za-z0-9_-]{1,300}){1,4}/g, (m) => {
    if (!hasSecret(m.replace(/\s+/g, ''))) return m;
    findings.push({ detector: 'split_secret', class: 'restricted' });
    return mark('split_secret');
  });
  const cls = findings.reduce((a, f) => (rank(f.class) > rank(a) ? f.class : a), 'ci-public');
  return { text, class: cls, findings };
}

/** Redact every string of a JSON value, keys included. */
export function redactValue(v, depth = 0) {
  if (depth > 32) return mark('too_deep');
  if (typeof v === 'string') return redact(v).text;
  if (Array.isArray(v)) return v.map((x) => redactValue(x, depth + 1));
  if (v && typeof v === 'object') {
    return Object.fromEntries(Object.entries(v).map(([k, x]) => [redact(k).text, redactValue(x, depth + 1)]));
  }
  return v;
}
