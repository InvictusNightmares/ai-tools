export interface ReviewTotals {
  requests: number;
  total_tokens: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cost_usd: number | null;
  actual_cost_usd?: number | null;
  saved_cost_usd?: number | null;
  unpriced_requests: number;
}

export interface ReviewModelSummary {
  id: string;
  total_tokens: number;
  cost_usd: number;
  first_day: string;
}

export interface ReviewMonthSummary {
  month: string;
  cost_usd: number;
}

export interface ReviewSummary {
  year: number;
  first_used: string;
  from: string;
  to: string;
  days: number;
  active_days: number;
  streak_days: number;
  totals: ReviewTotals;
  models: ReviewModelSummary[];
  months: ReviewMonthSummary[];
  hourly_requests: number[] | null;
  weekend_requests: number;
  top_effort_tokens: number;
  cache_saving_usd: number;
  activity: Array<[hour: number, model: number, tokens: number]>;
}

export interface ReviewHighlights {
  since: string;
  concurrency: { peak: number; peak_at: string } | null;
  longest: { seconds: number; at: string; model: string; output_tokens: number } | null;
  clients: { since: string; items: Array<{ id: string; requests: number }> } | null;
}

export interface TeamEntry {
  id: string;
  name: string;
  region: string;
  tokens: number;
  requests: number;
  share: number;
  team_pool_share: number;
  active_users: number;
  rank: number;
}

export interface ReviewTeamsPayload {
  total_teams: number;
  current_id: string | null;
  current_rank: number | null;
  current_share: number | null;
  unattributed_tokens: number;
  items: TeamEntry[];
}

export interface CrewMonthEntry {
  month: string;
  active_users: number;
  tokens: number;
}

export interface ReviewCrewPayload {
  active_users: number;
  avg_tokens_per_user: number;
  peak_month: { month: string; active_users: number } | null;
  monthly: CrewMonthEntry[];
}

export interface ScopePayload {
  id: string;
  name: string;
  kind: 'department' | 'team';
  region: string;
  summary: ReviewSummary;
  highlights: ReviewHighlights | null;
  teams: ReviewTeamsPayload;
  crew: ReviewCrewPayload;
}

export interface WrappedBundle {
  schema_version: number;
  year: number;
  brand_name: string;
  generated_at: string;
  scopes: ScopePayload[];
}
