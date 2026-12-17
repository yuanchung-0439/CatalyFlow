import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { OllamaFoot } from "./Layout";

afterEach(() => vi.restoreAllMocks());

describe("OllamaFoot", () => {
  it("連線位址與版本分開顯示，不會黏在一起", async () => {
    vi.spyOn(api, "ollamaStatus").mockResolvedValue({
      reachable: true, version: "0.40.1", missing: [], url: "http://host.docker.internal:11434",
    });
    render(<OllamaFoot />);
    expect(await screen.findByText("host.docker.internal:11434")).toBeInTheDocument();
    expect(screen.getByText("版本 0.40.1")).toBeInTheDocument();
  });
});
