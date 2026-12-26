import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { AdapterError, type Command, type Json, parse } from "../src/index.ts";
import { ProcessTransport } from "../src/process.ts";

export const ROOT = fileURLToPath(new URL("../../../", import.meta.url));
export const EVAL = `${ROOT}native/python/eval`;
export const read = (path: string): Json => parse(readFileSync(`${ROOT}${path}`, "utf8"));
export const PYTHON = ["/usr/bin/python3", "/usr/local/bin/python3"].find((p) => existsSync(p));

export const ENV = { PYTHONPATH: EVAL, PYTHONDONTWRITEBYTECODE: "1", PATH: "/usr/bin:/bin" };
/** The neutral service of the Python evaluator. */
export const service = (): ProcessTransport => {
  assert.ok(PYTHON, "these tests need Python 3.12 or later");
  return new ProcessTransport({ program: PYTHON, args: ["-m", "dsi_eval.wire", "serve"], env: ENV });
};

const anything = (value: Json): value is Json => value !== undefined;
/** An command without a form, to look at the messages alone. */
export const any = (name: string): Command<Json, Json> => ({ name, input: anything, output: anything });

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
