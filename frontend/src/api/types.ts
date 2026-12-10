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

export interface Edition {
  schema_version: string;
  edition_id: string;
  generated_at: string;
  scope_note: string;
  input: { day2_schema_version: string; day2_run_id: string | null; ingestion_run_id: string | null; ranking_reference_time: string | null; source_sha256: string };
  counts: Record<string, number>;
  stats: EditionStats;
  sections: Section[];
}

export interface GenerateResponse {
  edition_id: string;
  generated_at: string;
  mode: string;
  story_count: number;
  section_counts: Record<string, number>;
  needs_review_count: number;
  stats: EditionStats;
  latest_url: string;
}
