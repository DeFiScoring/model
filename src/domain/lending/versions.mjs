// Which releases have a reference here. A release that is not listed is refused.
// "Close enough" is not an answer: rounding, limits and even the state of a
// position differ between releases.
import { deepFreeze } from "../replay/lib/canonical.mjs";
import { PROFILES } from "./profiles.mjs";
import { METHOD as COMET } from "./comet.mjs";
import { METHOD as MORPHO } from "./morpho.mjs";

export const VERSIONS = deepFreeze({
  ...Object.fromEntries(Object.keys(PROFILES).map((id) => [id, { supported: true, method: "reconstruct" }])),
  "compound-v3@extended-asset-list": { supported: true, method: COMET.id },
  "morpho-blue@1.0.0": { supported: true, method: MORPHO.id },
  "aave-v2": { supported: false, reason: "source_not_read" },
  "aave-v4": { supported: false, reason: "source_not_read" },
  "compound-v2": { supported: false, reason: "source_not_read" },
  "compound-v3@asset-list-of-15": { supported: false, reason: "not_compared_with_the_release_read" },
});
/** The method of a release, or a refusal that says why. */
export function methodFor(release) {
  if (!Object.hasOwn(VERSIONS, release)) return { supported: false, reason: "unknown_release" };
  return VERSIONS[release];
}
