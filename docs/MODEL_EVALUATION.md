# Model and Test-Data Evaluation

**Status:** model-selection context and current experiment summary · **Updated:** 2026-12-04

The experiment report is [Detection engine evaluation](../video_grounding/docs/EVALUATION.md). It contains the
new KPI results on 53 long videos, the comparison with Gemini Decision under the same engine workflow, and
paired ablations, with definitions, conclusions and saved score files. This document keeps the model-selection,
hardware and dataset context; the experiment report is the source of measured results.

On the 2026-12-04 run of 53 held-out long videos, coverage, the recall KPI (target 85%), is 90.3% for cooking
(CI lower bound 85.8%, chance 20.8%, review load 21.0%) and 89.5% for driving (CI lower bound 85.8%). Cooking
meets the target with a large margin over chance. Driving meets it on the number, but its chance level is 67.3%
(lift +22 points) and its review load 59.1%, so it is met on coverage and weak over chance: only turns are clearly
above chance, and lane changes are at chance. The older one-to-one IoU ≥ 0.3 recall (86.3% cooking, 47.5% driving)
is kept as a boundary diagnostic. These are public-dataset results, not customer-footage validation. `mock`
remains the default product adapter.

> **As-built detail for the implemented prototype:** [docs/as-built/IMPLEMENTED_BASELINE_2026-11-05.md](as-built/IMPLEMENTED_BASELINE_2026-11-05.md).

## 1. What changed on 2026-11-12

| Change | Source | Consequence |
|---|---|---|
| Customer supplied a **Gemini API key** (Google AI Studio, free tier) | Customer email CE-2 | An API-based detector is now a viable first implementation; privacy approval still required |
| Team design names **VideoJev-4B** as the reference self-hosted model (Apache-2.0, Qwen3.5-4B base) | Design Description v1.1 §6.1.1 | Self-hosted path has a concrete candidate; model card still to be verified by the team |
| Supervisors offer **12 GB VRAM laptops** immediately; remote access TBD; AWS possible | Supervisor emails 2026-11-04/05/09 | 7–8 B bf16 does not fit; 4 B quantised or API is the realistic path |
| Team memo selects **test datasets** and flags licences | `docs/inputs/2026-11-12/Datasets.pdf` | Charades-STA for the pipeline, TimeLens-Bench for KPIs; commercial use unresolved |

## 2. Hardware reality (measured / offered)

| Resource | Value | Implication |
|---|---|---|
| Project laptop GPU | RTX 4060 Laptop, **8 GB**, driver 621.01 | 4 B in bf16/4-bit only; 7–8 B does not fit |
| CPU / RAM | Ryzen 7 7735HS, 8C/16T, 15.3 GB | CPU inference slow; fine for dev |
| University offer | **12 GB VRAM laptops**, immediate | 4 B bf16 fits; 7 B only 4-bit; remote access unresolved |
| Team estimate sent to supervisors | 24 GB GPU, 32 GB RAM, 512 GB–1 TB storage | Conflicts with the 12 GB offer → either smaller model or cloud/API |
| Gemini API | Free tier: ~3,600 images/request at 258 tokens/image, 1M TPM, 1,500 req/day | Sufficient for development and KPI samples; not for mass processing of long video |

## 3. Model options

| Option | Licence | Temporal grounding evidence | Fit | Status |
|---|---|---|---|---|
| **Gemini API** (Flash-class model) | Commercial API terms; customer-provided key | Not verified for temporal grounding; prompt/schema must be tested | No local GPU needed; quota-bound | Optional verify stage in the engine, off in the product adapter (2026-11-16, §5.1); not the first detector |
| **VideoJev-4B** (MCG-NJU, Qwen3.5-4B base) | Apache-2.0 per team design | Team design says it returns a **per-frame-pair probability curve** plus one interval — suited to windowed fusion | 4 B; needs ~8–16 GB depending on quantisation | **Integrated as the `videojev` adapter (ADR-0007); measured on held-out long videos (recall 0.86 cooking, 0.47 driving) and Charades-STA, below SPEC targets or not confirmed** |
| Qwen2.5-VL-7B / 3B | 7B Apache-2.0; **3B `qwen-research`** | Card claims segment pinning, mRoPE absolute time, Charades-STA mIoU 43.6 (row malformed); fps passed to processor | 7B no; 3B yes | Stub only (superseded as first real model by ADR-0007) |
| SmolVLM2-2.2B | Apache-2.0 | No grounding claim; card documents **5.2 GB** video inference | Yes | Presence-classifier fallback |
| InternVL3.x / LLaVA-Video / VideoLLaMA3 | Apache/MIT mix | No temporal-grounding claim | Mostly no | Describe-only; not timestamp sources |

> **Verified vs reported.** The Qwen2.5-VL and SmolVLM2 facts were read from their official Hugging Face cards
> on 2026-11-05 (links in §10). The VideoJev-4B facts come from the team's Design Description v1.1 and are
> **not independently verified here**; verify the card, revision hash and licence before implementing.

## 4. Why a score curve matters

A model that returns one interval per prompt cannot find repeated occurrences (ENG-3) nor prove that a clip
contains the whole action (ENG-6). VideoJev-4B's reported per-pair probability curve allows:

- detecting **all** occurrences (each peak is an event);
- fusing overlapping windows on one timeline (Design §6.1.5);
- flagging boundaries seen only at a window edge or with sparse sampling;
- re-thresholding without re-running inference (ENG-8).

The experimental Gemini Decision backend obtains a score curve by asking a yes/no question for each time cell
inside a sampled window. It reuses the engine workflow, but requires an output adapter and fixed-threshold
evaluation rather than treating a clip-level probability as a timestamp. Its measured comparison is in §5.1.

## 5. Decision (working, supersedable)

| Layer | Decision | Rationale |
|---|---|---|
| Sprint 2 prototype | **Mock adapter only**, labelled (still the default adapter) | Pipeline and review correctness first |
| First real detector (Sprint 3) | ~~Gemini API~~ **Superseded 2026-11-16:** VideoJev-4B via the `videojev` adapter (§5.1). Gemini remains an optional engine verify stage, off in the adapter | The self-hosted engine was built and measured first; no footage leaves the machine |
| Self-hosted target (Sprint 3–4) | **VideoJev-4B**; runs on the 8 GB RTX 3070 laptop with CPU offload (slow), no quantisation used; 12 GB laptop or 24 GB GPU if granted | Apache-2.0, score curve, offline (ENG-12) |
| Comparator | Gemini Decision via an experimental grounding backend; Qwen2.5-VL remains a stub | Same-workflow detector comparison measured on three composites; see §5.1 |
| Forbidden | Sending face-containing customer footage to any API without written approval | NFR-8 |

**Blocking question for the customer (13 Nov):** may videos that show faces be sent to Gemini? Until answered,
use public/team footage for API experiments and keep the self-hosted path for customer data.

### 5.1 Current experiment evidence

[ADR-0007](decisions/ADR-0007-videojev-zero-shot-grounding-adapter.md) connects the VideoJev engine to the job
queue. The current quality check is the 2026-12-04 long-video run (47 videos on Colab L4, 6 ROAD videos on the
RTX 3070 laptop), with one job per video and Gemini verification disabled. All 53 videos completed. Intervals
below are 95% bootstrap confidence intervals over videos; they describe sampling uncertainty rather than an
additional acceptance rule. It reproduces the 2026-11-22 IoU recall (cooking 86.0% to 86.3%, driving 47.1% to
47.5%).

| KPI | YouCook2 cooking, 33 videos | ROAD driving, 20 videos |
|---|---|---|
| Coverage (recall KPI), target ≥ 85% | 90.3% [85.8%, 94.4%] | 89.5% [85.8%, 93.1%] |
| Chance coverage / lift (no target yet) | 20.8% / +69.6 pts | 67.3% / +22.2 pts |
| Review load (share of video × prompts to watch; no target yet) | 21.0% | 59.1% |
| Complete clip rate, target ≥ 85% | 79.2% [72.0%, 85.9%] | 86.7% [78.7%, 94.5%] |
| Boundary diagnostic: event recall at IoU ≥ 0.3 (no pass/fail target) | 86.3% [80.9%, 91.0%], 259/300 | 47.5% [39.7%, 56.7%], 113/238 |
| Mean boundary adjustment | 3.9 seconds | 6.8 seconds |
| Candidates per present / absent prompt | 5.72 / 3.56 | 9.36 / 8.30 |

Coverage counts an event as found when at least 50% of it lies inside one candidate of the same prompt; it is not
one-to-one, which suits a recall-first tool whose reviewers remove false positives. An oracle reviewer accepts
one-to-one matches at temporal IoU ≥ 0.3; complete clip rate uses those matches as its denominator and allows up
to 2 seconds missing at either clip end, and neither accounts for missed events. In driving only left and right
turns are clearly above chance; stops and both lane changes sit at or near chance (their candidates fill most of the video, so near-100%
coverage says little) and overtake has only 12 events. Both domains still impose substantial candidate-review
work, and an absent driving prompt still returns 8.3 candidates against 9.4 for a present one.

The Gemini Decision detector comparison used the same engine workflow and fixed sampling/fusion parameters,
with verification off for both backends. It covered three earlier composites, not the 53 long videos. On its
96 GT events, recall was 55/96 (57.3%) for VideoJev and 32/96 (33.3%) for Gemini; total candidates fell from 738
to 241. This supports keeping VideoJev under the tested configuration, not a universal model ranking.

The ablations support the denser sampling and provisional `min_event_score=0.5` as recall/quality tradeoffs;
4 fps refinement and simple fusion narrowing did not improve the tested results. Verification on the small
cooking composites reduced candidates from 585 to 75 without losing matched GT events, but on BDD-X it lost
9/34 matched events. Product verification therefore remains off. Charades-STA is used only for the relevant
paired parameter experiments; the VideoJev paper lists TimeLens-100K and TimeLens2-93K as training data, so
whether Charades-STA is in-domain for the model is unverified.

Speed reporting uses **one video × one prompt per backend job**, with actual job processing seconds and
job RTF = those seconds / video duration. A 2026-11-22 API/worker test on main base `a1b8279` plus cache changes
`02cdaf7` measured the same cooking prompt at 178 s with an empty video cache and 97 s with reused features
(307.467 s video), and the same driving prompt at 303 s / 186 s (394.5 s video). The model was already loaded
in both matched comparisons; these are single observations. Cooking's earlier prompt A took 231 s including
model loading; driving A took 322 s with the model already loaded. Full upload-to-candidates latency was not
measured. See [single-prompt speed results](../video_grounding/docs/EVALUATION.md#speed-kpis) for prompts,
cache/model state and measurement boundaries. Multi-prompt benchmark totals are excluded from product speed.

## 6. Gemini API operations and security

- **Key handling:** the key arrived through a one-time secure link (24 h). It must live only in the backend
  environment (`VLM_GEMINI_API_KEY`) or a secret store — **never in Git, chat logs, screenshots or docs**. If the
  link was not redeemed in time, request a replacement; the 2026-11-09 link has almost certainly expired.
- **Quota:** free tier limits are per Google account; development traffic must be rate-limited and cached.
  Design the adapter with retry/backoff on 429 and a per-day budget guard.
- **Determinism:** fixed model version, temperature 0 where supported, prompt template versioned in
  `ModelConfig`.
- **Data:** API calls leave the machine; log only hashes/ids of videos in development, never the footage.
- **Cost:** if the free tier is insufficient, the customer said additional budget can be assigned; do not
  assume it.

## 7. Test datasets and licences (from the team memo)

| Dataset | Content | Fit | Licence caveat |
|---|---|---|---|
| **Charades-STA** | Short indoor videos with sentences tied to start/end times; videos included (16.3 GB) | **Best first test set** — exactly text→interval | Repo says MIT, but the underlying Charades videos are **non-commercial research only** |
| Charades | 9,848 videos, 157 action classes with start/end | Same videos with class labels; "Opening a door" matches the customer example | **Non-commercial research only; no redistribution** |
| **TimeLens-Bench** | Manually refined Charades-STA + ActivityNet Captions + QVHighlights annotations | **Best for KPIs** (clean annotations) | BSD-3-Clause for annotations; videos come from source datasets (their licences apply) |
| MEVA | Surveillance, 37 activity types, 22 h public annotations | Closest to warehouse/surveillance domains | **CC-BY-4.0** (most permissive) |
| DMD | Driver monitoring: distraction/fatigue actions | Closest to driver-monitoring domain | **CC BY-NC-ND 4.0**, academic only, RGB only |
| UCA (UCF-Crime Annotation) | 23,542 sentences over 110.7 h | Large surveillance set | Access via project site; terms to check |

**Licence question for the customer:** is commercial use required? If yes, Charades/Charades-STA are
development-only and results cannot be redistributed; MEVA (CC-BY-4.0) is the safest for demos. The customer's
own footage (with permission) is the only fully realistic test for their domains.

## 8. Evaluation protocol

The main accuracy check is the long-video benchmark (`video_grounding/scripts/heldout_bench.py`; §5.1).
Charades-STA is retained in the report only for paired parameter ablations. The table below is the protocol for
customer footage and is **not yet executed**.

| Item | Definition |
|---|---|
| Ground truth | 20–30 hand-labelled clips across 3–5 videos, two action types, boundaries to ±0.5 s |
| Metrics | Event recall, R@IoU 0.3/0.5/0.7, complete-clip rate, boundary adjustment (seconds), proposals per minute, engine real-time factor (RTF), upload-to-candidates latency, per-stage processing time, peak VRAM |
| Protocol | One prompt per video; windowed inference with fixed config; record model revision, prompt template, hardware, video duration/resolution, verification setting and model-loaded state; measure cold and warm runs separately |
| Speed protocol | Time one video × one prompt per job; report actual seconds and seconds / video duration for each pair. Separate model cold starts, model-warm/cache-empty searches and cache reuse; never infer product speed by averaging multi-prompt jobs. Measure representative 10–30 min pairs. For upload-to-candidates latency, include queueing, inference, persistence and preview extraction; exclude upload transfer and report manual delays. Report failures, sample count and median/p90 only for repeated runs. Thresholds TBD; report quality under the same configuration (REQUIREMENTS.md §6) |
| Reporting | `video_grounding/docs/EVALUATION.md`, with definitions, configuration, conclusions and linked score snapshots under `video_grounding/benchmarks/results/` (`2026-12-04/` for the current baseline, `2026-11-22/` for the previous measure) |
| Reference | Held-out long videos (YouCook2, ROAD) for accuracy, Charades-STA as reference only (possibly in-domain, unverified); TimeLens-Bench for KPI comparison; MEVA/DMD for customer-domain demos |

## 9. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| No written approval for cloud API on face videos | Blocks the Gemini verify stage only (off in the adapter); detection is self-hosted | Keep verify off; self-hosted VideoJev for customer data |
| Gemini Decision time-cell scoring loses recall under the tested fixed engine configuration | Missed candidates | Keep VideoJev as the detector; the experimental Gemini backend comparison and its limits are in §5.1; human review mandatory |
| VideoJev-4B misses KPI targets on product footage | Rework | Charades-STA (reference only) misses SPEC targets (EVALUATION.md); held-out long videos (2026-12-04) meet the 0.85 coverage target (cooking 0.903, driving 0.895) but driving is weak over chance (0.67) and complete clip rate for cooking is 0.79; product-footage run pending; human review mandatory |
| Test-dataset licences non-commercial | Cannot publish results | Clarify with customer; use MEVA for demos |
| Key expiry/leak | Operational and security incident | Secure channel, env vars, rotation, never commit |
| KPI targets unconfirmed | Cannot declare success | Confirm on 13 Nov |

## 10. Sources

- Requirements Definition v1.1 and Design Description v1.1 — `docs/inputs/2026-11-12/` (team documents)
- Datasets memo — `docs/inputs/2026-11-12/Datasets.pdf` (team document)
- Qwen2.5-VL-7B-Instruct card — <https://huggingface.co/Qwen/Qwen2.5-VL-7B-Instruct> (fetched 2026-11-05)
- SmolVLM2-2.2B-Instruct card — <https://huggingface.co/HuggingFaceTB/SmolVLM2-2.2B-Instruct> (fetched 2026-11-05)
- Qwen2.5-VL-3B-Instruct licence field `qwen-research` — <https://huggingface.co/Qwen/Qwen2.5-VL-3B-Instruct>
- Hardware: local `nvidia-smi` / CIM query, 2026-11-05; supervisor emails 2026-11-04/05/09
- Customer email CE-2 (Gemini access) — transcribed in `docs/customer/CUSTOMER_DECISIONS.md`

## Phase 5A benchmark harness

`scripts/benchmark_kpis.py` scores held-out YouCook2/ROAD runs and the 10/20/30-minute composites with explicit Event Recall, coverage, temporal IoU, complete-clip-rate, false-positive/review-load and runtime KPIs, writing JSON+CSV under ignored `eval_results/`. It supports `--model videojev|gemini`, `--dataset cooking|driving|long|demo`, `--prompt-mode raw|refined`, `--algorithm-mode baseline|improved` and `--max-videos`; `--run` executes real inference (Session 2 only). The `improved` preset uses the §3.1 dense-sampling/0.5-threshold configuration; `baseline` restores the pre-ablation triplet. Definitions and caveats are in [video_grounding/docs/EVALUATION.md](../video_grounding/docs/EVALUATION.md#4-phase-5a-benchmark-harness-and-algorithm-modes).
