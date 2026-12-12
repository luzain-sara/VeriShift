import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ReviewPanel } from "../components/ReviewPanel";

describe("ReviewPanel", () => {
  it("Accept sends approve; Reject requires a comment; Edit calls onEdit", async () => {
    const onDecision = vi.fn().mockResolvedValue(undefined);
    const onEdit = vi.fn();
    const u = userEvent.setup();
    render(<ReviewPanel reviews={[]} onDecision={onDecision} onEdit={onEdit} />);

    await u.click(screen.getByText("Accept"));
    expect(screen.getByRole("alert")).toHaveTextContent("Enter reviewer name");
    expect(onDecision).not.toHaveBeenCalled();

    await u.type(screen.getByLabelText("reviewer"), "rachana");
    await u.click(screen.getByText("Accept"));
    expect(onDecision).toHaveBeenCalledWith("approve", "rachana", "");

    await u.click(screen.getByText("Reject"));
    expect(screen.getByRole("alert")).toHaveTextContent("needs a comment");
    await u.type(screen.getByLabelText("comment"), "rounding wrong");
    await u.click(screen.getByText("Reject"));
    expect(onDecision).toHaveBeenLastCalledWith("reject", "rachana", "rounding wrong");

    await u.click(screen.getByText("Edit"));
    expect(onEdit).toHaveBeenCalled();
  });
});

describe("ReviewPanel with stale evidence", () => {
  it("disables Accept and explains why, but still allows Reject and Edit", async () => {
    const onDecision = vi.fn().mockResolvedValue(undefined);
    const u = userEvent.setup();
    render(<ReviewPanel reviews={[]} onDecision={onDecision} onEdit={() => {}}
                        acceptBlockedReason="evidence is stale for the current candidate; reverify first" />);
    expect(screen.getByText("Accept")).toBeDisabled();
    expect(screen.getByText(/Accept unavailable: evidence is stale/)).toBeInTheDocument();
    expect(screen.getByText("Edit")).toBeEnabled();
    await u.type(screen.getByLabelText("reviewer"), "r");
    await u.type(screen.getByLabelText("comment"), "stale");
    await u.click(screen.getByText("Reject"));
    expect(onDecision).toHaveBeenCalledWith("reject", "r", "stale");
  });
});
