export type Role = "admin" | "reviewer" | "viewer";
export type Tier = "all_passed" | "partial" | "critical_failure" | "not_evaluable";

export interface User {
  id: string;
  email: string;
  display_name: string;
  role: Role;
  is_active: boolean;
}

export interface Page<T> {
  items: T[];
  page: number;
  page_size: number;
  total: number;
  pages: number;
}

export interface TaskSummary {
  id: string;
  task_key: string;
  slug: string;
  title: string;
  category: string;
  subcategory: string;
  difficulty: "easy" | "medium" | "hard";
  public_tests: number;
  hidden_tests: number;
  has_performance: boolean;
}

export interface TestCaseOut {
  case_key: string;
  visibility: "public" | "hidden";
  critical: boolean;
  tags: string[];
  description?: string | null;
  expected_source: string;
  input_display?: string;
  expected_display?: string;
}

export interface TaskDetail extends TaskSummary {
  description: string;
  input_spec: string;
  output_spec: string;
  constraints: string[];
  expected_behavior: string;
  known_failure_patterns: { id: string; description: string }[];
  invocation: { kind: string; entry_point: string };
  comparison: Record<string, unknown>;
  limits: { timeout_s: number; memory_mb?: number | null };
  performance: { sizes: number[]; repeats: number; timeout_s: number; note?: string | null } | null;
  examples: TestCaseOut[];
  content_sha256: string;
  dataset_version: string;
  candidate_count: number;
  reference_code?: string;
}

export interface Identity {
  kind: string;
  title: string;
  rationale: string;
  expected_outcome?: string | null;
  synthetic: boolean;
  source?: string | null;
}

export interface Solution {
  id: string;
  task_key: string;
  candidate_key: string;
  origin: string;
  code_sha256: string;
  lines: number;
  identity: Identity | null;
  code?: string;
}

export interface Run {
  id: string;
  name: string | null;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  executor: string;
  config: Record<string, unknown>;
  progress: { tasks_total?: number | null; tasks_done?: number; current?: string | null };
  environment: Record<string, unknown>;
  error: string | null;
  dataset_version: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Growth {
  exponent: number;
  r_squared: number;
  label: string;
  points_used: number[];
  caveats: string[];
}

export interface EvaluationSummary {
  id: string;
  run_id: string;
  task_key: string;
  task_title: string;
  category: string;
  difficulty: string;
  candidate_id: string | null;
  candidate_key: string;
  is_reference: boolean;
  kind: string | null;
  status: string;
  detail: string | null;
  tier: Tier | null;
  tier_reason: string | null;
  composite: number | null;
  rank: number | null;
  components: Record<string, number | null>;
  counts: Record<string, number>;
  coverage_ratio: number | null;
  growth: Growth | null;
  memory_growth: Growth | null;
}

export interface TestResultOut {
  case_key: string;
  visibility: "public" | "hidden";
  critical: boolean;
  tags: string[];
  status: string;
  duration_ms: number | null;
  peak_memory_bytes: number | null;
  error_type: string | null;
  error_line: number | null;
  input_display: string;
  expected_display: string | null;
  actual_display: string | null;
  reason: string | null;
  error_message: string | null;
  traceback: string | null;
}

export interface PerfPointOut {
  workload_key: string;
  size: number;
  status: string;
  median_ms: number | null;
  stats: Record<string, number | boolean | null>;
  timings_ms: number[];
  peak_memory_bytes: number | null;
  output_verified: boolean | null;
  verification_note: string | null;
  error: string | null;
}

export interface StaticFinding {
  tool: string;
  rule: string;
  severity: string;
  message: string;
  file: string;
  line: number | null;
  column: number | null;
}

export interface ComponentDetail {
  score: number | null;
  weight: number;
  evidence: Record<string, unknown>;
  note: string | null;
}

export interface EvaluationDetail extends EvaluationSummary {
  identity: Identity | null;
  code: string | null;
  code_sha256: string;
  structure: Record<string, unknown>;
  coverage: { ratio: number; executed_lines: number; executable_lines: number; missed_lines: number[] } | null;
  execution: Record<string, unknown>;
  limitations: string[];
  explanation: string[];
  components_detail: Record<string, ComponentDetail>;
  tests: TestResultOut[];
  performance: { summary: { growth: Growth | null; memory_growth: Growth | null; note?: string } | null; points: PerfPointOut[] };
  static: { findings: StaticFinding[]; metrics: Record<string, any>; tools: Record<string, { status: string; version?: string }> };
}

export interface Criterion {
  id: string;
  name: string;
  question: string;
  anchors: Record<string, string>;
}
