import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

const posthog = vi.hoisted(() => ({ init: vi.fn(), capture: vi.fn(), opt_out_capturing: vi.fn(), reset: vi.fn() }));
vi.mock("posthog-js", () => ({ default: posthog }));
vi.mock("./api/client", () => ({ api: vi.fn() }));

import { api } from "./api/client";
import { configure, forget, resetForTests, running, track } from "./analytics";
import { CookieBanner } from "./components/CookieBanner";
import { getChoice, setChoice, setPolicyVersion } from "./consent";
import { Cookies } from "./pages/Cookies";
import { PrivacyProvider } from "./privacy";

const CONFIG = { key: "phc_test", host: "https://eu.i.posthog.com" };
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

beforeEach(() => {
  localStorage.clear();
  posthog.init.mockClear();
  posthog.capture.mockClear();
  posthog.opt_out_capturing.mockClear();
  posthog.reset.mockClear();
  resetForTests();
  setPolicyVersion(1);
});
afterEach(cleanup);

describe("consent", () => {
  test("nothing is chosen at first, and a choice is remembered", () => {
    expect(getChoice()).toBeNull();
    setChoice("granted");
    expect(getChoice()).toBe("granted");
    setChoice("declined");
    expect(getChoice()).toBe("declined");
    setChoice(null);
    expect(getChoice()).toBeNull();
  });

  test("a choice made under an older policy is asked again", () => {
    localStorage.setItem("retriv.cookie-choice", JSON.stringify({ choice: "granted", version: 0 }));
    expect(getChoice()).toBeNull();
  });

  test("garbage in storage is treated as no choice", () => {
    localStorage.setItem("retriv.cookie-choice", "not json");
    expect(getChoice()).toBeNull();
    localStorage.setItem("retriv.cookie-choice", JSON.stringify({ choice: "maybe", version: 1 }));
    expect(getChoice()).toBeNull();
  });
});

describe("analytics", () => {
  test("nothing is loaded or sent before the person accepts", async () => {
    configure(CONFIG);
    await settle();
    expect(posthog.init).not.toHaveBeenCalled();
    track("question_asked", { collections: 1, follow_up: false });
    expect(posthog.capture).not.toHaveBeenCalled();
    expect(running()).toBe(false);
  });

  test("declining keeps it off", async () => {
    setChoice("declined");
    configure(CONFIG);
    await settle();
    expect(posthog.init).not.toHaveBeenCalled();
  });

  test("accepting starts it with masking on and automatic capture off; withdrawing stops it", async () => {
    configure(CONFIG);
    setChoice("granted");
    await settle();
    expect(posthog.init).toHaveBeenCalledTimes(1);
    const [key, options] = posthog.init.mock.calls[0];
    expect(key).toBe("phc_test");
    expect(options).toMatchObject({
      api_host: "https://eu.i.posthog.com",
      autocapture: false,
      respect_dnt: true,
      person_profiles: "identified_only",
      disable_session_recording: true, // replay is off even if the PostHog project turns it on
      session_recording: { maskAllInputs: true, maskTextSelector: "*" },
    });
    expect(running()).toBe(true);
    setChoice("declined");
    expect(posthog.opt_out_capturing).toHaveBeenCalled();
    expect(posthog.reset).toHaveBeenCalledWith(true);
    expect(running()).toBe(false);
  });

  test("a choice already made is honoured when the page loads", async () => {
    setChoice("granted");
    configure(CONFIG);
    await settle();
    expect(posthog.init).toHaveBeenCalledTimes(1);
  });

  test("without a configuration it never starts, even if accepted", async () => {
    configure(null);
    setChoice("granted");
    await settle();
    expect(posthog.init).not.toHaveBeenCalled();
  });

  test("events carry only the allowed numbers and ratings, never text", async () => {
    setChoice("granted");
    configure(CONFIG);
    await settle();
    track("question_asked", { collections: 2, follow_up: true, question: "What is the CEO's salary?", text: "secret" } as never);
    track("feedback_given", { rating: "down", comment: "the answer was wrong about my bonus" } as never);
    track("citation_opened", { n: 3 });
    track("document_uploaded", { files: 2, name: "payroll.xlsx" } as never);
    expect(posthog.capture.mock.calls).toEqual([
      ["question_asked", { collections: 2, follow_up: true }],
      ["feedback_given", { rating: "down" }],
      ["citation_opened", { n: 3 }],
      ["document_uploaded", { files: 2 }],
    ]);
    expect(JSON.stringify(posthog.capture.mock.calls)).not.toMatch(/salary|bonus|payroll|secret/);
  });

  test("an event that throws never breaks the page", async () => {
    setChoice("granted");
    configure(CONFIG);
    await settle();
    posthog.capture.mockImplementationOnce(() => {
      throw new Error("boom");
    });
    expect(() => track("scope_changed", { collections: 1 })).not.toThrow();
  });

  test("forgetting removes the analytics cookies and stored entries and nothing else", () => {
    document.cookie = "ph_phc_test_posthog=abc; path=/";
    document.cookie = "other=keep; path=/";
    localStorage.setItem("ph_phc_test_posthog", "{}");
    localStorage.setItem("retriv.theme", "dark");
    forget();
    expect(document.cookie).not.toContain("ph_phc_test_posthog");
    expect(document.cookie).toContain("other=keep");
    expect(localStorage.getItem("ph_phc_test_posthog")).toBeNull();
    expect(localStorage.getItem("retriv.theme")).toBe("dark");
  });
});

function wrap(ui: React.ReactElement, path = "/ask") {
  return render(<MemoryRouter initialEntries={[path]}><PrivacyProvider>{ui}</PrivacyProvider></MemoryRouter>);
}
const policy = { version: 1, updated: "12 December 2026" };
const configured = { analytics: CONFIG, organisation: "Example Ltd", contact: "privacy@example.com", policy };

describe("the banner", () => {
  test("is hidden when analytics is not configured", async () => {
    vi.mocked(api).mockResolvedValue({ analytics: null, organisation: null, contact: null, policy });
    wrap(<CookieBanner />);
    await settle();
    expect(screen.queryByRole("region", { name: /analytics cookies/i })).toBeNull();
  });

  test("asks once, with Accept and Decline side by side, and Decline stays off", async () => {
    vi.mocked(api).mockResolvedValue(configured);
    wrap(<CookieBanner />);
    await settle();
    expect(screen.getByRole("region", { name: "Can we use analytics cookies?" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Read the cookie policy" }).getAttribute("href")).toBe("/cookies");
    fireEvent.click(screen.getByRole("button", { name: "Decline" }));
    await settle();
    expect(screen.queryByRole("region", { name: /analytics cookies/i })).toBeNull();
    expect(getChoice()).toBe("declined");
    expect(posthog.init).not.toHaveBeenCalled();
  });

  test("Accept hides it and starts analytics", async () => {
    vi.mocked(api).mockResolvedValue(configured);
    wrap(<CookieBanner />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await settle();
    expect(screen.queryByRole("region", { name: /analytics cookies/i })).toBeNull();
    expect(posthog.init).toHaveBeenCalledTimes(1);
  });

  test("does not appear again once a choice was made, and not on the policy page", async () => {
    vi.mocked(api).mockResolvedValue(configured);
    setChoice("declined");
    wrap(<CookieBanner />);
    await settle();
    expect(screen.queryByRole("region", { name: /analytics cookies/i })).toBeNull();
    cleanup();
    setChoice(null);
    wrap(<CookieBanner />, "/cookies");
    await settle();
    expect(screen.queryByRole("region", { name: /analytics cookies/i })).toBeNull();
  });
});

describe("the policy page", () => {
  test("lists the always-on cookie and the analytics cookie, who is responsible, and lets the choice change", async () => {
    vi.mocked(api).mockResolvedValue(configured);
    wrap(<Cookies />, "/cookies");
    await settle();
    expect(screen.getByRole("heading", { name: "Cookie policy" })).toBeTruthy();
    expect(screen.getByText("retriv_session")).toBeTruthy();
    expect(screen.getByText(/ph_…_posthog/)).toBeTruthy();
    expect(screen.getByText(/Example Ltd runs this site/)).toBeTruthy();
    expect(screen.getByText(/privacy@example.com/)).toBeTruthy();
    expect(screen.getByText("You have not chosen yet.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await settle();
    expect(screen.getByText("You have accepted analytics cookies.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Accept" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Decline" }));
    await settle();
    expect(screen.getByText("You have declined analytics cookies.")).toBeTruthy();
    expect(posthog.opt_out_capturing).toHaveBeenCalled();
  });

  test("says plainly when there is no analytics and nothing to choose", async () => {
    vi.mocked(api).mockResolvedValue({ analytics: null, organisation: null, contact: null, policy });
    wrap(<Cookies />, "/cookies");
    await settle();
    expect(screen.getByText(/does not use analytics cookies/)).toBeTruthy();
    expect(screen.getByText("There is nothing to choose.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
    expect(screen.getByText(/Whoever runs this Retriv site/)).toBeTruthy();
  });
});

describe("when the browser blocks storage", () => {
  test("the choice still lasts for the page and nothing throws", () => {
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    setChoice("granted");
    expect(getChoice()).toBe("granted");
    set.mockRestore();
    get.mockRestore();
    setChoice(null); // storage works again, so the normal path takes over
    expect(getChoice()).toBeNull();
  });
});
