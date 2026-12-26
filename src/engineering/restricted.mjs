// What a writer never sees and never changes: evaluation content and files that hold secrets. The rules are those of the code index (#9).
// The verifier still runs the tests with every file, so it can fail where the writer could not know why.
import { DEFAULT_POLICY } from "../index/policy.mjs";

const RULES = DEFAULT_POLICY.exclude.filter((r) => ["restricted-heldout", "secret-file"].includes(r.reason)).flatMap((r) => r.patterns.map((p) => new RegExp(p, "i")));
export const restricted = (path) => RULES.some((re) => re.test(path));
const without = (map) => new Map([...map].filter(([p]) => !restricted(p)));
/** The same tree without the restricted files. Their names are left out as well. */
export const writerView = (tree) => (tree === null ? null : { ...tree, files: without(tree.files), blobs: without(tree.blobs), modes: without(tree.modes) });
export const writerFiles = without;
