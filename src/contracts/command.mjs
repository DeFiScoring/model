import { readFileSync } from "node:fs";
import { EXIT, fail } from "../lib/errors.mjs";
import { CONTRACTS, problems } from "./index.mjs";

export const name = "contract";
export const summary = `Validate a JSON file: dsi contract <${CONTRACTS.join("|")}> FILE`;

export function run([kind, file, ...rest], io) {
  if (!CONTRACTS.includes(kind) || !file || rest.length) fail("usage", "expected_contract_and_file");
  let value;
  try { value = JSON.parse(readFileSync(file, "utf8")); } catch { fail("usage", "unreadable_json"); }
  const found = problems(kind, value);
  io.out(found.length ? `${found.join("\n")}\n` : "valid\n");
  return found.length ? EXIT.failed : EXIT.ok;
}
