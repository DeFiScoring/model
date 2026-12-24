/* Emergency stop shared by every process on the machine (#11).
 *
 * The file holds exactly "enabled" to allow work. Any other content, a missing
 * file or a read error means stopped, so deleting the file is a valid stop. */
import fs from "node:fs";

export const readSwitch = (file) => { try { return fs.readFileSync(file, "utf8").trim() === "enabled" ? "enabled" : "stopped"; } catch { return "stopped"; } };
export const setSwitch = (file, state) => {
  if (!["enabled", "stopped"].includes(state)) throw new Error("state must be enabled or stopped");
  const tmp = `${file}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, state + "\n", { mode: 0o600 }); fs.renameSync(tmp, file);
};
/* Calls onStop once when the switch is thrown. */
export function watchSwitch(file, onStop, { interval_ms = 250 } = {}) {
  const t = setInterval(() => { if (readSwitch(file) !== "enabled") { clearInterval(t); onStop("kill_switch"); } }, interval_ms);
  t.unref?.();
  return () => clearInterval(t);
}
