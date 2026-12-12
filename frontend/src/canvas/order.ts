import type { FlowSpec } from "../api/types";

/** 積木的執行順序：依連線拓撲排序，同時可執行的積木依畫布 x 座標由左到右，完全沒接線的積木排最後。 */
export function executionOrder(spec: FlowSpec): string[] {
  const x = new Map(spec.blocks.map((b) => [b.id, b.position.x]));
  const indegree = new Map(spec.blocks.map((b) => [b.id, 0]));
  const children = new Map<string, string[]>(spec.blocks.map((b) => [b.id, []]));
  const linked = new Set<string>();
  for (const l of spec.links) {
    if (!indegree.has(l.source) || !indegree.has(l.target)) continue;
    indegree.set(l.target, indegree.get(l.target)! + 1);
    children.get(l.source)!.push(l.target);
    linked.add(l.source).add(l.target);
  }
  const byX = (a: string, b: string) => x.get(a)! - x.get(b)!;
  const ready = [...indegree].filter(([id, n]) => n === 0 && linked.has(id)).map(([id]) => id);
  const order: string[] = [];
  while (ready.length) {
    ready.sort(byX);
    const id = ready.shift()!;
    order.push(id);
    for (const child of children.get(id)!) {
      indegree.set(child, indegree.get(child)! - 1);
      if (indegree.get(child) === 0) ready.push(child);
    }
  }
  const rest = spec.blocks.map((b) => b.id).filter((id) => !order.includes(id)).sort(byX);
  return [...order, ...rest];
}
