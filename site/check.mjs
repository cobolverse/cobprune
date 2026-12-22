// node site/check.mjs _site (see harness.mjs)
import { check } from "./harness.mjs";

await check(process.argv[2] || "_site", async (page, name, assert) => {
  const status = page.locator("#status");
  await page.waitForSelector("#plant .dead");
  assert.match(await status.textContent(), /27 data items, 14 unused/);
  assert.equal(await page.locator("#plant .dead").count(), 14);
  await page.locator("#cut").click();
  assert.match(await status.textContent(), /same output/);
  assert.match(await page.locator("#diff .add").first().textContent(), /FILLER was WS-EMP-ID/);
  await page.locator("#cut").click();
  await page.selectOption("#pick", "1");
  assert.match(await status.textContent(), /48 data items/);
  assert.equal(await page.locator("#plant .kept").count(), 2);
  await page.selectOption("#pick", "0");
  // use a field that was dead: cobprune runs in the page
  const area = page.locator("#src textarea");
  await area.fill((await area.inputValue()).replace("STOP RUN", "DISPLAY WS-EMP-FAX\n           STOP RUN"));
  await page.waitForFunction(() => /13 unused/.test(document.querySelector("#status").textContent), null, { timeout: 60000 });
});
