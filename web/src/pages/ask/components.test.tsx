import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { Source } from "../../api/types";
import { Answer } from "./Answer";
import { Composer } from "./Composer";
import { excerpt, SourcesPanel } from "./SourcesPanel";
import { newTurn, STAGES, type Turn } from "./state";
import { TurnView } from "./TurnView";

afterEach(() => {
  cleanup();
  sessionStorage.clear();
});

const src = (n: number, extra: Partial<Source> = {}): Source => ({
  n, chunk_id: `chunk-${n}`, document_id: "doc-1", document: `file${n}.pdf`, page: n + 3, text: `Text of passage ${n}. It has a second sentence.`,
  highlight: null, dense_rank: n, dense_score: 0.81, sparse_rank: n === 1 ? 2 : null, sparse_score: n === 1 ? 4.2 : null,
  fused_rank: n, rrf_score: 0.0325, relevance: 0.7, final_rank: n, cited: n === 1, ...extra,
});

describe("Answer", () => {
  test("citation numbers become buttons that report their number", async () => {
    const onCite = vi.fn();
    render(<Answer text="Twenty five days [1] or more [2]." selected={2} onCite={onCite} />);
    await userEvent.click(screen.getByRole("button", { name: "Source 1" }));
    expect(onCite).toHaveBeenCalledWith(1);
    expect(screen.getByRole("button", { name: "Source 2" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Source 1" }).getAttribute("aria-pressed")).toBe("false");
  });

  test("images, raw HTML and outside links never reach the screen", () => {
    const { container } = render(
      <Answer text={'![x](http://evil.test/a.png) <script>alert(1)</script><b>raw</b> [click](http://evil.test) <img src="http://evil.test/b.png">'} selected={null} onCite={() => {}} />,
    );
    expect(container.querySelector("img, script, b, a")).toBeNull();
    expect(container.textContent).toContain("click");
  });

  test("Markdown formatting and tables render", () => {
    const { container } = render(<Answer text={"**Bold** and a list:\n\n- one\n- two\n\n| a | b |\n|---|---|\n| 1 | 2 |"} selected={null} onCite={() => {}} />);
    expect(container.querySelector("strong")?.textContent).toBe("Bold");
    expect(container.querySelectorAll("li")).toHaveLength(2);
    expect(container.querySelector("table")).not.toBeNull();
  });
});

describe("excerpt", () => {
  const long = "A".repeat(300) + " THE KEY SENTENCE. " + "B".repeat(300);
  test("short passages are shown whole, with the highlight marked", () => {
    expect(excerpt("One. Two. Three.", "Two.", false)).toEqual({ before: "One. ", mark: "Two.", after: " Three." });
    expect(excerpt("One. Two.", null, false)).toEqual({ before: "One. Two.", mark: "", after: "" });
  });
  test("long passages are cut around the highlight until expanded", () => {
    const e = excerpt(long, "THE KEY SENTENCE.", false);
    expect(e.mark).toBe("THE KEY SENTENCE.");
    expect(e.before.startsWith("…") && e.after.endsWith("…")).toBe(true);
    expect((e.before + e.mark + e.after).length).toBeLessThan(long.length);
    expect(excerpt(long, "THE KEY SENTENCE.", true).before.length).toBe(300 + 1);
  });
  test("a highlight that is not in the text is ignored", () => {
    expect(excerpt(long, "not there", false).mark).toBe("");
  });
});

function panel(turn: Turn | null, selected: number | null = null, onSelect = vi.fn()) {
  return render(
    <MemoryRouter>
      <SourcesPanel turn={turn} selected={selected} onSelect={onSelect} open={false} onClose={() => {}} />
    </MemoryRouter>,
  );
}
const answered = (sources: Source[], cited: number[]): Turn => ({ ...newTurn("How many days of leave?"), status: "done", sources, cited, text: "x [1]" });

describe("SourcesPanel", () => {
  test("header says what the answer used", () => {
    panel(answered([src(1), src(2), src(3)], [1]));
    expect(screen.getByRole("heading", { name: "Sources" })).toBeTruthy();
    expect(screen.getByText("How many days of leave?")).toBeTruthy();
    expect(screen.getByText("3 passages, 1 cited")).toBeTruthy();
  });

  test("each row shows document, page, cited tag and score", () => {
    panel(answered([src(1), src(2)], [1]));
    const row = screen.getByText("file1.pdf").closest("button")!;
    expect(within(row).getByText("p. 4")).toBeTruthy();
    expect(within(row).getByText("Cited")).toBeTruthy();
    expect(within(row).getByText("Score 0.70")).toBeTruthy();
    expect(within(screen.getByText("file2.pdf").closest("button")!).getByText("Not cited")).toBeTruthy();
  });

  test("the toggle switches between final order and the order before reranking", async () => {
    const moved = [src(1, { final_rank: 2, fused_rank: 1 }), src(2, { final_rank: 1, fused_rank: 2 })];
    panel(answered(moved, [1]));
    const names = () => screen.getAllByText(/^file\d\.pdf$/).map((e) => e.textContent);
    expect(names()).toEqual(["file2.pdf", "file1.pdf"]);
    expect(screen.getByLabelText("Moved up 1")).toBeTruthy();
    expect(screen.getByLabelText("Moved down 1")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Before reranking" }));
    expect(names()).toEqual(["file1.pdf", "file2.pdf"]);
    expect(screen.queryByLabelText("Moved up 1")).toBeNull();
  });

  test("choosing a row reports its number", async () => {
    const onSelect = vi.fn();
    panel(answered([src(1), src(2)], [1]), null, onSelect);
    await userEvent.click(screen.getByText("file2.pdf"));
    expect(onSelect).toHaveBeenCalledWith(2);
  });

  test("the selected passage shows the highlight and why it was used", () => {
    panel(answered([src(1, { highlight: "It has a second sentence." })], [1]), 1);
    const detail = screen.getByLabelText("Passage 1");
    expect(within(detail).getByText("Page 4")).toBeTruthy();
    expect(detail.querySelector("mark")?.textContent).toBe("It has a second sentence.");
    expect(within(detail).getByText("Why this passage was used")).toBeTruthy();
    expect(within(detail).getByText("#1 · cosine 0.81")).toBeTruthy();
    expect(within(detail).getByText("#2 · BM25 4.20")).toBeTruthy();
    expect(within(detail).getByText("#1 · RRF 0.0325")).toBeTruthy();
    const link = within(detail).getByRole("link", { name: "Open page 4 in the document" });
    expect(link.getAttribute("href")).toBe("/documents/doc-1?page=4&passage=chunk-1");
  });

  test("long passages can be expanded", async () => {
    const text = "Start. " + "word ".repeat(150) + "End of passage.";
    panel(answered([src(1, { text, highlight: null })], [1]), 1);
    const quote = () => screen.getByLabelText("Passage 1").querySelector("blockquote")!.textContent!;
    expect(quote().length).toBeLessThan(text.length);
    await userEvent.click(screen.getByRole("button", { name: "Show full passage" }));
    expect(quote()).toBe(text);
  });

  test("a passage that can no longer be shown says so and cannot be opened", () => {
    panel(answered([src(1, { available: false, text: null, document: null })], [1]), 1);
    const row = screen.getByText("No longer available").closest("button")!;
    expect(row.hasAttribute("disabled")).toBe(true);
    expect(screen.queryByLabelText("Passage 1")).toBeNull();
  });

  test("empty states", () => {
    const { unmount } = panel(null);
    expect(screen.getByText("Passages used for an answer appear here.")).toBeTruthy();
    unmount();
    panel({ ...answered([], []), abstained: true });
    expect(screen.getByText("No passages were used for this answer.")).toBeTruthy();
  });
});

describe("Composer", () => {
  const collections = [{ id: "a", name: "Handbook" }, { id: "b", name: "Finance" }];
  const setup = (over: Partial<Parameters<typeof Composer>[0]> = {}) => {
    const props = { collections, scope: [] as string[], onScope: vi.fn(), busy: false, onSend: vi.fn(), onStop: vi.fn(), ...over };
    render(<Composer {...props} />);
    return props;
  };

  test("Enter sends and clears; Shift+Enter adds a line", async () => {
    const p = setup();
    const box = screen.getByLabelText("Your question") as HTMLTextAreaElement;
    await userEvent.type(box, "first line{Shift>}{Enter}{/Shift}second line");
    expect(p.onSend).not.toHaveBeenCalled();
    expect(box.value).toBe("first line\nsecond line");
    await userEvent.type(box, "{Enter}");
    expect(p.onSend).toHaveBeenCalledWith("first line\nsecond line");
    expect(box.value).toBe("");
  });

  test("an empty question is not sent", async () => {
    const p = setup();
    expect((screen.getByRole("button", { name: "Send" }) as HTMLButtonElement).disabled).toBe(true);
    await userEvent.type(screen.getByLabelText("Your question"), "   {Enter}");
    expect(p.onSend).not.toHaveBeenCalled();
  });

  test("while an answer streams there is a stop button instead of send", async () => {
    const p = setup({ busy: true });
    expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(p.onStop).toHaveBeenCalled();
    await userEvent.type(screen.getByLabelText("Your question"), "more{Enter}");
    expect(p.onSend).not.toHaveBeenCalled();
  });

  test("the draft survives a reload", async () => {
    setup();
    await userEvent.type(screen.getByLabelText("Your question"), "half written");
    cleanup();
    setup();
    expect((screen.getByLabelText("Your question") as HTMLTextAreaElement).value).toBe("half written");
  });

  test("collections can be chosen, shown as chips and removed", async () => {
    const p = setup({ scope: ["b"] });
    expect(screen.getByText("Finance")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Remove Finance" }));
    expect(p.onScope).toHaveBeenCalledWith([]);
    await userEvent.click(screen.getByRole("button", { name: /Collections/ }));
    await userEvent.click(screen.getByLabelText("Handbook"));
    expect(p.onScope).toHaveBeenCalledWith(["b", "a"]);
    await userEvent.click(screen.getByLabelText("All my collections"));
    expect(p.onScope).toHaveBeenLastCalledWith([]);
  });
});

describe("TurnView", () => {
  const noop = () => {};
  const view = (turn: Turn, extra: Partial<Parameters<typeof TurnView>[0]> = {}) =>
    render(<TurnView turn={turn} isLast selected={null} onCite={noop} onRated={noop} onRetry={noop} onDismiss={noop} onRegenerate={noop} onShowSources={noop} {...extra} />);

  test("while waiting it shows the four stages with the current one marked, and a skeleton", () => {
    const { container } = view({ ...newTurn("q"), stage: "merging" });
    expect(STAGES.map((s) => screen.getByText(s.label).textContent)).toEqual(STAGES.map((s) => s.label));
    expect(screen.getByText("Merging and reranking passages").closest("li")!.getAttribute("aria-current")).toBe("step");
    expect(screen.getByText("Searching by meaning").closest("li")!.className).toBe("done");
    expect(container.querySelector(".skeleton")).not.toBeNull();
  });

  test("once text arrives the stages go away", () => {
    const { container } = view({ ...newTurn("q"), stage: "writing", text: "Twenty" });
    expect(screen.queryByText("Writing the answer")).toBeNull();
    expect(container.querySelector(".skeleton")).toBeNull();
  });

  test("an error shows in place with Try again and Dismiss", async () => {
    const onRetry = vi.fn();
    const onDismiss = vi.fn();
    view({ ...newTurn("q"), status: "error", error: "The answer service isn't responding." }, { onRetry, onDismiss });
    expect(screen.getByRole("alert").textContent).toContain("The answer service isn't responding.");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(onRetry).toHaveBeenCalled();
    expect(onDismiss).toHaveBeenCalled();
  });

  test("a finished answer has time, cache note, copy and regenerate, and a fallback notice is quiet", () => {
    view({ ...newTurn("q"), status: "done", text: "Yes [1].", model: "gem-flash", latencyMs: 2140, cached: true, messageId: "m1", notice: { kind: "fallback_used", message: "A backup model wrote this answer." } });
    expect(screen.getByText("gem-flash")).toBeTruthy();
    expect(screen.getByText("2.1 s")).toBeTruthy();
    expect(screen.getByText("· from cache")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Copy answer" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Regenerate/ })).toBeTruthy();
    expect(screen.getByText("A backup model wrote this answer.").className).toBe("notice");
  });

  test("regenerate is offered only on the last answer", () => {
    view({ ...newTurn("q"), status: "done", text: "Yes.", messageId: "m1" }, { isLast: false });
    expect(screen.queryByRole("button", { name: /Regenerate/ })).toBeNull();
  });

  test("an abstention is its own state with no copy button", () => {
    view({ ...newTurn("q"), status: "done", abstained: true, text: "The documents don't cover this question. Collections searched: Handbook. Try rephrasing it or widening the scope.", messageId: "m1" });
    expect(screen.getByText("The documents don't cover this")).toBeTruthy();
    expect(screen.getByText(/Collections searched: Handbook/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Copy answer" })).toBeNull();
  });

  test("a stopped answer keeps what was written and says it was stopped", () => {
    view({ ...newTurn("q"), status: "stopped", text: "Employees receive" });
    expect(screen.getByText("Employees receive")).toBeTruthy();
    expect(screen.getByText("Stopped.")).toBeTruthy();
  });
});

test("thumbs down opens reasons and sends them", async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", fetchMock);
  const onRated = vi.fn();
  render(<TurnView turn={{ ...newTurn("q"), status: "done", text: "Yes.", messageId: "m9" }} isLast selected={null} onCite={() => {}} onRated={onRated} onRetry={() => {}} onDismiss={() => {}} onRegenerate={() => {}} onShowSources={() => {}} />);
  await userEvent.click(screen.getByRole("button", { name: "Bad answer" }));
  const dialog = screen.getByRole("dialog", { name: "What was wrong with this answer?" });
  for (const r of ["Wrong", "Incomplete", "Wrong source", "Outdated", "Other"]) expect(within(dialog).getByLabelText(r)).toBeTruthy();
  await userEvent.click(within(dialog).getByLabelText("Outdated"));
  await userEvent.type(within(dialog).getByLabelText("Comment (optional)"), "Changed in May");
  await userEvent.click(within(dialog).getByRole("button", { name: "Send feedback" }));
  const [url, init] = fetchMock.mock.calls[0];
  expect(url).toBe("/api/messages/m9/feedback");
  expect(JSON.parse(init.body)).toEqual({ rating: "down", reason: "outdated", comment: "Changed in May" });
  expect(onRated).toHaveBeenCalledWith("down");
  fireEvent.keyDown(document.body, { key: "Escape" });
  vi.unstubAllGlobals();
});
