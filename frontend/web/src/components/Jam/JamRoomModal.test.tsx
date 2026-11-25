import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { JamRoomModal } from "./JamRoomModal";

describe("JamRoomModal UI Component", () => {
  it("renders null when isOpen is false", () => {
    const { container } = render(
      <JamRoomModal isOpen={false} onClose={() => {}} />
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("renders modal header, profile options, and create/join controls when open", () => {
    render(<JamRoomModal isOpen={true} onClose={() => {}} />);

    expect(screen.getByText("Collaborative Jam Room")).toBeInTheDocument();
    expect(screen.getByText("1. Your Musician Profile")).toBeInTheDocument();
    expect(screen.getByText("2. Connect to Session")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Create New Jam Room" })
    ).toBeInTheDocument();
    expect(
      screen.getByPlaceholderText(/Enter Room ID/i)
    ).toBeInTheDocument();
  });

  it("renders instrument roles and allows selection", async () => {
    const user = userEvent.setup();
    render(<JamRoomModal isOpen={true} onClose={() => {}} />);

    const bassButton = screen.getByRole("button", { name: "Bass" });
    expect(bassButton).toBeInTheDocument();

    await user.click(bassButton);
    expect(bassButton.className).toContain("bg-primary");
  });

  it("triggers onClose when close button is clicked", async () => {
    const user = userEvent.setup();
    const handleClose = vi.fn();
    render(<JamRoomModal isOpen={true} onClose={handleClose} />);

    const closeBtn = screen.getByRole("button", { name: "Close Modal" });
    await user.click(closeBtn);
    expect(handleClose).toHaveBeenCalledTimes(1);
  });

  it("transitions to active room screen when creating a room", async () => {
    const user = userEvent.setup();
    render(<JamRoomModal isOpen={true} onClose={() => {}} />);

    const createBtn = screen.getByRole("button", { name: "Create New Jam Room" });
    await user.click(createBtn);

    // Active room bar and band members section should appear
    expect(screen.getByRole("button", { name: "Leave Room" })).toBeInTheDocument();
    expect(screen.getByText(/Round-Trip Latency/i)).toBeInTheDocument();
    expect(screen.getByText(/Clock Offset/i)).toBeInTheDocument();
    expect(screen.getByText(/Band Members/i)).toBeInTheDocument();
    expect(screen.getByText(/Collaboration Toggles/i)).toBeInTheDocument();
  });
});
