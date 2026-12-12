// Types mirror the backend's edition.v1 schema (app/publishing/digest.py) and the generate response (app/api.py).

export type CategoryKey = "fundraising" | "talent_move" | "startup_hiring" | "company_spotlight";

export interface ConflictRef { cluster_id: string; headline: string | null }

export interface Story {
  rank: number;
  section_rank: number;
  cluster_id: string;
  category: CategoryKey;
  headline: string;
  headline_from_source_title: boolean;
  data: Record<string, unknown>;
  unverified_fields: string[];
  partial_fields: string[];
  summary: string | null;
  source_urls: string[];
  published_at: string | null;
  needs_review: boolean;
  review_reasons: string[];
  review_notes: string[];
  uncertain_claims: string[];
  conflicts_with: ConflictRef[];
  merged_duplicate_cluster_ids: string[];
  score: number | null;
  support_level: string | null;
  verification_score: number | null;
}

export interface Section {
  category: CategoryKey;
  label: string;
  story_count: number;
  needs_review_count: number;
  stories: Story[];
}

export interface LlmStats {
  provider: string | null; model: string | null; requests: number | null; retries: number | null;
  repair_attempts: number | null; input_tokens: number | null; output_tokens: number | null;
  usage_complete: boolean | null; estimated_cost_usd: number | null;
}

export interface EditionStats {
  clusters_processed: number | null; clusters_extracted: number | null; stories_published: number;
  stories_filtered: number; duplicates_merged: number; conflicts_flagged: number; stories_needs_review: number;
  extractions_failed: number; extractions_skipped: number; inputs_truncated: number | null;
  source_urls_in_published_stories: number; distinct_source_domains: number; articles_processed: number | null;
  llm: LlmStats;
}

/** live = real sources + real LLM; fixture = synthetic demo data; imported = a Day 2 file supplied by local tooling. */
export type EditionMode = "live" | "fixture" | "imported";
export type GenerateMode = "live" | "fixture";

export interface SourceMetric {
  name: string; ok: boolean; error: string | null; articles_kept: number; articles_full_text: number;
  article_fetch_failures: number; duration_s: number | null;
}

export interface IngestionInfo {
  run_id: string | null; sources_total: number; sources_succeeded: number; sources_failed: number;
  articles_fetched: number; articles_full_text: number; articles_feed_text_only: number; articles_without_text: number;
  story_clusters: number; clusters_without_usable_text: number; clusters_deferred_by_cap: number; clusters_sent_to_llm: number;
  sources: SourceMetric[];
}

/** GET /editions/generate/status. Only stages the backend really passes through are ever reported. */
export interface GenerateStatus {
  state: "idle" | "running" | "succeeded" | "failed";
  mode?: string;
  stage?: "ingesting" | "extracting" | "publishing" | null;
  stage_label?: string | null;
  clusters_total?: number | null;
  provider?: string | null;
  model?: string | null;
  elapsed_s?: number;
  error?: { code: string; message: string } | null;
}

export interface Edition {
  schema_version: string;
  edition_id: string;
  generated_at: string;
  mode: EditionMode;
  ingestion: IngestionInfo | null;
  scope_note: string;
  input: { day2_schema_version: string; day2_run_id: string | null; ingestion_run_id: string | null; ranking_reference_time: string | null; source_sha256: string };
  counts: Record<string, number>;
  stats: EditionStats;
  sections: Section[];
}

export interface GenerateResponse {
  edition_id: string;
  generated_at: string;
  mode: EditionMode;
  story_count: number;
  section_counts: Record<string, number>;
  needs_review_count: number;
  stats: EditionStats;
  latest_url: string;
}
