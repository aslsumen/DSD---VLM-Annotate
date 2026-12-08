# Gemini grounding controlled evaluation

Generated: 2026-12-08T14:56:23+00:00  
Model: `gemini-3.5-flash-lite` (`gemini-3.6-flash` returned 503/504 high-demand/deadline during the run; the
production default remains `gemini-3.6-flash`)  
Synthetic video: 54 s, 128x128, 10 fps, red square at `[4k+1, 4k+3]` for k=0..12.  
No video, key or temporary file is stored in the repository.

## Results

| mode | provider raw | adapter validated | worker ranked | provider recall | adapter recall | retention | false positives | duplicates | boundary MAE (s) | latency (s) | total tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| single-batch | 8 | 8 | 8 | 53.8% | 53.8% | 100.0% | 1 | 0 | 2.857 | 8.367 | 59396 |
| windowed | 6 | 6 | 6 | 46.2% | 46.2% | 100.0% | 0 | 0 | 2.333 | 38.858 | 60320 |

## Recommendation

Delta adapter recall windowed-minus-single: **-7.7%**.  
Delta total tokens windowed-minus-single: **+924**.  
windowed batching is a candidate for Beta **only if** it continues to match or beat single-batch recall on real footage while keeping requests inside the free-tier budget; the current default stays single-batch until that validation is done.

## Raw machine-readable result

```json
[
  {
    "adapter": {
      "count": 8,
      "duplicates": 0,
      "events": [
        [
          1.0,
          4.0
        ],
        [
          6.0,
          12.0
        ],
        [
          16.0,
          21.0
        ],
        [
          23.0,
          26.0
        ],
        [
          28.0,
          34.0
        ],
        [
          40.0,
          43.0
        ],
        [
          45.0,
          49.0
        ],
        [
          51.0,
          53.0
        ]
      ],
      "false_positives": 1,
      "matched": 7,
      "mean_boundary_abs_error_seconds": 2.857,
      "recall": 0.5385
    },
    "adapter_retention": 1.0,
    "adapter_validated_count": 8,
    "batches": 1,
    "latency_seconds": 8.367,
    "mode": "single-batch",
    "provider": {
      "count": 8,
      "duplicates": 0,
      "events": [
        [
          1.0,
          4.0
        ],
        [
          6.0,
          14.0
        ],
        [
          16.0,
          21.0
        ],
        [
          23.0,
          26.0
        ],
        [
          28.0,
          38.0
        ],
        [
          40.0,
          43.0
        ],
        [
          45.0,
          49.0
        ],
        [
          51.0,
          53.0
        ]
      ],
      "false_positives": 1,
      "matched": 7,
      "mean_boundary_abs_error_seconds": 3.714,
      "recall": 0.5385
    },
    "provider_raw_count": 8,
    "requests": 1,
    "token_usage": {
      "candidates_token_count": 345,
      "prompt_token_count": 59051,
      "total_token_count": 59396
    },
    "window_seconds": null,
    "worker_ranked_count": 8
  },
  {
    "adapter": {
      "count": 6,
      "duplicates": 0,
      "events": [
        [
          1.0,
          3.0
        ],
        [
          5.0,
          9.0
        ],
        [
          13.0,
          19.0
        ],
        [
          25.0,
          31.0
        ],
        [
          37.0,
          43.0
        ],
        [
          49.0,
          51.0
        ]
      ],
      "false_positives": 0,
      "matched": 6,
      "mean_boundary_abs_error_seconds": 2.333,
      "recall": 0.4615
    },
    "adapter_retention": 1.0,
    "adapter_validated_count": 6,
    "batches": 5,
    "latency_seconds": 38.858,
    "mode": "windowed",
    "provider": {
      "count": 6,
      "duplicates": 0,
      "events": [
        [
          1.0,
          3.0
        ],
        [
          5.0,
          9.0
        ],
        [
          13.0,
          19.0
        ],
        [
          25.0,
          32.0
        ],
        [
          37.0,
          44.0
        ],
        [
          49.0,
          51.0
        ]
      ],
      "false_positives": 0,
      "matched": 6,
      "mean_boundary_abs_error_seconds": 2.667,
      "recall": 0.4615
    },
    "provider_raw_count": 6,
    "requests": 5,
    "token_usage": {
      "candidates_token_count": 282,
      "prompt_token_count": 60038,
      "total_token_count": 60320
    },
    "window_seconds": 12.0,
    "worker_ranked_count": 6
  }
]
```
