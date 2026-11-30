const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const root = join(__dirname, '..');
const page = readFileSync(join(root, 'frontend/index.html'), 'utf8');
const scripts = [...page.matchAll(/<script>([\s\S]*?)<\/script>/g)];
const python = spawnSync('python', ['-c', `
import json
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)
inputs = [
    {"current_age": 22, "current_salary": 40_000 / (1.10 * 1.01**2)},
    {"current_salary": 100_000},
    {},
]
print(json.dumps([client.post("/calculate", json=i).json()["data"] for i in inputs]))
`], { cwd: join(root, 'backend'), encoding: 'utf8' });
assert.equal(python.status, 0, python.stderr || String(python.error));
const [comparison, highIncome, defaults] = JSON.parse(python.stdout);

const context = vm.createContext({
    URLSearchParams,
    window: { location: { search: '', hostname: 'localhost' } },
    document: {
        getElementById: () => ({ addEventListener() {} }),
        querySelectorAll: () => [],
        addEventListener() {},
    },
    d3: {
        select() {},
        format: () => value => value.toLocaleString('en-GB', { maximumFractionDigits: 0 }),
    },
});
for (const [, script] of scripts) {
    vm.runInContext(script.split('// Initial load')[0], context);
}

function render(row, real = false) {
    Object.assign(context, { row, real, panel: {} });
    vm.runInContext('currentData = [row]; showRealTerms = real; renderStudentLoanDetail(row.age, panel);', context);
    return context.panel.innerHTML;
}

function cells(html, label) {
    for (const [, row] of html.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)) {
        const values = [...row.matchAll(/<td[^>]*>(.*?)<\/td>/g)].map(([, value]) => value);
        if (values[0] === label) return values.slice(1, 3);
    }
    assert.fail('Missing row ' + label);
}

test('2027–28 renders each API scenario in nominal and 2025 pounds', () => {
    const row = comparison.find(row => row.year === 2027);
    const nominal = render(row);
    assert.match(nominal, /Tax year 2027–28 \(nominal £\)/);
    assert.deepEqual(cells(nominal, 'Repayment / lower interest threshold'), ['£30,590', '£29,385']);
    assert.deepEqual(cells(nominal, 'Upper interest threshold'), ['£55,055', '£52,885']);
    assert.deepEqual(cells(nominal, 'Annual interest rate'), ['4.54%', '4.74%']);
    assert.deepEqual(cells(nominal, 'Annual repayment (9%)'), ['£847', '£955']);
    assert.deepEqual(cells(nominal, '+ Accrued interest'), ['£2,304', '£2,401']);

    const real = render(row, true);
    assert.match(real, /Tax year 2027–28 \(2025 £\)/);
    for (const label of ['Repayment / lower interest threshold', 'Upper interest threshold', '+ Accrued interest']) {
        const expected = cells(nominal, label).map(value => {
            const pounds = Number(value.replace(/[^0-9]/g, ''));
            return '£' + Math.round(pounds / (1.0318 * 1.0193)).toLocaleString('en-GB');
        });
        assert.deepEqual(cells(real, label), expected);
    }
    assert.deepEqual(cells(real, 'Annual interest rate'), ['4.54%', '4.74%']);
});

test('2026–27 details reflect the September cap for both scenarios', () => {
    const html = render(highIncome[0]);
    assert.match(html, /Tax year 2026–27/);
    assert.deepEqual(cells(html, 'Annual interest rate'), ['6.08%', '6.08%']);
});

test('write-off renders the API write-off and zero accrued interest', () => {
    const row = defaults.find(row => row.baseline_sl_write_off > 0);
    const html = render(row);
    assert.deepEqual(cells(html, 'Annual interest rate'), ['—', '—']);
    assert.deepEqual(cells(html, '+ Accrued interest'), ['£0', '£0']);
    assert.deepEqual(cells(html, '= Debt at end of year'), ['£0', '£0']);
    assert.deepEqual(cells(html, '− Debt written off'), cells(html, 'Debt at start of year'));
});
