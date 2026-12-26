/** The operations that this package can name today. Another session adds its own next to its native command (#109, #119, #121). */
import type { Operation } from "./client.ts";
import { type ContractName, isContractName } from "./contracts.ts";
import type { Json, JsonObject } from "./json.ts";
import { isDigest } from "./protocol.ts";

const isObject = (v: Json): v is JsonObject => typeof v === "object" && v !== null && !Array.isArray(v);
const only = (v: Json, ...keys: string[]): v is JsonObject =>
  isObject(v) && Object.keys(v).length === keys.length && keys.every((k) => Object.hasOwn(v, k));

/** The digest that the native side computes for a value. It lets a client prove that both sides write the same bytes. */
export const canonicalDigest: Operation<{ readonly value: Json }, { readonly digest: string }> = {
  name: "canonical.digest",
  input: (v): v is { readonly value: Json } => only(v, "value"),
  output: (v): v is { readonly digest: string } => only(v, "digest") && isDigest(v["digest"]),
};

const PROBLEM = /^(?:schema:\/[^\n]*:[A-Za-z ]+|rule:[a-z][a-z0-9_]*)$/;

/** All problems of a contract, with the rules between fields that this package does not know. */
export const contractProblems: Operation<
  { readonly contract: ContractName; readonly value: Json },
  { readonly problems: readonly string[] }
> = {
  name: "contract.problems",
  input: (v): v is { readonly contract: ContractName; readonly value: Json } =>
    only(v, "contract", "value") && isContractName(v["contract"]),
  output: (v): v is { readonly problems: readonly string[] } =>
    only(v, "problems") &&
    Array.isArray(v["problems"]) &&
    (v["problems"] as readonly Json[]).every((p) => typeof p === "string" && PROBLEM.test(p)),
};
