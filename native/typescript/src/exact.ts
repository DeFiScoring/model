/** Text forms of exact amounts (`contracts/schemas/exact.v1.schema.json`). They are checked and carried here, and never computed with. */
declare const form: unique symbol;
/** An amount with one spelling. TypeScript refuses it where a number is expected, and a plain text where an amount is expected. */
export type IntegerText = string & { readonly [form]: "integer" };
export type DecimalText = string & { readonly [form]: "integer" | "decimal" };

const INTEGER = /^(?:0|-?[1-9][0-9]{0,77})$/;
const DECIMAL = /^(?:0|-?[1-9][0-9]{0,77}|-?(?:0|[1-9][0-9]{0,77})\.[0-9]{0,77}[1-9])$/;

export const isIntegerText = (v: unknown): v is IntegerText => typeof v === "string" && INTEGER.test(v);
export const isDecimalText = (v: unknown): v is DecimalText => typeof v === "string" && DECIMAL.test(v);
export const isUint256Text = (v: unknown): v is IntegerText => isIntegerText(v) && !v.startsWith("-") && BigInt(v) < 2n ** 256n;
