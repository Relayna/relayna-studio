import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it } from "vitest";
import { Link } from "./scoped-link";

it.each(["/services/orders", "/tasks/orders/123"])("keeps the environment on query links within %s", (path) => {
  render(
    <MemoryRouter initialEntries={[`${path}?environment=prod&view=details`]}>
      <Link to="?view=monitor&layout=logs#logs">Logs</Link>
      <Link to="?environment=dev">Switch</Link>
    </MemoryRouter>,
  );
  expect(screen.getByText("Logs")).toHaveAttribute("href", `${path}?view=monitor&layout=logs&environment=prod#logs`);
  expect(screen.getByText("Switch")).toHaveAttribute("href", `${path}?environment=dev`);
});
