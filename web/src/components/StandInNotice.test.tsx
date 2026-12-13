import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

vi.mock("../api/client", () => ({ api: vi.fn() }));

import { api } from "../api/client";
import { PrivacyProvider } from "../privacy";
import { StandInNotice } from "./StandInNotice";

const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });
const CONFIG = { analytics: null, organisation: null, contact: null, policy: { version: 1, updated: null }, uploads: { max_files: 20, max_mb: 25, supported: "PDF" } };
const NOTICE = "Answers come from a built-in stand-in, not a real model.";

async function show(config: Record<string, unknown>) {
  vi.mocked(api).mockResolvedValue(config);
  render(<PrivacyProvider><StandInNotice /></PrivacyProvider>);
  await settle();
}

afterEach(cleanup);

describe("stand-in notice", () => {
  test("is shown when the server says answers come from the stand-in", async () => {
    await show({ ...CONFIG, stand_in_model: true });
    expect(screen.getByRole("status").textContent).toContain(NOTICE);
  });
  test("is absent when the server says a real model answers", async () => {
    await show({ ...CONFIG, stand_in_model: false });
    expect(screen.queryByText(NOTICE)).toBeNull();
  });
  test("is absent when the server does not say anything about it", async () => {
    await show(CONFIG);
    expect(screen.queryByText(NOTICE)).toBeNull();
  });
});
