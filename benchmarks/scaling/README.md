# Scaling experiments and recommendation (#32)

## Recommendation: defer

Do not buy, rent or expand anything yet. Four things are missing: a measured workload, proof of equal quality, a known bottleneck, and lower cost or a stated service benefit. No candidate model has run, so none of them can be shown today.

What to do first, in order:

1. Record the specification of the existing workstation. It may already be enough.
2. Run the #6 trials there, on cleared model files.
3. Replay the measured task mix and look for the bottleneck.
4. Try software fixes, then come back to this page.

## What the estimates suggest

Everything in this section rests on assumed or secondary inputs. It shows what to measure, not what to buy.

- **Memory does not separate the machines for the shortlist.** By estimate, the three models in the mix (9B, 27B and 24B) stay loaded together on a 64 GB Mac mini. On a 32 GB GPU they have to take turns: 102 model loads instead of 3 in the replay of 480 tasks. Loading took about 3% of inference time there, at an assumed 3 GB/s.
- **One inference slot is the first bottleneck** in the assumed mix. The p95 wait passed two minutes at 60 tasks an hour on every machine.
- **Break-even is too uncertain to act on.** A $2,699 Mac mini would match a rented GPU at about 400 active hours a year. Changing one input at a time moves that from about 200 to 1,170 hours. The hourly rental price and the speed difference matter most.

The replay uses the same task times on every machine, because no speed has been measured. It compares memory, model swaps and queues only. It cannot rank the machines by speed.

`decode_ceiling_tokens_per_s` in the report is memory bandwidth divided by bytes read per token. It is a limit that no system beats, not a forecast.

## Status of the rows

| Row | Status |
|---|---|
| Candidate models: file size, architecture | Read from the publishers' repositories. Not run |
| Candidate hosts: memory, bandwidth, price | Estimated from secondary sources. No vendor page was opened |
| Power of every Mac, dedicated and existing machine | Unavailable. The scenario assumes 100 W active and 10 W idle |
| Electricity, storage and review prices | Assumed or not supplied. A cost with a gap is reported as unknown |
| Task mix and task times | Assumed |
| Simulation speed | Measured on the cloud container only: about 9 million path steps a second on one 2.1 GHz Xeon thread |

## What the runtime bench adds

These come from the random-weight bench in `benchmarks/hardware`, on one 4-core machine. They compare ways of using a server. They do not compare models.

| Choice | Measured | Use |
|---|---|---|
| Keep a shared prefix | First token 4 to 13 times sooner | Yes: put fixed instructions first and the question last |
| Send less text | From 3,500 to 500 prompt tokens, first token 17 times sooner | Yes: filter passages before the call |
| Several requests at once | No more tokens a second, and 4 times the latency at 4 | One at a time on a processor. Measure again on a GPU |
| Server's own prompt cache | 1.6 GB instead of 0.34 GB | Off, unless memory is reserved for it |
| Group jobs by model | 2 loads instead of 5 for five mixed jobs (test) | Yes, when models take turns |
| Four short calls instead of one long, same 3,532 tokens | 0.7 s instead of 1.3 s | Open: **whether the answers are better is unmeasured** |

One local model with good retrieval stays the simplest choice until a trial shows that more calls give more correct answers. Compressing the context has not been tried.

## Running it

| | Developer machine | Isolated Linux runner |
|---|---|---|
| Endpoint | Unix socket under `DSI_HOME` | The same |
| Network | Hub offline, loopback only | None: `unshare -rn`, or `PrivateNetwork=yes` in a systemd unit |
| Memory | Supervisor budget, with room left for other work | The same, plus `MemoryMax=` on the unit |
| Slots | 1 | 1 on a processor. Measure before raising it |
| Weights | Digest checked at each start | The same, mounted read-only |

The network row was tested with `unshare -rn` in this container. The systemd settings were not tested. A machine with Apple silicon or a GPU has not been tried.

## Stress references

`simulate` compares seeded Monte Carlo with two closed-form answers: the chance that a price ends below a barrier, and the chance that it ever touches it. It converges only when the 95% interval is narrow enough and a second, independent seed agrees.

| Case (volatility 80%, 3 months, barrier 60%) | Closed form | Estimate | 95% half-width | Paths |
|---|---|---|---|---|
| Ends below | 0.1407 | 0.1379 | 0.0037 | 32,768 |
| Ever touches | 0.2571 | 0.2602 | 0.0048 | 32,768 |

These are test references, not a view on any asset. When the tail of a loss sample is too heavy for a variance to exist, `meanLoss` returns no mean.

## Commands

```bash
node benchmarks/scaling/cli.mjs report
```

```bash
node benchmarks/scaling/cli.mjs stress
```

```bash
node benchmarks/scaling/cli.mjs throughput
```

```bash
node benchmarks/scaling/search.mjs 500 2000 6000
```

```bash
node benchmarks/scaling/specialists.mjs
```

## One model or bounded specialists

Eleven made-up questions, with 18,000 tokens and 60 s for each in every arm. **Simulated**: the author and the challenger are scripts that make mistakes at a rate that was chosen, not measured. Each row holds 220 answers. Full result: `specialists-simulated.v1.json`.

| Assumed: author wrong, challenger misses | Arm | Right | With a wrong claim | Abstained | Tokens |
|---|---|---|---|---|---|
| 30%, 30% | One model | 130 | 46 | 64 | 57,877 |
| | One model with the index | 181 | 31 | 28 | 50,981 |
| | Routed specialists | 172 | 9 | 59 | 78,573 |
| 30%, 80% | One model with the index | 181 | 31 | 28 | 50,981 |
| | Routed specialists | 158 | 19 | 63 | 78,573 |

- Most of the gain in right answers comes from the index and not from the specialists.
- A challenger trades answers for fewer wrong claims, at about 1.5 times the tokens. A weak one removes less and still costs right answers.
- Whether a real model makes such mistakes is **unmeasured**. So the recommendation stays: one model with the index, and a challenger only where a wrong claim is costly.

With the real server and random weights, 11 questions took 0.44 s at p50 for one model, 0.30 s with the index and 0.32 s routed. Every answer was unusable, as expected, and the server refused 5 for broken text. So no challenger ran, and its time is not in these figures.

## When this changes

`decide` returns "buy" only with measured inputs, equal quality, a named bottleneck, lower cost or a stated benefit, and software fixes already tried. Token rate is not an input. A person still has to approve any purchase.
