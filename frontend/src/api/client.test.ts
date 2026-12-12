import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "./client";
import type { FlowSpec } from "./types";

const spec: FlowSpec = { format_version: 1, blocks: [], links: [] };

function mockFetch(status: number, body: unknown) {
  const fn = vi.fn().mockResolvedValue(
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
  vi.stubGlobal("fetch", fn);
  return fn;
}

afterEach(() => vi.unstubAllGlobals());

describe("api client", () => {
  it("createFlow 收到 422 時丟出帶 issues 的 ApiError", async () => {
    const issues = [{ block_id: null, code: "missing_output", message: "流程至少需要一個「輸出」積木。" }];
    mockFetch(422, { issues });
    const error = await api.createFlow("f", spec).catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(422);
    expect(error.issues).toEqual(issues);
    expect(error.message).toContain("輸出");
  });

  it("一般錯誤使用後端的 detail 當訊息", async () => {
    mockFetch(404, { detail: "找不到這個流程。" });
    const error = await api.getFlow("x").catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.message).toBe("找不到這個流程。");
  });

  it("startRun 傳檔案時使用 FormData", async () => {
    const fetch = mockFetch(201, { batch_id: "b", run_ids: ["r1", "r2"] });
    const files = [new File(["a"], "a.pdf"), new File(["b"], "b.pdf")];
    const result = await api.startRun("flow-1", { files });
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe("/api/flows/flow-1/runs");
    expect(init.body).toBeInstanceOf(FormData);
    expect((init.body as FormData).getAll("files")).toHaveLength(2);
    expect(init.headers).toBeUndefined();
    expect(result.run_ids).toEqual(["r1", "r2"]);
  });

  it("startRun 傳文字時送 JSON", async () => {
    const fetch = mockFetch(201, { batch_id: null, run_ids: ["r1"] });
    await api.startRun("flow-1", { text: "你好" });
    const [, init] = fetch.mock.calls[0];
    expect(JSON.parse(init.body)).toEqual({ text: "你好" });
  });

  it("renameFlow 只送名稱（PATCH），不重送畫布內容", async () => {
    const fetch = mockFetch(200, { id: "f", name: "新名", version: 3 });
    await api.renameFlow("f", "新名");
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe("/api/flows/f");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(init.body)).toEqual({ name: "新名" });
  });

  it("saveFlow 帶上基準版號，讓後端偵測版本衝突", async () => {
    const fetch = mockFetch(200, { version: 4 });
    await api.saveFlow("f", spec, "名", 3);
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ name: "名", spec, base_version: 3 });
  });

  it("startRun 帶上畫面上的版本", async () => {
    const fetch = mockFetch(201, { batch_id: null, run_ids: ["r1"] });
    await api.startRun("f", { text: "hi" }, 3);
    expect(fetch.mock.calls[0][0]).toBe("/api/flows/f/runs?version=3");
  });
});
