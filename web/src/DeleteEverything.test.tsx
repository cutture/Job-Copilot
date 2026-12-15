import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { DeleteEverything, DeletionReportView } from "./DeleteEverything";
import { fakeApi } from "./test/fakeApi";

const report = {
  deleted: { "Job Postings": 4, Applications: 1 },
  not_deleted: ["Files you downloaded stay on your computer. Delete them yourself."],
  notes: [
    "This month's spending stays in the ledger, with no link to your Applications, so it still counts towards your " +
      "Monthly cap. Spending ledger entries from earlier months are deleted.",
  ],
};

describe("DeleteEverything", () => {
  it("deletes only once DELETE is typed, then reports what was and wasn't deleted", async () => {
    const api = fakeApi({ "POST /api/delete-everything": report });
    const onDeleted = vi.fn();
    render(<DeleteEverything onDeleted={onDeleted} />);
    const button = screen.getByRole("button", { name: "Delete Everything" });

    fireEvent.change(screen.getByLabelText("Type DELETE to confirm"), { target: { value: "delete" } });
    expect(button.hasAttribute("disabled")).toBe(true);
    fireEvent.change(screen.getByLabelText("Type DELETE to confirm"), { target: { value: "DELETE" } });
    fireEvent.click(screen.getByLabelText(/Also delete Eval Runs/));
    fireEvent.click(button);

    await vi.waitFor(() => expect(onDeleted).toHaveBeenCalledWith(report));
    expect(api.calls).toEqual([
      { method: "POST", url: "/api/delete-everything", body: { confirm: "DELETE", include_eval_runs: true } },
    ]);
  });

  it("says this month's spending is kept, so the Monthly cap still counts it", () => {
    render(<DeleteEverything onDeleted={() => {}} />);

    expect(screen.getByText(/and spending ledger entries from earlier months\./)).toBeTruthy();
    expect(screen.getByText(/This month's spending is kept, with no link to your Applications/)).toBeTruthy();
  });

  it("offers an export of the person's data first", () => {
    render(<DeleteEverything onDeleted={() => {}} />);

    const link = screen.getByRole("link", { name: "Download my Profile and Applications first" });
    expect(link.getAttribute("href")).toBe("/api/export");
    expect(link.hasAttribute("download")).toBe(true);
  });

  it("lists the report", () => {
    render(<DeletionReportView report={report} />);

    expect(screen.getByText("Job Postings: 4 deleted")).toBeTruthy();
    expect(screen.getByText(/downloaded stay on your computer/)).toBeTruthy();
    expect(screen.getByText(/still counts towards your Monthly cap/)).toBeTruthy();
  });
});
