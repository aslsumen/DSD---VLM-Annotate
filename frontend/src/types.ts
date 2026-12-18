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

export interface Dataset {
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
  /** Returned once: no mail transport exists yet, so the inviter shares the link. */
  token: string;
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
