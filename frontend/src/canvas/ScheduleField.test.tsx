import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { ScheduleField } from "./ScheduleField";

function Harness({ initial }: { initial: string }) {
  const [cron, setCron] = useState(initial);
  return (
    <>
      <ScheduleField value={cron} disabled={false} onChange={setCron} />
      <span data-testid="cron">{cron}</span>
    </>
  );
}

describe("ScheduleField", () => {
  it("選每週幾幾點後改星期與時間，cron 與白話說明跟著變", () => {
    render(<Harness initial="0 9 * * *" />);
    fireEvent.change(screen.getByLabelText("時間"), { target: { value: "weekly" } });
    fireEvent.change(screen.getByLabelText("星期"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("觸發時間"), { target: { value: "18:30" } });
    expect(screen.getByTestId("cron")).toHaveTextContent("30 18 * * 5");
    expect(screen.getByRole("status")).toHaveTextContent("每週五 18:30");
  });

  it("選自訂 cron 後停在自訂，即使目前的值也能用白話選項表示", () => {
    render(<Harness initial="*/15 * * * *" />);
    fireEvent.change(screen.getByLabelText("時間"), { target: { value: "custom" } });
    expect(screen.getByLabelText("時間")).toHaveValue("custom");
    const input = screen.getByLabelText("cron 表達式");
    expect(input).toHaveValue("*/15 * * * *");
    fireEvent.change(input, { target: { value: "0 9 1 * *" } });
    expect(screen.getByTestId("cron")).toHaveTextContent("0 9 1 * *");
    expect(screen.getByRole("status")).toHaveTextContent("自訂：0 9 1 * *");
  });

  it("從自訂改回每 N 分鐘時，顯示分鐘欄", () => {
    render(<Harness initial="0 9 1 * *" />);
    expect(screen.getByLabelText("時間")).toHaveValue("custom");
    fireEvent.change(screen.getByLabelText("時間"), { target: { value: "every" } });
    expect(screen.getByLabelText("每隔幾分鐘（1–59）")).toHaveValue(5);
    expect(screen.getByTestId("cron")).toHaveTextContent("*/5 * * * *");
  });
});
