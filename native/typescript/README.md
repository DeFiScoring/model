# TypeScript client

A typed client for the native DSI processes, issue [#127](https://github.com/DeFiScoring/model/issues/127). It moves messages and checks their form. It holds no formula, no permission rule, no scheduler and no model call. The native core runs without it and without Node.

| File | What it does |
|---|---|
| `src/json.ts` | Strict JSON reader, canonical bytes, digests |
| `src/contracts.ts`, `src/schema.ts` | Types of the six shared contracts, and a check against `contracts/schemas/` |
| `src/protocol.ts` | The messages. **Draft version 0**, the same as in `native/go/internal/bridge` and `dsi_eval/wire`. [#108](https://github.com/DeFiScoring/model/issues/108) owns the final one |
| `src/client.ts` | One typed call: form, deadline, cancellation, identity of the answer |
| `src/process.ts` | Transport to one local process. The only file that needs Node |
| `src/handler.ts`, `src/mock.ts` | A request handler in the form of a Worker. **Mock only** |

## Use

```ts
import { Client, contractProblems } from "@dsi/adapter";
import { ProcessTransport } from "@dsi/adapter/process";

const client = new Client({ transport: new ProcessTransport({ program: "/usr/bin/python3", args: ["-m", "dsi_eval.wire.serve"], env: { PYTHONPATH: "native/python/eval" } }) });
const { problems } = await client.call(contractProblems, { contract: "task", value }, { deadlineMs: 5000 });
```

Every failure is an `AdapterError` with a `kind` of `contracts/exit-codes.v1.json`, a stable `code` and an `origin`: `native` if the process decided it, `adapter` if this package could not trust or reach the process. It never holds input, output or a text of the process.

## What it refuses

- Another protocol version, an unknown or missing field, a repeated key, a whole number beyond 2^53 - 1.
- An answer with another request ID or another input digest, and output that nobody asked for.
- A call after its deadline, a cancelled call, a call beyond the limit of open requests. There is no queue and no retry.
- In the handler: a request without a proof, a proof that the native authority does not confirm, a body beyond the limit, and any client with a real transport.

A process that does not end a cancelled request in time is killed. A well-formed contract is not an approved one: the rules between fields and every permission are decided on the native side.

## Checks

Node 22.18 or later in the 22 line, and Python 3.12 or later for the tests with a real process. Dependencies are exact and locked, and none is needed at run time.

```bash
npm ci
```

```bash
npm run check
```

`npm run check` runs the compiler, the linter and all tests. Nothing is compiled to a file: Node removes the types while it loads. `test/policy.test.ts` refuses tracked JavaScript, network calls and names of formulas or permission rules in `src/`. That word list is a warning light, not a proof.

## Limits

- No MCP server and no API client. No product contract asks for one yet: `compat/int-map.v1.json` names only Workers, and those are not deployed.
- The handler has not run in the Workers runtime, only in Node with the same standard classes. It needs a bundler there.
- An answer does not repeat the revision, because the shared draft has no field for it.
- The time and memory from `npm run measure` belong to one machine and to a small operation. They are not a target.
- Rollback: delete `native/typescript/`. Nothing else depends on it.
