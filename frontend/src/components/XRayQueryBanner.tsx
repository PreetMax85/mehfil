import { Activity, Database } from 'lucide-react';
import type { SearchResponse } from '../types/api';

interface XRayQueryBannerProps {
  response: SearchResponse;
}

export function XRayQueryBanner({ response }: XRayQueryBannerProps) {
  const { query, normalized_query, mode, sql_latency_ms, rrf_config, results } = response;

  let semCount = 0;
  let ftsCount = 0;
  let trgmCount = 0;

  for (const row of results) {
    if (row.xray.semantic_rank != null) semCount++;
    if (row.xray.fts_rank != null) ftsCount++;
    if (row.xray.trgm_rank != null) trgmCount++;
  }

  return (
    <section
      aria-label="PostgreSQL DB X-Ray Telemetry"
      data-testid="xray-query-banner"
      className="rounded-xl border border-[#2DD4BF]/35 bg-[#101C1B] p-3 font-mono text-xs text-[#CCFBF1]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-semibold text-[#2DD4BF]">
          <Database className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>DB X-Ray</span>
          <span className="rounded bg-[#2DD4BF]/15 px-1.5 py-0.5 text-[11px] uppercase">
            {mode === 'hybrid_rrf' ? 'Hybrid RRF' : 'Browse'}
          </span>
        </div>

        <div className="inline-flex items-center gap-1 rounded-full border border-[#2DD4BF]/30 bg-[#0E0D0C]/70 px-2.5 py-0.5 text-[11px] text-[#2DD4BF]">
          <Activity className="h-3 w-3" aria-hidden="true" />
          <span>SQL: {sql_latency_ms.toFixed(2)} ms</span>
        </div>
      </div>

      {query.trim().length > 0 && (
        <div className="mt-2 truncate rounded bg-[#0E0D0C]/60 px-2 py-1 text-[11px] text-[#A8A095]">
          normalize_hinglish(<span className="text-[#F4EFE6]">'{query}'</span>) →{' '}
          <span className="text-[#2DD4BF]">'{normalized_query}'</span>
        </div>
      )}

      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[#A8A095]">
        <span>
          k={rrf_config.k} · w_sem={rrf_config.w_semantic} · w_fts={rrf_config.w_fts} · w_trgm=
          {rrf_config.w_trgm}
        </span>
        <span className="text-[#2DD4BF]">
          Signals: HNSW({semCount}) · FTS({ftsCount}) · Trgm({trgmCount})
        </span>
      </div>
    </section>
  );
}
