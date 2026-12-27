/** The classes of `contracts/exit-codes.v1.json`. A test keeps this list equal to the file. */
export const KINDS = ["failed", "usage", "refused", "drift", "abstained", "unavailable", "internal"] as const;
export type Kind = (typeof KINDS)[number];

const CODE = /^[a-z][a-z0-9_]{0,79}$/;

/** A failure with a stable code. It never holds input, output or text from the other process, because those can hold private data. */
export class AdapterError extends Error {
  override readonly name = "AdapterError";
  readonly kind: Kind;
  readonly code: string;
  /** "native": the native process decided this. "adapter": this package could not trust or reach the native process. */
  readonly origin: "native" | "adapter";

  constructor(kind: Kind, code: string, origin: "native" | "adapter" = "adapter") {
    if (!CODE.test(code)) throw new TypeError("an error code needs the form of common.v1#/$defs/reason");
    super(code);
    this.kind = kind;
    this.code = code;
    this.origin = origin;
  }
}

export const isKind = (value: unknown): value is Kind => typeof value === "string" && (KINDS as readonly string[]).includes(value);
export const isCode = (value: unknown): value is string => typeof value === "string" && CODE.test(value);
export const fail = (kind: Kind, code: string): never => {
  throw new AdapterError(kind, code);
};
