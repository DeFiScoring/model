import type { CallOptions, Client, Command } from "./client.ts";
import { AdapterError } from "./errors.ts";
import { digest, type Json, type JsonObject, sha256 } from "./json.ts";
import { Schemas } from "./schema.ts";

const CONTRACT = "d2a148b1cc3b8a228228f40bce4bca145fcc4a2207f2a02cc9aab88fcf578899";
type Kind = "protocol_intelligence" | "explanation" | "incident_report" | "evidence_report";

export type PlatformReportRequest = {
  readonly schema: "dsi.platform-request.v1";
  readonly kind: Kind;
  readonly report: string;
  readonly audience: "public" | "internal";
  readonly network: string;
  readonly revision: string;
  readonly max_age_ms: number;
};

type Locator =
  | {
      readonly kind: "git";
      readonly repo: string;
      readonly commit: string;
      readonly path: string;
      readonly start_line: number;
      readonly end_line: number;
    }
  | { readonly kind: "document"; readonly source_id: string; readonly revision: string; readonly object_digest: string };

type Incident = {
  readonly subject: string;
  readonly metric: string;
  readonly from: string;
  readonly to: string;
  readonly category: string;
  readonly cause: string | null;
  readonly providers: readonly string[];
  readonly certainty: "low" | "medium" | "high" | null;
  readonly provisional: boolean;
  readonly evidence: string;
};

export type PlatformReport = Omit<PlatformReportRequest, "schema" | "max_age_ms"> & {
  readonly schema: "dsi.platform-result.v1";
  readonly request: string;
  readonly repo: string;
  readonly release: string;
  readonly as_of: string;
  readonly issued_at: string;
  readonly expires_at: string;
  readonly status: "answered" | "abstained";
  readonly reason: string;
  readonly method: {
    readonly calculation: {
      readonly tool: string;
      readonly program_sha256: string;
      readonly input_sha256: string;
      readonly output_sha256: string;
      readonly result_digest: string;
    };
    readonly model: { readonly state: "none" | "unqualified"; readonly digest: string | null };
  };
  readonly review: { readonly read_by_a_person: false; readonly independently_evaluated: false };
  readonly data: "synthetic";
  readonly use: "development_only";
  readonly statements: readonly { readonly text: string; readonly evidence: string; readonly written_by: "program" }[] | null;
  readonly incidents: readonly Incident[] | null;
  readonly evidence: readonly {
    readonly id: string;
    readonly kind: "computation" | "source-code" | "research";
    readonly trust: "deterministic" | "reviewed" | "unreviewed";
    readonly content_digest: string;
    readonly locators: readonly Locator[];
  }[];
  readonly withheld: readonly { readonly what: "model_claims"; readonly count: number; readonly reason: "not_read_by_a_person" }[];
  readonly gaps: readonly ("research_approval_not_checked" | "nothing_found" | "other")[];
  readonly limitations: readonly string[];
};

function utc(value: string): number {
  const ms = Date.parse(value);
  if (!Number.isFinite(ms)) return NaN;
  const normalized = value.includes(".") ? value : value.replace(/Z$/, ".000Z");
  return new Date(ms).toISOString() === normalized ? ms : NaN;
}

const drift = (code: string): never => {
  throw new AdapterError("drift", code);
};

/** Load the published Python schema as data. Its digest is locked before the client reads any report. */
export async function platformReports(contract: Json) {
  const pinned = structuredClone(contract);
  if ((await digest(pinned)) !== CONTRACT) drift("report_contract_changed");
  const definitions = (pinned as JsonObject)["$defs"] as JsonObject;
  const forms = new Schemas()
    .add("request", { $defs: definitions, $ref: "#/$defs/request" })
    .add("result", { $defs: definitions, $ref: "#/$defs/result" });
  const command: Command<PlatformReportRequest, PlatformReport> = {
    name: "platform.report",
    input: (v): v is PlatformReportRequest => forms.problems("request", v).length === 0,
    output: (v): v is PlatformReport => forms.problems("result", v).length === 0,
  };

  async function accept(output: Json, input: PlatformReportRequest, now?: number): Promise<PlatformReport> {
    const value = structuredClone(output);
    const request = { ...input };
    if (!command.input(request)) throw new AdapterError("usage", "input_form_invalid");
    if (!command.output(value)) return drift("result_form_invalid");
    const { statements, incidents, kind, evidence, method } = value;
    const asOf = utc(value.as_of);
    const issued = utc(value.issued_at);
    const expires = utc(value.expires_at);
    if (!(asOf <= issued && issued < expires)) drift("result_times_impossible");
    if (
      (statements !== null) !== (kind === "protocol_intelligence" || kind === "explanation") ||
      (incidents !== null) !== (kind === "protocol_intelligence" || kind === "incident_report")
    )
      drift("result_of_another_kind");
    if ((method.model.state === "none") !== (method.model.digest === null)) drift("result_model_unclear");
    if (new Set(evidence.map((entry) => entry.id)).size !== evidence.length) drift("result_evidence_repeated");
    const computed = new Map(evidence.filter((entry) => entry.kind === "computation").map((entry) => [entry.id, entry.content_digest]));
    if ([...(statements ?? []), ...(incidents ?? [])].some((entry) => !computed.has(entry.evidence))) drift("result_cites_nothing");
    // Run each hash in order so validation does not fan out across large reports.
    for (const statement of statements ?? []) {
      if ((await sha256(statement.text)) !== computed.get(statement.evidence)) drift("result_text_changed");
    }
    if (value.request !== (await digest(request))) drift("result_for_another_request");
    if ((["kind", "report", "audience", "network", "revision"] as const).some((key) => value[key] !== request[key]))
      drift("result_does_not_fit_request");
    if (expires > asOf + request.max_age_ms) drift("result_lives_too_long");
    const at = now ?? Date.now();
    if (!Number.isFinite(at)) drift("result_times_impossible");
    if (issued > at + 5_000) drift("result_from_the_future");
    if (at >= expires) drift("stale_report");
    return value;
  }

  return {
    accept,
    async read(client: Client, input: PlatformReportRequest, options: CallOptions): Promise<PlatformReport> {
      const request = { ...input };
      if (options.revision !== undefined && options.revision !== request.revision) drift("revision_changed");
      const value = await client.call(command, request, { ...options, revision: request.revision });
      return accept(value, request);
    },
  };
}
