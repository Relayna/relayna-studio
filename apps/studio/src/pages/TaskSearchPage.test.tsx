import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { BrowserRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { TaskSearchPage } from "./TaskSearchPage";

vi.mock("../services-context", () => ({
  useStudioServices: () => ({ services: [{ environment: "prod", service_id: "orders" }] }),
}));

function mount(query = "") {
  window.history.replaceState({}, "", "/tasks/search?" + query);
  const fetcher = vi.fn(async (_path: string) => Response.json({ count: 0, items: [], next_cursor: "next" }));
  vi.stubGlobal("fetch", fetcher);
  render(<BrowserRouter><TaskSearchPage /></BrowserRouter>);
  return () => fetcher.mock.calls.map(([path]) => Object.fromEntries(new URL(path, window.location.href).searchParams));
}

const submit = () => fireEvent.click(screen.getByRole("button", { name: "Search" }));
const from = () => screen.getByLabelText("From (local time)");
const to = () => screen.getByLabelText("To (local time)");

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

it("submits, saves and pages the same UTC instants, including a repeated search", async () => {
  const requests = mount("environment=prod");
  const start = "2026-04-08T17:00";
  const end = "2026-04-08T17:15";
  const expected = { from: new Date(start).toISOString(), to: new Date(end).toISOString() };
  expect(screen.getByText(/Local time zone/)).toHaveTextContent(Intl.DateTimeFormat().resolvedOptions().timeZone);
  const filters = screen.getByText("More filters");
  fireEvent.click(filters);
  expect(filters.closest("details")).toHaveAttribute("open");
  fireEvent.change(from(), { target: { value: start } });
  fireEvent.change(to(), { target: { value: end } });
  fireEvent.click(filters);
  expect(filters).toHaveTextContent("More filters (2 set)");
  submit();
  await screen.findByText("Matches:");
  expect(Object.fromEntries(new URLSearchParams(window.location.search))).toMatchObject(expected);
  expect(requests()[0]).toMatchObject({ ...expected, service_id: "orders" });
  fireEvent.click(screen.getByRole("button", { name: "Save search" }));
  const [saved] = JSON.parse(localStorage.getItem("studio:saved-searches")!);
  expect(Object.fromEntries(new URLSearchParams(saved))).toMatchObject(expected);
  submit();
  await screen.findByText("Matches:");
  expect(requests()[1]).toMatchObject(expected);
  fireEvent.click(screen.getByRole("button", { name: "Load Next Page" }));
  await waitFor(() => expect(requests()[2]).toMatchObject({ ...expected, cursor: expect.any(String) }));
});

it("opens a previously saved offset-free local search and upgrades the URL", async () => {
  const old = "from=2026-04-08T17%3A00";
  localStorage.setItem("studio:saved-searches", JSON.stringify([old]));
  const requests = mount();
  fireEvent.change(screen.getByLabelText("Saved searches"), { target: { value: old } });
  await screen.findByText("Matches:");
  const instant = new Date("2026-04-08T17:00").toISOString();
  expect(requests()).toEqual([{ from: instant, limit: "50" }]);
  expect(new URLSearchParams(window.location.search).get("from")).toBe(instant);
  expect(from()).toHaveValue("2026-04-08T17:00");
});

it.each([
  ["2026-04-08T17:00+07:00", "2026-04-08T17:15+07:00", "2026-04-08T10:00:00.000Z", "2026-04-08T10:15:00.000Z"],
  ["2026-11-01T01:30-04:00", "2026-11-01T01:30-05:00", "2026-11-01T05:30:00.000Z", "2026-11-01T06:30:00.000Z"],
])("preserves offset-bearing instants across re-submission including DST folds (%s)", async (start, end, expectedStart, expectedEnd) => {
  const requests = mount(new URLSearchParams({ from: start, to: end }).toString());
  await screen.findByText("Matches:");
  submit();
  await screen.findByText("Matches:");
  expect(requests()).toHaveLength(2);
  for (const request of requests()) expect(request).toMatchObject({ from: expectedStart, to: expectedEnd });
});

it.each(["bad-date", "2026-02-31T12:30", "2026-02-31T12:30Z", "2026-06-01T40:00Z"])(
  "blocks invalid time windows in shared URLs (%s)", async (invalid) => {
    const requests = mount("from=" + invalid);
    expect(await screen.findByRole("alert")).toHaveTextContent("Choose valid dates and times");
    expect(requests()).toHaveLength(0);
  },
);

it("blocks a reversed range without changing the URL", async () => {
  const requests = mount();
  fireEvent.change(from(), { target: { value: "2026-04-08T17:01" } });
  fireEvent.change(to(), { target: { value: "2026-04-08T17:00" } });
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent("From must be earlier");
  expect(requests()).toHaveLength(0);
  expect(window.location.search).toBe("");
});

it("runs an explicit unfiltered search once when the last URL filter is removed", async () => {
  const requests = mount("task_id=foo");
  await screen.findByText("Matches:");
  fireEvent.change(screen.getByLabelText("Task ID"), { target: { value: "" } });
  submit();
  await waitFor(() => expect(requests()).toEqual([{ task_id: "foo", limit: "50" }, { limit: "50" }]));
  expect(window.location.search).toBe("");
  await screen.findByText("Matches:");
  fireEvent.click(screen.getByText("Clear"));
  expect(screen.queryByText("Matches:")).not.toBeInTheDocument();
  expect(requests()).toHaveLength(2);
});

it("invalidates a pending unfiltered search even when Clear leaves the URL unchanged", async () => {
  const requests = mount("environment=prod");
  expect(requests()).toEqual([]);
  let finish!: (response: Response) => void;
  vi.mocked(fetch).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
  submit();
  expect(screen.getByText(/Searching retained/)).toBeInTheDocument();
  fireEvent.click(screen.getByText("Clear"));
  expect(screen.queryByText(/Searching retained/)).not.toBeInTheDocument();
  await act(async () => finish(Response.json({ items: [], count: 0 })));
  expect(screen.queryByText("Matches:")).not.toBeInTheDocument();
  expect(window.location.search).toBe("?environment=prod");
});
