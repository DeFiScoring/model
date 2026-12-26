import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { AdapterError, type Json, type Operation, parse } from "../src/index.ts";
import { ProcessTransport } from "../src/process.ts";

export const ROOT = fileURLToPath(new URL("../../../", import.meta.url));
export const EVAL = `${ROOT}native/python/eval`;
export const read = (path: string): Json => parse(readFileSync(`${ROOT}${path}`, "utf8"));
export const PYTHON = ["/usr/bin/python3", "/usr/local/bin/python3"].find((p) => existsSync(p));

export const peer = (mode: string, options: { maxLineChars?: number; graceMs?: number } = {}) => {
  assert.ok(PYTHON, "these tests need Python 3.12 or later");
  const args = mode === "serve" ? ["-m", "dsi_eval.wire.serve"] : [`${EVAL}/tests/wire/peer.py`, mode];
  return new ProcessTransport({ program: PYTHON, args, env: { PYTHONPATH: EVAL, PYTHONDONTWRITEBYTECODE: "1" }, ...options });
};

const anything = (value: Json): value is Json => value !== undefined;
/** An operation without a form, to look at the messages alone. */
export const any = (name: string): Operation<Json, Json> => ({ name, input: anything, output: anything });

/** Expects this code, and that nothing private is in the message. */
export async function refused(code: string, act: () => unknown): Promise<AdapterError> {
  try {
    await act();
  } catch (error) {
    assert.ok(error instanceof AdapterError, `expected ${code}, got ${String(error)}`);
    assert.equal(error.code, code);
    assert.doesNotMatch(`${error.message}${error.stack}`, /SECRET/);
    return error;
  }
  return assert.fail(`expected ${code}`);
}
