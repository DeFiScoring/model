// Loaded before the pinned code. Any outgoing connection fails. This catches mistakes and is not a sandbox against hostile code.
import dgram from "node:dgram";
import dns from "node:dns";
import { syncBuiltinESMExports } from "node:module";
import net from "node:net";

const blocked = (what: string): never => {
  throw Object.assign(new Error(`network blocked: ${what}`), { code: "DSI_NETWORK_BLOCKED" });
};
Object.assign(net.Socket.prototype, { connect: () => blocked("tcp") });
Object.assign(dgram.Socket.prototype, { send: () => blocked("udp"), connect: () => blocked("udp") });
for (const names of [dns, dns.promises, dns.Resolver.prototype, dns.promises.Resolver.prototype]) {
  for (const name of Object.getOwnPropertyNames(names)) {
    if (/^(?:lookup|resolve|reverse)/.test(name)) Object.assign(names, { [name]: () => blocked("dns") });
  }
}
globalThis.fetch = async () => blocked("fetch");
// Without this an `import { lookup } from "node:dns"` still gets the original function.
syncBuiltinESMExports();
