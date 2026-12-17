import { type ChangeEvent, useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { Inbox, Run, Schedule } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { describeCron } from "../cron";
import { duration, runDuration } from "../format";

const TIME = new Intl.DateTimeFormat("zh-TW", {
  timeZone: "Asia/Taipei",
  month: "numeric",
  day: "numeric",
  weekday: "short",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

/** 排程以台北時間解讀，顯示也用台北時間。 */
function taipei(iso: string): string {
  return TIME.format(new Date(iso));
}

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

function RunStatus({ run }: { run: Run }) {
  const label = run.status === "done" ? `完成，${duration(runDuration(run.started_at, run.finished_at))}` : undefined;
  return <StatusBadge status={run.status} label={label} />;
}

function ScheduleRuns({ runs }: { runs: Run[] }) {
  if (!runs.length) return <p className="muted">還沒有排程執行。可以按「立即執行一次」試跑。</p>;
  return (
    <div className="table-scroll" tabIndex={0} role="region" aria-label="排程執行紀錄">
      <table className="table">
        <thead>
          <tr><th scope="col">觸發時間</th><th scope="col">執行</th><th scope="col">狀態與重試</th></tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <tr key={run.id}>
              <td><time dateTime={run.created_at}>{taipei(run.created_at)}</time></td>
              <td><Link to={`/runs/${run.id}`}>{run.input_name}</Link></td>
              <td>
                <RunStatus run={run} />
                <div className="attempt">
                  <span>{`第 ${run.attempt} 次`}</span>
                  {run.retry_of && (
                    <> · <Link to={`/runs/${run.retry_of}`}>第一次執行</Link></>
                  )}
                </div>
                {run.error && <div className="muted">{run.error}</div>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const REFRESH_MS = 10_000;

export function SchedulesPage() {
  const [schedules, setSchedules] = useState<Schedule[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<ReadonlySet<string>>(() => new Set());
  const [inbox, setInbox] = useState<Inbox | null>(null);
  const [params, setParams] = useSearchParams();
  const upload = useRef<HTMLInputElement>(null);
  const uploadTarget = useRef<Schedule | null>(null);

  const load = useCallback(
    () =>
      api
        .listSchedules()
        .then((rows) => (setSchedules(rows), setError(null)))
        .catch((e) => setError(message(e, "排程沒有載入，請確認後端正在執行後重新整理。"))),
    [],
  );
  useEffect(() => {
    load();
    // 停留在頁面時定期更新，才看得到排程觸發、失敗後重試與恢復
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") load();
    }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  const lock = (id: string) => setBusy((ids) => new Set(ids).add(id));
  const unlock = (id: string) =>
    setBusy((ids) => {
      const next = new Set(ids);
      next.delete(id);
      return next;
    });

  const selected = schedules?.find((s) => s.flow_id === params.get("flow")) ?? schedules?.[0] ?? null;
  const selectedId = selected?.flow_id;
  const selectedKind = selected?.kind;

  useEffect(() => {
    setInbox(null);
    if (!selectedId || selectedKind !== "file") return;
    let active = true;
    api.getInbox(selectedId).then((box) => active && setInbox(box), () => undefined);
    return () => {
      active = false;
    };
  }, [selectedId, selectedKind, schedules]);

  async function toggle(schedule: Schedule) {
    lock(schedule.flow_id);
    try {
      const { paused } = schedule.paused
        ? await api.resumeSchedule(schedule.flow_id)
        : await api.pauseSchedule(schedule.flow_id);
      setSchedules((rows) => rows?.map((row) => (row.flow_id === schedule.flow_id ? { ...row, paused } : row)) ?? rows);
      setNotice(`${schedule.flow_name}${paused ? "已暫停排程" : "已恢復排程"}。`);
    } catch (e) {
      setNotice(message(e, "無法變更排程，請再試一次。"));
    } finally {
      unlock(schedule.flow_id);
    }
  }

  async function runNow(schedule: Schedule) {
    lock(schedule.flow_id);
    try {
      const { run_ids } = await api.runScheduleNow(schedule.flow_id);
      setNotice(
        run_ids.length
          ? `${schedule.flow_name}已用上線版 v${schedule.live_version} 建立 ${run_ids.length} 筆執行。`
          : `${schedule.flow_name}的收件匣沒有檔案。請先上傳到收件匣，再立即執行。`,
      );
      setParams({ flow: schedule.flow_id });
      await load();
    } catch (e) {
      setNotice(message(e, "無法立即執行，請再試一次。"));
    } finally {
      unlock(schedule.flow_id);
    }
  }

  function chooseFiles(schedule: Schedule) {
    uploadTarget.current = schedule;
    if (upload.current) {
      upload.current.value = "";
      upload.current.click();
    }
  }

  async function uploadFiles(event: ChangeEvent<HTMLInputElement>) {
    const schedule = uploadTarget.current;
    const files = Array.from(event.target.files ?? []);
    if (!schedule || !files.length) return;
    lock(schedule.flow_id);
    try {
      await api.uploadInbox(schedule.flow_id, files);
      setNotice(`${schedule.flow_name}的收件匣已加入 ${files.length} 份檔案，下次觸發時處理。`);
      setParams({ flow: schedule.flow_id });
      await load();
    } catch (e) {
      setNotice(message(e, "檔案沒有上傳，請再試一次。"));
    } finally {
      unlock(schedule.flow_id);
    }
  }

  return (
    <section className="page" aria-labelledby="schedules-title">
      <div className="head-row">
        <div>
          <h1 id="schedules-title">排程</h1>
          <p className="lede">排程會執行流程的上線版。觸發時間請在編輯器的「排程觸發」積木設定，存檔後設為上線版才會生效。</p>
        </div>
      </div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {schedules === null && !error && <p className="loading">載入排程…</p>}
      {schedules?.length === 0 && (
        <div className="panel empty">
          <h2>還沒有排程</h2>
          <p>還沒有上線版含「排程觸發」積木的流程。在流程中加入「排程觸發」積木，存檔並設為上線版後會出現在這裡。</p>
          <Link className="btn" to="/flows">前往流程</Link>
        </div>
      )}
      {schedules && schedules.length > 0 && selected && (
        <div className="stack">
          <div className="panel table-scroll schedule-table" tabIndex={0} role="region" aria-label="排程列表">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">流程／上線版</th><th scope="col">排程時間</th><th scope="col">下次觸發（三次）</th>
                  <th scope="col">狀態</th><th scope="col">操作</th><th scope="col">收件匣</th>
                </tr>
              </thead>
              <tbody>
                {schedules.map((s) => (
                  <tr key={s.flow_id}>
                    <td className="flow-name"><b>{s.flow_name}</b><span>上線版 v{s.live_version}</span></td>
                    <td>{describeCron(s.cron)}</td>
                    <td>
                      {s.paused && <span className="muted">恢復後預計</span>}
                      {s.next_fires.map((t) => <time key={t} dateTime={t}>{taipei(t)}</time>)}
                    </td>
                    <td>
                      <span className={`status ${s.paused ? "s-wait" : "s-run"}`}>
                        <span className="dot" />{s.paused ? "已暫停" : "啟用中"}
                      </span>
                    </td>
                    <td>
                      <div className="actions">
                        <button className="btn" type="button" disabled={busy.has(s.flow_id)} onClick={() => toggle(s)}>
                          {s.paused ? "恢復" : "暫停"}
                        </button>
                        <button className="btn" type="button" disabled={busy.has(s.flow_id)} onClick={() => runNow(s)}>
                          立即執行一次
                        </button>
                        <Link to={`/schedules?flow=${s.flow_id}`} aria-current={s.flow_id === selected.flow_id ? "true" : undefined}>
                          查看執行
                        </Link>
                      </div>
                    </td>
                    <td>
                      {s.kind === "file" ? (
                        <>
                          <span className="muted">待處理 {s.inbox_pending} 份</span>
                          <button className="btn" type="button" disabled={busy.has(s.flow_id)} onClick={() => chooseFiles(s)}>
                            上傳到收件匣
                          </button>
                        </>
                      ) : (
                        <span className="muted">固定文字，不用收件匣</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <input ref={upload} type="file" multiple hidden onChange={uploadFiles} />
          {notice && <div className="notice" role="status">{notice}</div>}
          <section className="panel panel-pad schedule-detail" aria-labelledby="schedule-detail-title">
            <div className="panel-heading">
              <h2 id="schedule-detail-title">{selected.flow_name}</h2>
              <Link to={`/flows/${selected.flow_id}`}>到編輯器修改</Link>
            </div>
            {selected.kind === "file" && inbox && (
              <div className="muted">
                收件匣資料夾 <code>{inbox.folder}</code>，待處理 {inbox.pending.length} 份，已處理 {inbox.processed_count} 份
              </div>
            )}
            <h3>最近 5 次執行</h3>
            <ScheduleRuns runs={selected.recent_runs} />
          </section>
        </div>
      )}
    </section>
  );
}
