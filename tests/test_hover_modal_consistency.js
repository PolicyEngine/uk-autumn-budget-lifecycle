const assert = require('node:assert/strict');
const { chromium } = require('playwright');

const FRONTEND_URL = process.env.LOCAL_TEST ? 'http://localhost:8080/index.html' : 'https://uk-autumn-budget-lifecycle.vercel.app/';

async function main() {
    const browser = await chromium.launch({ headless: true });
    try {
        const page = await browser.newPage();
        const apiResponse = page.waitForResponse(response =>
            response.url().endsWith('/calculate/v2') && response.request().method() === 'POST');
        await page.goto(FRONTEND_URL);
        const payload = await (await apiResponse).json();
        assert.equal(payload.model_version, 'v2');
        const yearIndex = payload.data.findIndex(row => row.year === 2088);
        assert.ok(yearIndex >= 0, 'Expected a projection for 2088');
        const ageGroup = page.locator('#chart .age-group').nth(yearIndex);
        const hoverLabel = page.locator('#tooltip').getByText('Threshold freeze', { exact: true });
        const hoverValue = hoverLabel.locator('..').locator('.tooltip-value');
        const taxTab = page.getByRole('button', { name: 'Threshold freeze', exact: true });
        const taxDifference = page.locator('#modal-tax-panel tr')
            .filter({ hasText: 'Total income tax' }).locator('td').last();

        const row = payload.data[yearIndex];
        const priceFactor = 1.0318 * 1.0193 * 1.02**(row.year - 2027);
        for (const [real, factor] of [[true, priceFactor], [false, 1]]) {
            if (await page.locator('#real-terms-toggle').isChecked() !== real) {
                await page.locator('.toggle-slider').click();
            }
            await ageGroup.dispatchEvent('mouseover');
            const amount = Math.round(Math.abs(row.impact_threshold_freeze) / factor).toLocaleString('en-GB');
            assert.equal(await hoverValue.textContent(), `-£${amount}`);
            await ageGroup.dispatchEvent('click');
            await taxTab.click();
            assert.equal(await taxDifference.textContent(), `+£${amount}`);
            await page.locator('#modal-close').click();
        }
        console.log('Threshold freeze tooltip and detail match the v2 API in both currencies.');
    } finally {
        await browser.close();
    }
}

main().catch(error => {
    console.error(error);
    process.exitCode = 1;
});
