// Typed failures that map to the shared exit codes in contracts/exit-codes.v1.json.
import { readFileSync } from "node:fs";

const table = JSON.parse(readFileSync(new URL("../../contracts/exit-codes.v1.json", import.meta.url), "utf8"));
export const EXIT = Object.freeze(Object.fromEntries(Object.entries(table.codes).map(([k, v]) => [k, v.exit])));

export class DsiError extends Error {
  /**
   * @param {keyof typeof EXIT} kind exit-code class
   * @param {string} code stable snake_case reason, safe to log
   * @param {string} [detail] human text, must not contain secrets or raw input
   */
  constructor(kind, code, detail = "") {
    super(detail ? `${code}: ${detail}` : code);
    if (!Object.hasOwn(EXIT, kind)) throw new TypeError(`unknown exit kind ${kind}`);
    this.name = "DsiError";
    this.kind = kind;
    this.code = code;
    this.exit = EXIT[kind];
  }
}
export const fail = (kind, code, detail) => { throw new DsiError(kind, code, detail); };
