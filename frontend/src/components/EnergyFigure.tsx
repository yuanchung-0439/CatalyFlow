import type { FlowStats } from "../api/types";

/** 反應能量圖：同一個流程在 Langflow 要接的元件數（高能障）與 CatalyFlow 的積木數（低能障）。 */
export function EnergyFigure({ stats }: { stats: FlowStats }) {
  const description =
    `同一個流程，在 Langflow 需要接 ${stats.components} 個元件與 ${stats.links} 條連線，` +
    `在 CatalyFlow 只需要 ${stats.blocks} 塊積木。`;
  return (
    <svg viewBox="0 0 640 300" role="img" aria-label={description}>
      <defs>
        <marker id="energy-arrow" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M0 0 10 5 0 10z" fill="#9AA3B2" />
        </marker>
      </defs>
      <line x1="40" y1="262" x2="620" y2="262" stroke="#9AA3B2" strokeWidth="1.2" markerEnd="url(#energy-arrow)" />
      <line x1="40" y1="262" x2="40" y2="14" stroke="#9AA3B2" strokeWidth="1.2" markerEnd="url(#energy-arrow)" />
      <text className="axis-label" x="620" y="282" textAnchor="end">從想法到可執行的流程</text>
      <text className="axis-label" x="30" y="140" textAnchor="middle" transform="rotate(-90 30 140)">要手動接的東西</text>
      <line x1="40" y1="222" x2="610" y2="222" stroke="#D5DAE2" strokeDasharray="3 5" />
      <path d="M48 222 C 150 222, 220 46, 320 46 S 470 222, 610 222" fill="none" stroke="#9AA3B2" strokeWidth="2.5" />
      <path d="M48 222 C 160 222, 230 160, 320 160 S 470 222, 610 222" fill="none" stroke="#4C3BCF" strokeWidth="3.5" />
      <circle cx="320" cy="46" r="4" fill="#9AA3B2" />
      <circle cx="320" cy="160" r="5" fill="#4C3BCF" />
      <text className="curve-label" x="320" y="32" textAnchor="middle" fill="#5A6478">
        直接在 Langflow 接：{stats.components} 個元件、{stats.links} 條連線
      </text>
      <text className="curve-label" x="334" y="152" fill="#4C3BCF">在 CatalyFlow 畫：{stats.blocks} 塊積木</text>
      <line x1="320" y1="52" x2="320" y2="152" stroke="#4C3BCF" strokeWidth="1" strokeDasharray="2 3" />
      <text x="312" y="108" textAnchor="end" fontSize="12" fill="#4C3BCF">觸媒省下的部分</text>
    </svg>
  );
}
