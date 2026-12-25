// Minimal event reader for OOXML parts. No DTD, no entities beyond the five
// predefined and character references, no external resolution, bounded depth.
import { fail } from "./kit.mjs";

const NAMED = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" };
export function unescapeXml(s) {
  return s.replace(/&([^;&\s]{0,12});?/g, (m, n) => {
    if (!m.endsWith(";")) fail("xml_malformed", "bare ampersand");
    if (Object.hasOwn(NAMED, n)) return NAMED[n];
    const c = /^#x([0-9a-fA-F]{1,6})$/.exec(n); const d = /^#([0-9]{1,7})$/.exec(n);
    const cp = c ? parseInt(c[1], 16) : d ? Number(d[1]) : NaN;
    if (!(cp > 0 && cp <= 0x10ffff) || (cp >= 0xd800 && cp <= 0xdfff)) fail("xml_entity_refused");
    return String.fromCodePoint(cp);
  });
}
/** Calls on.open(localName, attrs), on.close(localName), on.text(string). */
export function readXml(text, on, { max_depth = 256, max_events = 5_000_000 } = {}) {
  if (/<!DOCTYPE|<!ENTITY/i.test(text)) fail("xml_doctype_refused");
  const stack = []; let i = 0, events = 0;
  const local = (n) => n.slice(n.indexOf(":") + 1);
  while (i < text.length) {
    if (++events > max_events) fail("xml_too_large");
    const lt = text.indexOf("<", i);
    if (lt !== i) {
      const chunk = text.slice(i, lt < 0 ? text.length : lt);
      if (stack.length) on.text?.(unescapeXml(chunk)); else if (chunk.replace(/^\ufeff/, "").trim()) fail("xml_malformed", "text outside root");
      if (lt < 0) break;
      i = lt; continue;
    }
    if (text.startsWith("<!--", i)) { const e = text.indexOf("-->", i + 4); if (e < 0) fail("xml_malformed"); i = e + 3; continue; }
    if (text.startsWith("<![CDATA[", i)) { const e = text.indexOf("]]>", i + 9); if (e < 0 || !stack.length) fail("xml_malformed"); on.text?.(text.slice(i + 9, e)); i = e + 3; continue; }
    if (text.startsWith("<?", i)) { const e = text.indexOf("?>", i + 2); if (e < 0) fail("xml_malformed"); i = e + 2; continue; }
    const re = /<(\/?)([A-Za-z_][\w.:-]{0,200})((?:\s+[A-Za-z_][\w.:-]*\s*=\s*(?:"[^"<]*"|'[^'<]*'))*)\s*(\/?)>/y;
    re.lastIndex = i;
    const m = re.exec(text);
    if (!m) fail("xml_malformed", "tag");
    i = re.lastIndex;
    if (m[1]) { if (m[3] || m[4] || stack.pop() !== m[2]) fail("xml_malformed", "close tag"); on.close?.(local(m[2])); continue; }
    const attrs = Object.create(null);
    for (const a of m[3].matchAll(/([A-Za-z_][\w.:-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')/g)) {
      if (a[1] in attrs) fail("xml_malformed", "duplicate attribute");
      attrs[a[1]] = unescapeXml(a[2] ?? a[3]);
    }
    on.open?.(local(m[2]), attrs);
    if (m[4]) on.close?.(local(m[2]));
    else { stack.push(m[2]); if (stack.length > max_depth) fail("xml_too_deep"); }
  }
  if (stack.length) fail("xml_malformed", "unclosed element");
}
