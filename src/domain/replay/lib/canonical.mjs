// The repository digest, plus a deep freeze for returned records.
export { canonical, digest, compare } from "../../../lib/canonical.mjs";
export const deepFreeze = (v) => {
  if (v && typeof v === "object" && !Object.isFrozen(v)) { Object.freeze(v); Object.values(v).forEach(deepFreeze); }
  return v;
};
