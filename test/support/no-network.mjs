// Preloaded by `npm test`. Any outbound connection from a test process fails.
// This catches mistakes. It is not a sandbox: a child process that is not Node can still connect.
import net from "node:net";
import dgram from "node:dgram";
import dns from "node:dns";

const blocked = (what) => { throw Object.assign(new Error(`network blocked in tests: ${what}`), { code: "DSI_NETWORK_BLOCKED" }); };
const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function (...args) {
  const o = Array.isArray(args[0]) ? args[0][0] : args[0];
  if (o && typeof o === "object" && o.path) return connect.apply(this, args); // local pipe
  return blocked("tcp");
};
dgram.Socket.prototype.send = () => blocked("udp");
dns.lookup = () => blocked("dns");
globalThis.fetch = async () => blocked("fetch");
