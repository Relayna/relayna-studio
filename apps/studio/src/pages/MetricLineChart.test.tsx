import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { MetricLineChart } from "./ServiceDetailPage";

it("scales large charts across all series and keeps the zero baseline", () => {
  const points = Array.from({ length: 1000 }, (_, i) => ({
    timestamp: new Date(i * 1000).toISOString(),
    value: 1,
  }));
  const series = Array.from({ length: 150 }, (_, i) => ({
    metric: "cpu_usage" as const, labels: { pod: `worker-${i}` }, unit: "cores", points,
  }));
  series[149].points = [...points, { timestamp: new Date(1_000_000).toISOString(), value: 2 }];
  render(<MetricLineChart series={series} stepSeconds={1} />);
  const paths = screen.getByRole("img").querySelectorAll("path");
  expect(paths).toHaveLength(150);
  expect(paths[0].getAttribute("d")).toMatch(/^M46.0,93.0/);
  expect(paths[149].getAttribute("d")).toMatch(/L616.0,28.0$/);
  expect(paths[6]).toHaveAttribute("aria-label", "worker-6");
  expect(paths[6].getAttribute("stroke")).not.toBe(paths[0].getAttribute("stroke"));
});
