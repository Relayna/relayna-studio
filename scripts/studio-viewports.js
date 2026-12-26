// Pass this file to playwright-cli run-code with a synthetic Studio page already open.
async page => {
  const url = new URL(page.url());
  if (!["http:", "https:"].includes(url.protocol) || !["127.0.0.1", "localhost", "[::1]"].includes(url.hostname)) {
    throw new Error("Use a local synthetic Studio page.");
  }

  const initial = page.viewportSize();
  const results = [];
  const stamp = Date.now();
  try {
    for (const [name, width, height] of [["desktop", 1440, 960], ["mobile", 390, 844]]) {
      await page.setViewportSize({ width, height });
      await page.locator("#studio-content").waitFor({ state: "visible", timeout: 5000 });
      const overflow = await page.evaluate(async () => {
        await document.fonts.ready;
        return document.documentElement.scrollWidth - document.documentElement.clientWidth;
      });
      if (page.url() !== url.href) throw new Error("Studio navigated during capture.");
      const path = `output/playwright/studio-${stamp}-${name}.png`;
      await page.screenshot({ path, animations: "disabled" });
      results.push({ path, width, height, overflow });
    }
  } finally {
    if (initial) await page.setViewportSize(initial);
  }
  return results;
}
