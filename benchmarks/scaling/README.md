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

## When this changes

`decide` returns "buy" only with measured inputs, equal quality, a named bottleneck, lower cost or a stated benefit, and software fixes already tried. Token rate is not an input. A person still has to approve any purchase.
