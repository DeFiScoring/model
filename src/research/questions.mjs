// The initial question map. A title is given only where this repository already shows it in public.
// The other titles stay null until the owner supplies them. They are not guessed.
const TITLES = {
  R01: "Historical Data and Outcome Labels", R03: "Source Independence and Provenance", R04: "Protocol and Asset Admission", R05: "Data Licences and Intended Uses", R06: "Methodology Governance and Independent Review", R07: "Privacy, Corrections and Retention",
  R08: "Empirical Benchmarks and Monitoring", R11: "Security and Tenant Assurance", R12: "Blockchain Node Operations", R13: "Protocol Control and Upgrade Exposure", R15: "Cross-Chain Claims and Finality",
};
export const QUESTIONS = Object.freeze(Array.from({ length: 18 }, (_, i) => { const id = `R${String(i + 1).padStart(2, "0")}`; return Object.freeze({ id, title: TITLES[id] ?? null }); }));
export const isQuestion = (id) => QUESTIONS.some((q) => q.id === id);
