# Dataset Format (export schema 1.2)

An export is a ZIP produced by the worker. It is designed so a third party can use the dataset **without**
the VLM Annotate database.

```text
vlm-annotate-project-<id>-<YYYYMMDD-HHMMSS>.zip   (dataset exports: vlm-annotate-dataset-<id>-…)
├── manifest.json
├── labels.csv
├── openlabel.json
├── README.txt
└── clips/
    └── candidate_00001.mp4 ...
```

## 1. Units and precedence (normative)

- All times are **seconds**, floating point, relative to the **start of the source video**.
- Intervals are **half-open** `[start, end)`.
- Effective label interval: **`corrected` if present, else `proposal`** (`final` in the manifest).
- `preview` is the padded window of the review-time preview clip (audit info only); it is not exported and is never the label. The exported clip is cut at `final`.
- `verdict` is `true_positive`, `false_positive`, or — only when the export explicitly included
  unreviewed items — `unreviewed`.

## 2. `manifest.json`

```json
{
  "schema_version": "1.2",
  "exported_at": "2026-11-05T17:07:33+00:00",
  "project": {"id": 1, "name": "Smoke project"},
  "units": "seconds, source-video-relative, half-open [start, end)",
  "include_unreviewed": false,
  "item_count": 1,
  "items": [
    {
      "candidate_id": 1,
      "verdict": "true_positive",
      "review_state": "reviewed",
      "video": {
        "id": 1,
        "original_filename": "synthetic_2min.mp4",
        "duration_seconds": 120.0,
        "fps": 30.0,
        "frame_count": 3600,
        "checksum_sha256": "…64 hex chars…"
      },
      "action": {
        "id": 1,
        "name": "person waves",
        "description": "a person waves at the camera with their right hand"
      },
      "job": {"id": 1, "adapter_name": "mock", "adapter_version": "1.0.0"},
      "proposal": {"start_seconds": 5.108, "end_seconds": 9.231, "score": 0.95},
      "preview": {"start_seconds": 4.108, "end_seconds": 10.231},
      "corrected": {"start_seconds": 5.6, "end_seconds": 8.6},
      "final": {"start_seconds": 5.6, "end_seconds": 8.6, "start_frame": 168, "end_frame": 257},
      "clip": {"file": "clips/candidate_00001.mp4", "status": "ready", "start_seconds": 5.6, "end_seconds": 8.6},
      "note": "synthetic check",
      "reviewed_at": "2026-11-05T17:07:33+00:00",
      "provenance": {
        "adapter": "mock",
        "adapter_version": "1.0.0",
        "mock": true,
        "proposal_clamped": false
      }
    }
  ]
}
```

| Field | Meaning |
|---|---|
| `proposal` | Raw model output (after bound clamping), original source-relative seconds |
| `preview` | Window of the review-time preview clip (proposal ± padding, capped); **not** exported, kept for audit |
| `corrected` | Human correction or `null` |
| `final` | Interval a consumer should train/evaluate on |
| `clip` | `{file, status, start_seconds, end_seconds}`: the exported clip, cut at `final` (`start_seconds`/`end_seconds` equal `final`; the duration is their difference). `status` is `ready` or `failed`; `file` is `null` when the cut failed |
| `provenance.mock` | **`true` means the intervals are not model predictions** |
| `job.adapter_name` / `job.adapter_version` | `videojev` / `videojev-4b-<engine version>` for real-model items. The manifest does not record the engine config, model revision, `min_event_score` or sampling; keep those with the deployment (`VLM_VIDEOJEV_CONFIG`). Candidates from `videojev` are `proposal` intervals with `score` = the engine's peak score; they are still unreviewed model output, not ground truth |
| `provenance.proposal_clamped` | The model returned out-of-range boundaries that were clamped |
| `video.frame_count` | Number of frames when the video is **frame-accurate**, else `null`. Frame-accurate = MP4/MOV/M4V whose every frame time lies within 0.25 frame of `i / fps` (encoder jitter and slow drift are fine; variable frame rate is not) and that starts at 0 |
| `video.fps` | Frames per second probed at upload; `null` when unknown. For frame-accurate videos it is the exact rate (`24000/1001` is `23.976023976…`, not `23.98`) |
| `final.start_frame` / `final.end_frame` | Only for frame-accurate videos, else `null`: first and **last included** frame (inclusive, counted from 0). `end_frame` is one less than `frame_at(end_seconds)`; seconds stay half-open |

**Frame rule.** A boundary in seconds names the first frame at or after it: `frame_at(t) = floor(t × fps + 0.5)`; the edge of frame *n* is `n / fps` (stored with three decimals, which is why the rule rounds to the nearest frame instead of flooring). Frame-accurate items have both `final` boundaries on frame edges, `start_frame = frame_at(start_seconds)` and `end_frame = frame_at(end_seconds) − 1`. The exported clip holds exactly frames `start_frame … end_frame` of the source (the first clip frame is `start_frame`, the clip has `end_frame − start_frame + 1` frames). Items from videos without a frame index are cut in seconds as before and have `null` frame fields.
| `video.checksum_sha256` | SHA-256 of the uploaded source file, for traceability |

A **dataset export** (one per dataset, all of its searches) has `"dataset": {"id", "name"}` instead of
`"project"`. Every item carries `"search": {"id", "title", "prompt"}` (`null` for project exports) and `"action"`
is `null` for search candidates. Each item also carries one canonical **`action_name`** and its
**`action_name_source`** (`action`, `short_name`, `prompt` or `none`). The label priority is: legacy action name,
then a dataset search's short name, then its prompt. If the stored short name and prompt are identical ignoring
case/whitespace (e.g. an auto-title or copied refined prompt), the prompt spelling is used once as the action
label instead of becoming a second, slightly different label. `labels.csv` `action_name`, `manifest.json`
`items[].action_name` and OpenLABEL `actions.<id>.type` always carry the same value; the label is never the
short name and prompt concatenated. The detector instruction is stored separately as `prompt` (CSV `prompt`
column, manifest `search.prompt`/`action.description`, OpenLABEL `action_data.text.prompt`). The mock flag and
review timestamp remain separate; reviewer names are never exported.

## 3. `labels.csv`


**Spreadsheet safety:** text cells that could be interpreted as spreadsheet
formulas (starting with `=`, `+`, `-`, `@`, possibly after leading whitespace)
— including values starting with a tab or carriage return — are prefixed with `'` so they open as inert text in Excel/Sheets. `manifest.json`
and `openlabel.json` always preserve the original, unmodified values.

One row per exported item, UTF-8, comma-separated:

```csv
candidate_id,verdict,video_id,video_filename,action_name,start_seconds,end_seconds,proposal_start_seconds,proposal_end_seconds,score,clip_file,reviewed_at,note,prompt,start_frame,end_frame
1,true_positive,1,synthetic_2min.mp4,person waves,5.6,8.6,5.108,9.231,0.95,clips/candidate_00001.mp4,2026-11-05T17:07:33+00:00,synthetic check,a person waves at the camera with their right hand,168,257
```

`start_seconds`/`end_seconds` are the **final** interval. Nuance (proposal vs correction) is preserved in the
manifest, so CSV consumers can choose the simple view without losing the audit trail.

## 4. Clips

- Container: MP4, H.264 video (scaled to max width 1280, even height) + AAC audio when the source has audio,
  `+faststart` for streaming.
- Cut from the source video at the **final** interval `[final.start, final.end)` (the human correction if present, else the proposal), with no padding and no duration cap, so the clip matches the label exactly. A long interval gives a long clip and a larger ZIP (the export fails if the ZIP exceeds `VLM_MAX_EXPORT_BYTES`); one cut that exceeds the extractor timeout is reported as failed like any other cut failure. The review-time preview clip is not exported.
- Filename: `clips/candidate_<zero-padded id>.mp4`.
- A clip that could not be cut (media error, timeout, missing source file, empty interval) is omitted and reported as `clip.status = "failed"` with `file = null`; the rest of the export is unaffected.

## 5. `openlabel.json`

The same labels as `manifest.json`, expressed as OpenLABEL 1.0.0
(ASAM). The file validates against the official schema, vendored unchanged as
[`export/openlabel_json_schema-v1.0.0.json`](export/openlabel_json_schema-v1.0.0.json) (source:
<https://github.com/Vicomtech/video-content-description-VCD/blob/master/schema/openlabel_json_schema-v1.0.0.json>,
MIT license), and against the profile [`export/export-schema.json`](export/export-schema.json) (draft-07), which
adds the required fields below. A generated example is [`export/export-example.json`](export/export-example.json).

Conventions (normative):

- Times are seconds from the start of the source video; intervals are half-open `[start, end)`.
- One OpenLABEL action per exported candidate; the action key is the `candidate_id`. Candidates that share an
  `action_id` belong to the same VLM Annotate action (prompt).
- `t_start_s` / `t_end_s` are the **final** interval; `original_t_*` are the model proposal. The review-time
  preview window is not exported; `clip_file` (when present) is cut at the final interval.
- All IDs are VLM Annotate database IDs.
- The official schema allows only `name`, `type`, `action_data`, `action_data_pointers`, `frame_intervals`,
  `ontology_uid` and `resource_uid` on an action; every VLM Annotate field is therefore an `action_data` entry
  (`num`, `text` or `boolean`, each `{"name", "val"}`).

| Location | Field | Meaning |
|---|---|---|
| `metadata` | `schema_version` | OpenLABEL version, `1.0.0` |
| `metadata` | `name`, `project` | `VLM Annotate export: <project>`, project name |
| `metadata` | `exported_at` | ISO 8601; equals `manifest.json` `exported_at` |
| `metadata` | `time_unit`, `interval_convention` | `seconds`; `source-video-relative, half-open [start, end)` |
| `streams.video_<id>` | `type`, `uri` | `camera`; original file name of the upload |
| `streams.video_<id>.stream_properties` | `video_id`, `checksum_sha256` | Always present |
| `streams.video_<id>.stream_properties` | `duration_s`, `fps` | Omitted when unknown |
| `streams.video_<id>.stream_properties` | `frame_count` | Only for frame-accurate videos |
| `actions.<candidate_id>` | `name` | `<action name as lowercase [a-z0-9] slug, "_" separated>_<candidate_id>` (`action_<candidate_id>` when the slug is empty or there is no action) |
| `actions.<candidate_id>` | `type` | Action name (the label); empty string without action |
| `actions.<candidate_id>` | `frame_intervals` | Only for frame-accurate videos: `[{"frame_start", "frame_end"}]`, **closed** (both frames included) = `final.start_frame`, `final.end_frame` |
| `action_data.num` | `action_id` | VLM Annotate action ID (omitted without action) |
| `action_data.num` | `t_start_s`, `t_end_s` | Final interval |
| `action_data.num` | `original_t_start_s`, `original_t_end_s`, `score` | Model proposal and its score |
| `action_data.text` | `stream` | Key in `streams` |
| `action_data.text` | `prompt` | Action description sent to the detector |
| `action_data.text` | `review_status` | `true_positive`, `false_positive` or `unreviewed` |
| `action_data.text` | `reviewed_at` | Only when the candidate has an annotation; annotator identity is deliberately excluded |
| `action_data.text` | `clip_file` | Only when `clip.file` is set |
| `action_data.text` | `model`, `model_version` | Detector adapter name and version |
| `action_data.boolean` | `corrected` | A human correction exists |
| `action_data.boolean` | `proposal_clamped` | The model returned out-of-range boundaries that were clamped |
| `action_data.boolean` | `score_calibrated` | Always `false`: no detector score is calibrated yet |
| `action_data.boolean` | `mock` | `true` means the intervals are not model predictions |

### Differences from the 2026-11-18 client draft (PDF)

- `attributes` became `action_data` (the official container).
- `stream` moved from the action into `action_data` text, because the official schema forbids extra action keys.
- The stream key is `video_<id>` instead of the file stem, because file names can repeat.
- `duration_s` and `checksum_sha256` moved into `stream_properties`; `fps` was added (the backend probes it).
- `model`, `model_version` and `mock` moved from `metadata` to each action, because one project export can
  contain candidates from different detectors.

## 6. `README.txt`

Mirrors the units and precedence rules and states how many items came from the mock adapter. It travels with
the dataset so the rules cannot be lost.

## 7. Validation checklist for consumers

1. `schema_version` is `1.2`.
2. For every item: `0 ≤ final.start < final.end ≤ video.duration_seconds`.
3. `final` equals `corrected` when `corrected` is non-null, otherwise `proposal`.
4. Every non-null `clip.file` exists in the archive and decodes.
5. `openlabel.json` action keys equal the manifest `candidate_id` values, and each `stream` text names a key in `streams`.
6. If `provenance.mock` is true, do not present the dataset as model-labelled ground truth. Real-adapter items are model proposals until a reviewer has labelled them.

## 8. Versioning

Adding fields is backward-compatible; changing units, precedence, clip semantics or the `verdict` domain requires a new
`schema_version` (`1.2`: frame fields `video.frame_count`, `final.start_frame`/`end_frame`, CSV `start_frame`/`end_frame`, OpenLABEL `frame_intervals`, and frame-exact clips for frame-accurate videos; `1.1`: `clip` is cut at `final` and carries its own window; `1.0` clips were the review preview). Planned additions: model confidence calibration, and an optional
COCO/ActivityNet adapter (Q-04).

## 2026-12-18 Phase 4 additions — optional standard formats and polarity

The default ZIP remains the OpenLABEL 1.0.0 bundle (`manifest.json`, `labels.csv`, `openlabel.json`,
`README.txt`, `clips/`). Selecting `format: "activitynet"` or `format: "thumos"` in
`POST /api/v1/datasets/{id}/exports` (or `/projects/{id}/exports`) adds one optional file to the same ZIP:

- **`activitynet.json`** — ActivityNet-localization-style JSON: `database` maps `video_<id>` to
  `{video_id, video_name, duration, fps, frame_count, checksum_sha256, annotations[]}`. Each annotation has
  `label` and `action_name` (the same canonical label as every other file), `prompt` (the detector instruction,
  kept separate), `segment: [final_start_seconds, final_end_seconds]`, `score`, `label_polarity`,
  `candidate_id`, `annotation_count`, `clip`, `mock`, `reviewed_at`, and frame bounds when applicable.
- **`thumos.csv`** — THUMOS-style flat detection CSV with columns
  `video_id,video_filename,label,action_name,start,end,score,label_polarity,candidate_id,annotation_count,prompt,clip_file,mock,reviewed_at,start_frame,end_frame`.
  `label` and `action_name` are the canonical label; `prompt` is separate; filenames/prompts are CSV-formula
  neutralised.

Every manifest item, `labels.csv` row (new `label_polarity` column), OpenLABEL action and optional format row
carries `label_polarity`: `positive` (`true_positive`), `negative` (`false_positive`) or `unreviewed`.
Only accepted candidates are included by default. Set `include_rejected=true` to add rejected candidates
with their clips as negative examples. Set `include_unreviewed=true` independently to add unreviewed rows.
No format contains reviewer ids or names. Existing readers keep working: the OpenLABEL bundle files and columns remain primary.
