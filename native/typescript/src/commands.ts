/** The commands that this package can name today. Another session adds its own next to its native command (#109, #119, #121). */
import type { Command } from "./client.ts";
import { type ContractName, isContractName } from "./contracts.ts";
import type { Json, JsonObject } from "./json.ts";
import { isDigest } from "./protocol.ts";

const only = (v: Json, ...keys: string[]): v is JsonObject =>
  typeof v === "object" &&
  v !== null &&
  !Array.isArray(v) &&
  Object.keys(v).length === keys.length &&
  keys.every((k) => Object.hasOwn(v, k));

/** The canonical text and the digest that the native side computes for a document. */
export const canonicalDigest: Command<{ readonly text: string }, { readonly canonical: string; readonly digest: string }> = {
  name: "canonical.digest",
  input: (v): v is { readonly text: string } => only(v, "text") && typeof v["text"] === "string",
  output: (v): v is { readonly canonical: string; readonly digest: string } =>
    only(v, "canonical", "digest") && typeof v["canonical"] === "string" && isDigest(v["digest"]),
};

const PROBLEM = /^(?:schema:\/[^\n]*:[A-Za-z ]+|rule:[a-z][a-z0-9_]*)$/;

/** All problems of a contract, with the rules between fields that this package does not know. */
export const contractProblems: Command<{ readonly contract: ContractName; readonly value: Json }, readonly string[]> = {
  name: "contract.problems",
  input: (v): v is { readonly contract: ContractName; readonly value: Json } =>
    only(v, "contract", "value") && isContractName(v["contract"]),
  output: (v): v is readonly string[] => Array.isArray(v) && v.every((p: Json) => typeof p === "string" && PROBLEM.test(p)),
};
