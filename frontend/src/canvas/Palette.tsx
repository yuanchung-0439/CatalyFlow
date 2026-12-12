import type { BlockType } from "../api/types";
import { BLOCKS, PALETTE_GROUPS } from "./blockTypes";
import { Glyph } from "./glyphs";

export const DRAG_TYPE = "application/x-catalyflow-block";

export function Palette({ onAdd }: { onAdd: (type: BlockType) => void }) {
  return (
    <aside className="palette" aria-label="積木">
      {PALETTE_GROUPS.map((group) => (
        <div key={group.title}>
          <h3>{group.title}</h3>
          {group.types.map((type) => {
            const def = BLOCKS[type];
            const locked = def.phase === 2;
            return (
              <button
                key={type}
                type="button"
                className={`tile${locked ? " locked" : ""}`}
                disabled={locked}
                title={locked ? "第二階段開放" : `${def.description}（拖到畫布，或點一下加入）`}
                draggable={!locked}
                onDragStart={(event) => {
                  event.dataTransfer.setData(DRAG_TYPE, type);
                  event.dataTransfer.effectAllowed = "move";
                }}
                onClick={() => onAdd(type)}
              >
                <span className="glyph"><Glyph type={type} size={14} /></span>
                {def.label}
              </button>
            );
          })}
        </div>
      ))}
    </aside>
  );
}
