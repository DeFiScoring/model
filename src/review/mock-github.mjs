// In-memory stand-in for the few GitHub calls that a draft submission needs.
// It opens no connection. Results here say nothing about the real service.
export class MockGitHub {
  kind = 'mock'; calls = []; pulls = [];
  #heads; #faults = [];
  /** heads: { 'owner/repo': { main: sha } } */
  constructor({ heads }) { this.#heads = structuredClone(heads); }
  /** fault: 'reject' fails before the change, 'lost_reply' fails after it. */
  failNext(op, fault) { this.#faults.push({ op, fault }); }
  moveHead(repo, branch, sha) { this.#heads[repo][branch] = sha; }
  #do(op, fn) {
    this.calls.push(op);
    const i = this.#faults.findIndex((f) => f.op === op); const fault = i < 0 ? null : this.#faults.splice(i, 1)[0].fault;
    if (fault === 'reject') throw new Error('mock_rejected');
    const out = fn();
    if (fault === 'lost_reply') throw new Error('mock_connection_lost');
    return structuredClone(out);
  }
  async branchHead(repo, branch) { return this.#do('branchHead', () => this.#heads[repo]?.[branch] ?? null); }
  async findByHead(repo, head) { return this.#do('findByHead', () => this.pulls.filter((p) => p.repo === repo && p.head === head)); }
  async createDraft(p) {
    return this.#do('createDraft', () => {
      if (p.draft !== true) throw new Error('mock_only_accepts_drafts');
      if (this.#heads[p.repo]?.[p.base] !== p.base_sha) throw new Error('mock_base_moved');
      if (this.pulls.some((x) => x.repo === p.repo && x.head === p.head)) throw new Error('mock_head_exists');
      const pull = { ...p, number: this.pulls.length + 1 };
      this.pulls.push(pull);
      return pull;
    });
  }
}
