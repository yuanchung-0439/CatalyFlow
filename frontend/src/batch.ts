import type { Batch, RunStatus } from "./api/types";
import { statusLabel } from "./components/StatusBadge";

type Stats = Batch["stats"];

const SETTLED: RunStatus[] = ["done", "failed", "awaiting_approval", "rejected", "blocked"];

/** 還有文件在排隊或執行中；等待審核的文件要有人決定才會繼續，不必一直輪詢。 */
export function batchActive(stats: Stats): boolean {
  return stats.queued + stats.running > 0;
}

/** 已不在排隊或執行中的份數。 */
export function batchSettled(stats: Stats): number {
  return stats.total - stats.queued - stats.running;
}

/** 例如「完成 2、等待審核 1」，只列出有份數的狀態。 */
export function batchBreakdown(stats: Stats): string {
  return SETTLED.filter((s) => (stats[s] ?? 0) > 0)
    .map((s) => `${statusLabel(s)} ${stats[s]}`)
    .join("、");
}
