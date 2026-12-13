import { useState } from "react";
import { Link } from "react-router-dom";
import type { BlockType, KnowledgeBase } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { duration } from "../format";
import { ScheduleField } from "./ScheduleField";
import { BLOCKS, type SettingField, blockLabel } from "./blockTypes";
import type { BlockNode } from "./convert";

const EXPANDS_TO: Record<BlockType, (s: Record<string, unknown>) => string[]> = {
  input: () => ["Chat Input"],
  output: () => ["Chat Output"],
  doc_parse: () => ["Docling 解析", "匯出為 Markdown", "取出純文字"],
  agent: (s) => [`Ollama 模型（${s.model || "未選"}）`, "Agent（指示與工具）"],
  tool: (s) => [s.tool_kind === "url_reader" ? "URL 讀取（工具模式）" : "計算機（工具模式）"],
  knowledge: () => ["Ollama 向量（bge-m3）", "PGVector 檢索", "整理段落", "提示詞範本"],
  condition: (s) =>
    s.mode === "llm_judge" ? ["判斷提示詞", "Ollama 模型（qwen3:4b-instruct）", "條件路由"] : ["條件路由"],
  approval: () => [],
  safety: () => [],
  schedule: () => ["Chat Input（排程時由 CatalyFlow 送入輸入）"],
};

/** 不會編譯成 Langflow 元件的積木：由 CatalyFlow 在段落之間處理。 */
const BETWEEN_SEGMENTS: Partial<Record<BlockType, string>> = {
  approval: "人工審核不會編譯成 Langflow 元件：流程在這裡切段，核准後才執行下一段。",
  safety: "安全檢查不會編譯成 Langflow 元件：流程在這裡切段，通過檢查後才執行下一段。",
};


interface Props {
  node: BlockNode;
  models: string[];
  knowledgeBases: KnowledgeBase[];
  readOnly?: boolean;
  onChange: (settings: Record<string, unknown>) => void;
  onDelete: () => void;
}

function Field({ field, value, models, knowledgeBases, disabled, onChange }: {
  field: SettingField;
  value: unknown;
  models: string[];
  knowledgeBases: KnowledgeBase[];
  disabled: boolean;
  onChange: (value: unknown) => void;
}) {
  const id = `field-${field.key}`;
  const label = (
    <label htmlFor={id}>
      {field.label}
      {field.required ? "" : "（選填）"}
    </label>
  );
  let control;
  switch (field.kind) {
    case "textarea":
      control = <textarea id={id} className="textarea" value={String(value ?? "")} disabled={disabled} onChange={(e) => onChange(e.target.value)} />;
      break;
    case "select":
      control = (
        <select id={id} className="select" value={String(value ?? "")} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
          {field.options!.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
      );
      break;
    case "model": {
      const options = models.includes(String(value)) || !value ? models : [String(value), ...models];
      control = (
        <select id={id} className="select" value={String(value ?? "")} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
          {!value && <option value="">選擇模型</option>}
          {options.map((m) => (
            <option key={m} value={m}>{models.includes(m) ? m : `${m}（尚未下載）`}</option>
          ))}
        </select>
      );
      break;
    }
    case "knowledge":
      control = knowledgeBases.length ? (
        <select id={id} className="select" value={String(value ?? "")} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
          <option value="">選擇知識庫</option>
          {knowledgeBases.map((kb) => <option key={kb.id} value={kb.id}>{kb.name}</option>)}
        </select>
      ) : (
        <p className="muted" id={id} style={{ margin: 0, fontSize: 13 }}>還沒有知識庫。請先到「知識庫」頁建立並上傳文件。</p>
      );
      break;
    case "number":
      control = (
        <input id={id} className="input" type="number" min={field.min} max={field.max} step={field.step}
          value={Number(value ?? field.min ?? 0)} disabled={disabled}
          onChange={(e) => onChange(Number(e.target.value))} />
      );
      break;
    case "range":
      control = (
        <div className="range-row">
          <input id={id} className="range" type="range" min={field.min} max={field.max} step={field.step}
            value={Number(value ?? 0)} disabled={disabled} onChange={(e) => onChange(Number(e.target.value))} />
          <output htmlFor={id}>{Number(value ?? 0).toFixed(field.decimals ?? 1)}</output>
        </div>
      );
      break;
    case "switch":
      return (
        <div className="field">
          <div className="switch-field">
            <label htmlFor={id}>{field.label}</label>
            <input id={id} type="checkbox" role="switch" checked={Boolean(value)} disabled={disabled}
              onChange={(e) => onChange(e.target.checked)} />
          </div>
          {field.hint && <div className="hint">{field.hint}</div>}
        </div>
      );
    case "schedule":
      return <ScheduleField value={value} disabled={disabled} onChange={onChange} />;
    case "checkbox":
      return (
        <div className="field">
          <label className="check-row">
            <input id={id} type="checkbox" checked={Boolean(value)} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
            {field.label}
          </label>
          {field.hint && <div className="hint">{field.hint}</div>}
        </div>
      );
    default:
      control = <input id={id} className="input" value={String(value ?? "")} disabled={disabled} onChange={(e) => onChange(e.target.value)} />;
  }
  return (
    <div className="field">
      {label}
      {control}
      {field.hint && <div className="hint">{field.hint}</div>}
    </div>
  );
}

export function SettingsPanel({ node, models, knowledgeBases, readOnly = false, onChange, onDelete }: Props) {
  const def = BLOCKS[node.data.blockType];
  const step = node.data.step;
  const [tab, setTab] = useState<"settings" | "step">(step ? "step" : "settings");
  const activeTab = step ? tab : "settings";
  const settings = node.data.settings;

  return (
    <aside className="inspector" aria-label="積木設定">
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={activeTab === "settings"} onClick={() => setTab("settings")}>設定</button>
        {step && (
          <button role="tab" aria-selected={activeTab === "step"} onClick={() => setTab("step")}>這一步的結果</button>
        )}
      </div>
      {activeTab === "settings" ? (
        <div className="body">
          <div>
            <h2 style={{ margin: 0 }}>{blockLabel(node.data.blockType, settings)}</h2>
            <p className="muted" style={{ margin: "2px 0 0", fontSize: 13 }}>{def.description}</p>
          </div>
          {node.data.issues?.length ? (
            <div className="error-banner" role="alert" style={{ margin: 0 }}>
              {node.data.issues.map((i) => <div key={i.code + i.message}>{i.message}</div>)}
            </div>
          ) : null}
          {def.fields.filter((field) => !field.showIf || field.showIf(settings)).map((field) => (
            <Field
              key={`${node.id}:${field.key}`}
              field={field}
              value={settings[field.key] ?? def.defaults[field.key]}
              models={models}
              knowledgeBases={knowledgeBases}
              disabled={readOnly}
              onChange={(value) => onChange({ ...settings, [field.key]: value })}
            />
          ))}
          {BETWEEN_SEGMENTS[node.data.blockType] ? (
            <div className="expansion"><b>編譯方式</b><p style={{ margin: "4px 0 0" }}>{BETWEEN_SEGMENTS[node.data.blockType]}</p></div>
          ) : (
            <div className="expansion">
              <b>編譯後會展開成</b>
              <ol>{EXPANDS_TO[node.data.blockType](settings).map((name) => <li key={name}>{name}</li>)}</ol>
            </div>
          )}
          {node.data.blockType === "approval" && <Link to="/approvals">查看待審核</Link>}
          {node.data.blockType === "safety" && <Link to="/audit?kind=security_block">查看安全攔截紀錄</Link>}
          {!readOnly && (
            <button className="btn danger" type="button" onClick={onDelete}>刪除這塊積木</button>
          )}
        </div>
      ) : (
        <div className="body">
          <div className="step-io">
            <div className="io">
              <header>
                <span>輸出</span>
                <StatusBadge status={step!.status} />
              </header>
              {step!.error ? (
                <p style={{ color: "var(--st-fail)" }}>{step!.error}</p>
              ) : step!.output_preview ? (
                <p style={{ whiteSpace: "pre-wrap" }}>{step!.output_preview}</p>
              ) : (
                <p className="muted">{step!.status === "running" ? "模型回覆後會顯示在這裡。" : "這一步沒有文字輸出。"}</p>
              )}
            </div>
            <p className="muted" style={{ margin: 0, fontSize: 13 }}>耗時：{duration(step!.elapsed_ms)}</p>
          </div>
        </div>
      )}
    </aside>
  );
}
