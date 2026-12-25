# Sizing method (#22)

Results are **estimates** for choosing what to try. Replace each with a measurement before spending money.
The arithmetic is in [`evaluate.py`](evaluate.py) and tested.

## Memory for one model

total = weights + cache + runtime

- **weights** = parameters × bits per weight ÷ 8. Better: the sum of the file sizes in the model manifest (#11).
- **cache** = 2 × layers × KV heads × head size × bytes per value × context tokens × parallel requests
- **runtime** = buffers of the server. Unknown until measured. Start with 2 GiB.

It fits if total ≤ 80% of (installed memory − memory for the system and other services). The free 20% covers
peaks and is a guess. Swapping makes the result meaningless, so a run that swaps counts as not fitting.

This cache formula is an upper bound for models with sliding-window or compressed attention, and wrong for
models with recurrent layers. Read the real layout from the model's config.

### Worked example, invented model

32 billion parameters at 4 bits, 64 layers, 8 KV heads of size 128, 16-bit cache, 32,768 tokens, 2 parallel:

| Part | Size |
|---|---|
| Weights | 16.0 GB (14.9 GiB) |
| Cache | 262,144 bytes per token, 16 GiB in total |
| Runtime | 2 GiB |
| **Total** | **32.9 GiB** |

With 8 GiB kept for the system: does not fit in 48 GiB, fits in 64 GiB. The cache is as large as the
weights, so context and parallel requests decide the size as much as the model does.

On Apple silicon the GPU may use only part of the memory. The limit for a given Mac is unknown: measure it.

## Speed

An upper bound for one request: tokens per second ≤ memory bandwidth ÷ bytes read per token. For a dense
model that is about all weights. For the example at 307 GB/s: at most about 19 per second. Mixture-of-experts
models read less. Real speed is lower, and reading a long prompt is limited by compute instead. Use this only
to rule a machine out.

## Workers

workers = jobs per hour × p95 seconds ÷ 3600 ÷ 0.7, rounded up. At 70% busy, queues stay short in most
cases; the queue delay of #40 shows whether that is true here.

Host memory = workers × profile memory (#21) + guest overhead + host. Do not promise the same memory twice.
Example: 20 jobs an hour, 600 s each, needs 5 workers. With the `compilation` ceiling of 16 GiB that is
80 GiB plus the host. The ceilings are guesses, so measure first: a job that peaks at 6 GiB changes this answer.

## Cost

Use the cost per independently accepted result from #40, with failed attempts and review included. Compare
two options only on the same jobs, and add power, operator time and the time to replace a broken machine.
