import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { Comparison, FlowDetail, FlowSummary, FlowVersion, ScoreMode, TestSet } from "../api/types";
import { blockLabel } from "../canvas/blockTypes";
import { StatusBadge } from "../components/StatusBadge";
import { relativeTime } from "../format";

function inputKind(flow: FlowDetail) {
  const start = flow.spec.blocks.find((block) => block.type === "input" || block.type === "schedule");
  return start?.settings.kind === "file" ? "file" : "text";
}

function UploadTestSet({ flow, onClose, onUploaded }: { flow: FlowDetail; onClose: () => void; onUploaded: (testSet: TestSet) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState("");
  const [cases, setCases] = useState<File>();
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const needsFiles = inputKind(flow) === "file";

  useEffect(() => {
    const element = dialog.current;
    if (!element || element.open) return;
    if (typeof element.showModal === "function") element.showModal();
    else element.setAttribute("open", "");
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !name.trim() || !cases || (needsFiles && !files.length)) return;
    setError("");
    setBusy(true);
    try {
      onUploaded(await api.uploadTestSet(flow.id, name.trim(), cases, files));
    } catch (error) {
      setError(error instanceof ApiError ? error.message : "無法上傳測試集，請確認表單與檔案後重新上傳。");
      setBusy(false);
    }
  }

  return (
    <dialog ref={dialog} className="run-dialog" aria-labelledby="upload-title" onClose={onClose} onCancel={(e) => { if (busy) e.preventDefault(); }}>
      <form className="form-stack" onSubmit={submit}>
        <h2 id="upload-title">上傳測試集</h2>
        <div className="field">
          <label htmlFor="test-set-name">測試集名稱</label>
          <input className="input" id="test-set-name" required disabled={busy} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="test-file">CSV 或 JSON 檔案</label>
          <input className="input" id="test-file" type="file" accept=".csv,.json" required disabled={busy} aria-describedby="test-file-hint"
            onChange={(e) => setCases(e.target.files?.[0])} />
          <div className="hint" id="test-file-hint">CSV 首列填寫 <code>input,expected</code>。JSON 使用案例物件陣列，每筆填寫 <code>input</code>，可填 <code>expected</code>。</div>
        </div>
        {needsFiles && (
          <div className="field">
            <label htmlFor="test-documents">測試文件</label>
            <input className="input" id="test-documents" type="file" multiple required disabled={busy} aria-describedby="test-documents-hint"
              accept=".pdf,.docx,.pptx,.xlsx,.md,.txt,.png,.jpg,.jpeg" onChange={(e) => setFiles(Array.from(e.target.files ?? []))} />
            <div className="hint" id="test-documents-hint">上傳測試集所引用的文件，檔名要和 <code>input</code> 欄相符。</div>
          </div>
        )}
        {error && <p className="upload-error" role="alert">{error}</p>}
        <div className="dialog-actions">
          <button className="btn" type="button" disabled={busy} onClick={onClose}>取消</button>
          <button className="btn primary" type="submit" disabled={busy || !name.trim() || !cases || (needsFiles && !files.length)}>
            {busy ? "上傳中…" : "加入測試集"}
          </button>
        </div>
      </form>
    </dialog>
  );
}

function TestSetRow({ testSet }: { testSet: TestSet }) {
  const [count, setCount] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    api.getTestSet(testSet.id).then((detail) => {
      if (active) setCount(detail.cases.length);
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [testSet.id]);

  return <tr><td>{testSet.name}</td><td>{count ?? (failed ? "無法取得" : "載入中…")}</td><td>{relativeTime(testSet.created_at)}</td></tr>;
}

function ComparisonForm({ flow, versions, testSets, suiteId, setSuiteId }: {
  flow: FlowDetail;
  versions: FlowVersion[];
  testSets: TestSet[];
  suiteId: string;
  setSuiteId: (id: string) => void;
}) {
  const navigate = useNavigate();
  const active = useRef(false);
  const [a, setA] = useState(flow.live_version ?? versions.find((version) => version.number !== flow.version)?.number ?? flow.version);
  const [b, setB] = useState(flow.version);
  const [mode, setMode] = useState<ScoreMode>("exact");
  const [judgeModel, setJudgeModel] = useState("");
  const [outputId, setOutputId] = useState("");
  const [pair, setPair] = useState<{ a: number; b: number; flows: [FlowDetail, FlowDetail] }>();
  const [pairError, setPairError] = useState("");
  const [retry, setRetry] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  useEffect(() => {
    setPairError("");
    if (a === b) return;
    let current = true;
    const detail = (version: number) => version === flow.version ? Promise.resolve(flow) : api.getFlow(flow.id, version);
    void Promise.all([detail(a), detail(b)]).then((flows) => {
      if (current) setPair({ a, b, flows });
    }).catch((error) => {
      if (current) setPairError(error instanceof ApiError ? error.message : "無法讀取所選版本，請重新載入版本資料。");
    });
    return () => { current = false; };
  }, [flow, a, b, retry]);

  const selectedPair = pair?.a === a && pair.b === b ? pair.flows : null;
  const testSet = testSets.find((suite) => suite.id === suiteId);
  const outputsB = new Set(selectedPair?.[1].spec.blocks.filter((block) => block.type === "output").map((block) => block.id));
  const outputs = selectedPair?.[0].spec.blocks.filter((block) => block.type === "output" && outputsB.has(block.id)) ?? [];
  const output = outputs.find((block) => block.id === outputId) ?? outputs[0];
  const incompatible = testSet && selectedPair?.some((version) => inputKind(version) !== testSet.input_kind);
  const ready = testSet && output && !incompatible && !pairError;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!ready || busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await api.createComparison(flow.id, {
        test_set_id: suiteId,
        version_a: a,
        version_b: b,
        output_block_id: output.id,
        scoring: { mode, judge_model: mode === "judge" ? judgeModel.trim() || undefined : undefined },
      });
      if (active.current) navigate(`/comparisons/${result.id}`);
    } catch (error) {
      if (!active.current) return;
      setError(error instanceof ApiError ? error.message : "無法開始比較，請確認測試集與版本後再試一次。");
      setBusy(false);
    }
  }

  const versionOptions = versions.map(({ number }) => (
    <option key={number} value={number}>v{number}{number === flow.live_version && "（上線版）"}</option>
  ));

  return (
    <form className="form-stack" onSubmit={submit}>
      <div className="field">
        <label htmlFor="comparison-suite">測試集</label>
        <select className="select" id="comparison-suite" required disabled={busy || !testSets.length} value={suiteId} onChange={(e) => setSuiteId(e.target.value)}>
          {!testSets.length && <option value="">請先上傳測試集</option>}
          {testSets.map((suite) => <option key={suite.id} value={suite.id}>{suite.name}</option>)}
        </select>
      </div>
      <div className="form-grid">
        <div className="field">
          <label htmlFor="version-a">版本 A</label>
          <select className="select" id="version-a" required disabled={busy} value={a} aria-describedby="version-a-hint"
            onChange={(e) => setA(Number(e.target.value))}>{versionOptions}</select>
          <div className="hint" id="version-a-hint">{flow.live_version === null ? "此流程尚未設定上線版。" : "預設選取上線版。"}</div>
        </div>
        <div className="field">
          <label htmlFor="version-b">版本 B</label>
          <select className="select" id="version-b" required disabled={busy} value={b} onChange={(e) => setB(Number(e.target.value))}>{versionOptions}</select>
        </div>
        <div className="field">
          <label htmlFor="scoring-method">評分方式</label>
          <select className="select" id="scoring-method" disabled={busy} value={mode} onChange={(e) => setMode(e.target.value as ScoreMode)}>
            <option value="exact">完全相符</option><option value="contains">包含關鍵字</option><option value="judge">由模型判斷</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor="output-block">要評分的輸出積木</label>
          <select className="select" id="output-block" disabled={busy || !output} value={output?.id ?? ""} onChange={(e) => setOutputId(e.target.value)}>
            {!output && <option value="">{!selectedPair && !pairError && a !== b ? "載入積木…" : "沒有可選的輸出積木"}</option>}
            {outputs.map((block) => <option key={block.id} value={block.id}>{blockLabel(block.type, block.settings)}</option>)}
          </select>
        </div>
        {mode === "judge" && (
          <div className="field">
            <label htmlFor="judge-model">評審模型（選填）</label>
            <input className="input" id="judge-model" disabled={busy} value={judgeModel} onChange={(e) => setJudgeModel(e.target.value)}
              aria-describedby="judge-model-hint" />
            <div className="hint" id="judge-model-hint">填寫本機 Ollama 的模型名稱，留空會使用預設評審模型。</div>
          </div>
        )}
      </div>
      {a === b && <div className="notice warn">{versions.length < 2 ? "請先到編輯器儲存另一個版本。" : "請選擇不同的版本 A 與版本 B。"}</div>}
      {selectedPair && !output && <div className="notice warn">這兩版沒有共同的輸出積木，請選擇其他版本。</div>}
      {incompatible && <div className="notice warn">所選版本與測試集的輸入類型不同，請選擇同樣使用文字或檔案的版本與測試集。</div>}
      {pairError && (
        <div className="notice warn" role="alert">{pairError} <button className="btn" type="button" onClick={() => setRetry((count) => count + 1)}>重新載入版本</button></div>
      )}
      {error && <div className="notice warn" role="alert">{error}</div>}
      <div className="actions">
        <button className="btn primary" type="submit" disabled={busy || !ready}>{busy ? "開始比較中…" : "開始比較"}</button>
        <Link to={`/flows/${flow.id}`}>到編輯器查看版本</Link>
      </div>
    </form>
  );
}

interface FlowTestData {
  flow: FlowDetail;
  versions: FlowVersion[];
  testSets: TestSet[];
  comparisons: Comparison[];
}

function FlowTests({ flowId }: { flowId: string }) {
  const [data, setData] = useState<FlowTestData | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [suiteId, setSuiteId] = useState("");

  useEffect(() => {
    let active = true;
    void Promise.all([api.getFlow(flowId), api.listVersions(flowId), api.listTestSets(flowId), api.listComparisons(flowId)])
      .then(([flow, versions, testSets, comparisons]) => {
        if (!active) return;
        setData({ flow, versions, testSets, comparisons });
        setSuiteId(testSets[0]?.id ?? "");
        setError("");
      }).catch((error) => {
        if (active) setError(error instanceof ApiError ? error.message : "無法載入此流程的測試比較資料，請重新載入。");
      });
    return () => { active = false; };
  }, [flowId, retry]);

  if (error) return <div className="notice warn" role="alert">{error} <button className="btn" type="button" onClick={() => setRetry((count) => count + 1)}>重新載入</button></div>;
  if (!data) return <p className="empty">載入測試集、版本與比較紀錄…</p>;

  const { flow, testSets, versions, comparisons } = data;
  const latest = comparisons[0];

  function handleUpload(testSet: TestSet) {
    setData((current) => current && ({ ...current, testSets: [testSet, ...current.testSets] }));
    setSuiteId(testSet.id);
    setUploading(false);
  }

  return (
    <>
      <div className="compare-panels">
        <section className="panel panel-pad" aria-labelledby="test-set-title">
          <div className="panel-heading"><h2 id="test-set-title">測試集</h2><button className="btn" type="button" onClick={() => setUploading(true)}>上傳測試集</button></div>
          <p className="muted">CSV 標題列為 <code>input,expected</code>，也可使用 JSON。{inputKind(flow) === "file" && <>請一併上傳文件，<code>input</code> 欄填寫檔名。</>}</p>
          {testSets.length ? (
            <div className="table-scroll" role="region" aria-label="測試集列表" tabIndex={0}>
              <table className="table">
                <thead><tr><th scope="col">名稱</th><th scope="col">案例數</th><th scope="col">建立時間</th></tr></thead>
                <tbody>{testSets.map((testSet) => <TestSetRow key={testSet.id} testSet={testSet} />)}</tbody>
              </table>
            </div>
          ) : <p>這個流程還沒有測試集。上傳測試集後即可選擇版本比較。</p>}
        </section>
        <section className="panel panel-pad" aria-labelledby="start-comparison-title">
          <div className="panel-heading">
            <h2 id="start-comparison-title">發起比較</h2>
            {latest && <Link to={`/comparisons/${latest.id}`}>{latest.status === "running" ? "查看比較進度" : "查看上次比較"}</Link>}
          </div>
          <ComparisonForm flow={flow} versions={versions} testSets={testSets} suiteId={suiteId} setSuiteId={setSuiteId} />
        </section>
      </div>
      <section className="panel panel-pad" aria-labelledby="comparison-history-title">
        <h2 id="comparison-history-title">歷次比較</h2>
        {comparisons.length ? (
          <div className="table-scroll" role="region" aria-label="歷次比較列表" tabIndex={0}>
            <table className="table">
              <thead><tr><th scope="col">測試集</th><th scope="col">版本</th><th scope="col">狀態</th><th scope="col">建立時間</th><th scope="col">比較連結</th></tr></thead>
              <tbody>{comparisons.map((comparison) => (
                <tr key={comparison.id}>
                  <td>{testSets.find((testSet) => testSet.id === comparison.test_set_id)?.name ?? "測試集資料無法取得"}</td>
                  <td>v{comparison.version_a} → v{comparison.version_b}</td>
                  <td><StatusBadge status={comparison.status} label={comparison.status === "running" ? "比較進行中" : "已完成"} /></td>
                  <td>{relativeTime(comparison.created_at)}</td>
                  <td><Link to={`/comparisons/${comparison.id}`}>{comparison.status === "running" ? "查看進度" : "查看結果"}</Link></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        ) : <p>這個流程還沒有比較紀錄。</p>}
      </section>
      {uploading && <UploadTestSet flow={flow} onClose={() => setUploading(false)} onUploaded={handleUpload} />}
    </>
  );
}

export function TestsPage() {
  const [params, setParams] = useSearchParams();
  const [flows, setFlows] = useState<FlowSummary[] | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    api.listFlows().then((result) => {
      if (!active) return;
      setFlows(result);
      setError("");
    }).catch((error) => {
      if (active) setError(error instanceof ApiError ? error.message : "無法載入流程清單，請重新載入。");
    });
    return () => { active = false; };
  }, [retry]);

  const requested = params.get("flow");
  const flowId = (flows?.find((flow) => flow.id === requested) ?? flows?.[0])?.id;
  useEffect(() => {
    if (flowId && flowId !== requested) setParams({ flow: flowId }, { replace: true });
  }, [flowId, requested, setParams]);

  return (
    <section className="page" aria-labelledby="comparison-title">
      <div className="head-row"><div><h1 id="comparison-title">測試比較</h1><p className="lede">用同一份測試集檢查兩個版本的輸出。</p></div></div>
      <div className="stack">
        {error && <div className="notice warn" role="alert">{error} <button className="btn" type="button" onClick={() => setRetry((count) => count + 1)}>重新載入</button></div>}
        {!error && flows === null && <p className="empty">載入流程…</p>}
        {flows?.length === 0 && <div className="panel panel-pad"><h2>目前沒有可比較的流程</h2><Link to="/flows">到流程列表建立流程</Link></div>}
        {flowId && (
          <>
            <div className="field comparison-flow">
              <label htmlFor="comparison-flow">流程</label>
              <select className="select" id="comparison-flow" value={flowId} onChange={(e) => setParams({ flow: e.target.value })}>
                {flows?.map((flow) => <option key={flow.id} value={flow.id}>{flow.name}</option>)}
              </select>
            </div>
            <FlowTests key={flowId} flowId={flowId} />
          </>
        )}
      </div>
    </section>
  );
}
