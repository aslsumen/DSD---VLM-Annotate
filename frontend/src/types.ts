/**
 * TypeScript mirror of the FastAPI contract in `backend/app/schemas.py`.
 *
 * Timestamps inside candidates are *source-video-relative seconds* with a
 * half-open interval `[start_seconds, end_seconds)`.
 */

export type VideoStatus = "uploaded" | "ready" | "failed";
export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "canceled";
export type JobKind = "candidate_proposal" | "dataset_export";
export type ClipStatus = "pending" | "ready" | "failed" | "skipped";
export type Verdict = "true_positive" | "false_positive";
export type ReviewState = "unreviewed" | "reviewed";
/** `GET /api/v1/health` (public). */
export interface Health {
  status: "ok";
  app: string;
  version: string;
  environment: string;
  database: string;
  adapter: string;
  /** Whether this server emails invitations and password-reset links (absent on older servers). */
  email_delivery?: boolean;
}

/** `GET /api/v1/admin/email`: the settings the API runs with (never the SMTP password) and the outbox. */
export interface EmailService {
  enabled: boolean;
  backend: "disabled" | "smtp" | "console" | "custom";
  /** `package.module:Class` of a custom sender. */
  custom_backend: string | null;
  mail_from: string | null;
  public_url: string | null;
  smtp: {
    host: string;
    port: number;
    security: "starttls" | "ssl" | "none";
    username: string | null;
    timeout_seconds: number;
  } | null;
  max_attempts: number;
  templates_overridden: boolean;
  queue: { pending: number; sending: number; failed: number };
  /** The oldest email due now; null when none is due. */
  oldest_due_at: string | null;
  /** Start of the oldest sending attempt past the recovery timeout. */
  stuck_since: string | null;
  /** A pending email is late or a sending attempt may be stuck. */
  delivery_late: boolean;
  /** Emails that failed at least once, latest first. Their links are never returned. */
  issues: EmailIssue[];
}

export interface EmailIssue {
  id: number;
  kind: string;
  recipient: string;
  status: "pending" | "sending" | "failed";
  attempts: number;
  last_error: string;
  updated_at: string;
  /** When a pending email is tried again. */
  next_attempt_at: string | null;
}

/** `POST /api/v1/admin/email/test`. */
export interface EmailTestResult {
  to: string;
  sender: string;
}

/** `GET /api/v1/adapters`. */
export interface AdapterInfo {
  name: string;
  version: string;
  requires_gpu: boolean;
  available: boolean;
  default: boolean;
}

export interface AdaptersResponse {
  adapters: AdapterInfo[];
  default: string;
}

export interface Project {
  id: number;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
}

export interface DatasetStats {
  deletion_etag: string;
  videos: number;
  searches: number;
  total: number;
  reviewed: number;
}

export interface Dataset {
  deletion_etag: string;
  id: number;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
  created_by_id: number | null;
}

/** `GET/POST /datasets/{id}/members`. */
export interface DatasetMember {
  user_id: number;
  email: string;
  full_name: string;
  role: UserRole;
  created_at: string;
}

export interface Search {
  id: number;
  dataset_id: number;
  prompt: string;
  title: string | null;
  status: "queued" | "running" | "done" | "partial" | "failed";
  created_by_id: number | null;
  created_at: string;
  finished_at: string | null;
  error_message: string | null;
  total_videos: number;
  queued_videos: number;
  running_videos: number;
  done_videos: number;
  failed_videos: number;
  /** Subset of failed_videos whose job was explicitly canceled. */
  canceled_videos?: number;
  candidates_total: number;
  reviewed_total: number;
  /** 0..1, mean per-video progress (running videos count their job progress). */
  progress: number;
  /** Earliest claimed video job, or null before any worker starts. */
  started_at?: string | null;
  /** Batch elapsed seconds (live while queued/running; frozen at the last finish). */
  elapsed_seconds?: number;
}

export interface SearchDetail extends Search {
  videos: {
    id: number;
    search_id: number;
    video_id: number;
    job_id: number | null;
    status: "queued" | "running" | "done" | "failed";
    error_message: string | null;
  }[];
  /** Ready videos of the dataset this search has not run on yet (DS-7). */
  new_videos?: number;
}

export interface SearchInput {
  prompt: string;
  title?: string;
  adapter_name?: string;
}

export interface ActionDefinition {
  id: number;
  project_id: number;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
}

export interface Video {
  id: number;
  dataset_id: number | null;
  project_id: number | null;
  original_filename: string;
  content_type: string;
  size_bytes: number;
  checksum_sha256: string;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  /** Number of frames when the video is frame-accurate (fps is then exact), else null. */
  frame_count: number | null;
  status: VideoStatus;
  error_message: string | null;
  created_at: string;
}

/** Stage in progress (only while the job runs, for its current attempt). */
export interface JobStageLive {
  stage: string;
  started_at: string;
  total: number;
  done: number;
  processed: number;
  skipped: number;
  failed: number;
  cut_s: number;
  model_s: number;
  cache_hits: number;
  oom_retries: number;
  pass: number;
  query_index: number;
  query_count: number;
}

/** A finished stage; counters exist only for the stages that have them. */
export interface JobStageSummary {
  status: "done" | "empty" | "interrupted";
  seconds: number;
  total?: number;
  processed?: number;
  skipped?: number;
  failed?: number;
  cut_s?: number;
  model_s?: number;
  cache_hits?: number;
  oom_retries?: number;
  passes?: number;
}

export interface JobStages {
  v: number;
  attempt: number;
  resumed: boolean;
  plan: string[];
  live: JobStageLive | null;
  summary: Record<string, JobStageSummary>;
}

export interface Job {
  id: number;
  kind: JobKind;
  status: JobStatus;
  project_id: number | null;
  video_id: number | null;
  action_id: number | null;
  export_id: number | null;
  progress: number;
  attempts: number;
  max_attempts: number;
  adapter_name: string | null;
  adapter_version: string | null;
  error_code: string | null;
  error_message: string | null;
  /** Stage detail of candidate proposal jobs; null for other jobs and runs before stages existed. */
  stages?: JobStages | null;
  /** Server clock when the response was built: stage elapsed times are measured against it. */
  server_now?: string;
  available_at: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface DatasetExport {
  id: number;
  project_id: number | null;
  dataset_id: number | null;
  format: "zip" | "openlabel" | "activitynet" | "thumos";
  status: "queued" | "running" | "ready" | "failed";
  include_unreviewed: boolean;
  /** EXP-2: rejected candidates were exported as negatives, with their clips. */
  include_rejected: boolean;
  item_count: number;
  size_bytes: number | null;
  error_message: string | null;
  created_at: string;
  finished_at: string | null;
  has_file: boolean;
}

export interface ExportCreated {
  export: DatasetExport;
  job: Job;
}

export interface Annotation {
  verdict: Verdict;
  corrected_start_seconds: number | null;
  corrected_end_seconds: number | null;
  note: string;
  reviewer_user_id: number | null;
  reviewer: string;
  created_at: string;
  updated_at: string;
}

export interface AnnotationInput {
  verdict: Verdict;
  corrected_start_seconds?: number;
  corrected_end_seconds?: number;
  note?: string;
  reviewer?: string;
}

export interface Candidate {
  search_id: number | null;
  id: number;
  job_id: number;
  video_id: number;
  action_id: number | null;
  start_seconds: number;
  end_seconds: number;
  preview_start_seconds: number;
  preview_end_seconds: number;
  rank: number;
  score: number;
  model_notes: string;
  clip_status: ClipStatus;
  clip_error: string | null;
  review_state: ReviewState;
  annotation: Annotation | null;
}

export interface ApiErrorBody {
  code: string;
  message: string;
  details?: Record<string, unknown> | null;
}

// --------------------------------------------------------------------------- //
// Accounts (Sprint 3 auth API, `backend/app/api/auth.py`)
// --------------------------------------------------------------------------- //

/** Global roles (Requirements Definition v1.2, §3.1). */
export type UserRole = "administrator" | "dataset_admin" | "annotator";

export interface User {
  id: number;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
}

export interface LoginResponse {
  access_token: string;
  token_type: "bearer";
  expires_at: string;
  user: User;
}

export interface InvitationCreated {
  id: number;
  email: string;
  role: UserRole;
  expires_at: string;
  /** Returned once. Without email delivery the inviter shares the link; with it, it is a fallback. */
  token: string;
  /** `queued`: an invitation email is waiting for delivery. Absent on older servers, like `not_configured`. */
  email_delivery?: "queued" | "not_configured";
}

/** `POST /auth/password-reset/links` (Administrator only; shown once). */
export interface PasswordResetLink {
  id: number;
  user_id: number;
  email: string;
  expires_at: string;
  token: string;
}

// --------------------------------------------------------------------------- //
// Prompt refinement (`POST /prompts/refine`)
// --------------------------------------------------------------------------- //

export interface PromptRefineInput {
  prompt: string;
  instructions?: string;
}

export interface PromptRefineResult {
  refined_prompt: string;
  improvements: string[];
  suggestions: string[];
  model: string | null;
}


/** `GET /api/v1/admin/benchmarks` (Administrators only; committed snapshot + optional local overlay). */
export interface BenchmarkRun {
  id: string;
  video: string;
  duration_seconds: number;
  model: string;
  algorithm_mode: string;
  prompt_mode: string;
  evidence_scope: string;
  metrics: Record<string, number | null>;
  runtime: Record<string, number | string[] | null>;
}

export interface BenchmarkCandidate {
  model: string;
  role: string;
  decision: string;
  probe?: string;
  refine_success: number | null;
  refine_attempts: number | null;
  refine_median_latency_s: number | null;
  detect_success: number | null;
  detect_attempts: number | null;
  detect_median_latency_s: number | null;
  detect_recall_iou03: number | null;
  detect_recall_iou05: number | null;
  detect_mean_temporal_iou: number | null;
  detect_false_positives: number | null;
  detect_precision: number | null;
  note?: string;
}

export interface BenchmarkExample {
  video_id: string;
  model: string;
  gt_interval_s: [number, number];
  raw_prompt: string;
  refined_prompt: string;
  raw_prediction_s: number[];
  raw_iou: number;
  raw_recall_iou03: number;
  raw_recall_iou05: number;
  refined_prediction_s: number[];
  refined_iou: number;
  refined_recall_iou03: number;
  refined_recall_iou05: number;
  iou_delta: number;
  note?: string;
}

export interface AdminBenchmarks {
  schema: string;
  generated_at: string;
  title: string;
  scope: string;
  environment: Record<string, string>;
  kpi_runs: BenchmarkRun[];
  model_selection: {
    audited_at: string;
    listed_model_count: number;
    primary: string;
    fallback: string;
    method?: string;
    cost_note?: string;
    candidates: BenchmarkCandidate[];
    eliminated: { model: string; reason: string }[];
  };
  tuning_note: { status: string; summary: string };
  raw_vs_refined_examples: BenchmarkExample[];
  long_video_stress: {
    dataset: string;
    video_seconds: number;
    prompt: string;
    gt_interval_s: [number, number];
    final_status: string | null;
    queue_wait_s: number | null;
    job_elapsed_s: number | null;
    stages: Record<string, { seconds: number | null; processed: number | null; total: number | null }>;
    engine: {
      window_counts?: Record<string, number> | null;
      inference_ms_total?: number | null;
      peak_vram_mb?: number | null;
      oom_downgrades?: number | null;
      failed_attempts?: number | null;
      permanent_failed_windows?: number | null;
    };
    candidates?: Record<string, number | null> | null;
    cooperative_cancel_restart?: {
      search: string;
      cancel_http: number;
      after_cancel: { status: string; canceled_videos: number; error_message: string };
      retry_http: number;
      retry_status: string;
      retry_elapsed_s: number;
    };
    limitations?: string;
  };
  historical_reference: {
    label: string;
    videos: number;
    cooking: Record<string, number>;
    driving: Record<string, number>;
    caveat: string;
  };
  adapter_contract: {
    adapter_protocol: {
      module: string;
      members: { name: string; type: string; description: string }[];
      request_fields: string[];
      proposal_fields: string[];
      current_adapters: string[];
      register_in: string;
    };
    benchmark_entry_point: {
      script: string;
      description: string;
      commands: string[];
      flags: string[];
      outputs: string[];
      extension_steps: string[];
    };
    kpi_json_schema: {
      version: string;
      required_sections: string[];
      config_fields: string[];
      aggregate_metrics: string[];
      runtime_fields: string[];
      unit_fields: string[];
      scoring: string;
    };
    historical_boundary: string;
  };
  verifier_architecture: {
    status: string;
    mvp_consolidation: string;
    extension_hook: string;
  };
  evidence_notes: string[];
  sources: { snapshot: string; local_overlay: string; local_overlay_count: number };
  local_overlay: {
    id: string;
    model: string;
    dataset: string;
    prompt_mode: string;
    algorithm_mode: string;
    n_units: number | null;
    event_recall_iou03: number | null;
    event_recall_iou05: number | null;
    temporal_miou: number | null;
    coverage: number | null;
    complete_clip_rate: number | null;
    false_positives_iou03: number | null;
    total_processing_seconds: number | null;
    peak_vram_mb: number | null;
    errors: string[];
  }[];
}
