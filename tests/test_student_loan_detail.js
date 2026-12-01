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
assessment_inputs = {
    "current_age": 22, "current_salary": 28_350 / (1.05 * 1.01),
    "dividends_per_year": 0, "savings_interest_per_year": 0, "property_income_per_year": 5_000,
}
inputs = [
    {"current_age": 22, "current_salary": 40_000 / (1.10 * 1.01**2)},
    {"current_salary": 100_000},
    {},
    {"petrol_spending_per_year": 1_500},
    {"current_age": 22, "current_salary": 30_000, "dividends_per_year": 8_500,
     "savings_interest_per_year": 0, "property_income_per_year": 0},
    {"current_age": 22, "current_salary": 50_000, "salary_sacrifice_per_year": 0},
    {"current_age": 18, "current_salary": 50_000},
    {**assessment_inputs, "plan2_self_assessment": True},
    assessment_inputs,
]
print(json.dumps([client.post("/calculate", json=i).json()["data"] for i in inputs]))
`], { cwd: join(root, 'backend'), encoding: 'utf8', maxBuffer: 4 * 1024 * 1024 });
assert.equal(python.status, 0, python.stderr || String(python.error));
const [comparison, highIncome, defaults, fuel, dividends, noSacrifice, younger, assessed, paye] = JSON.parse(python.stdout);

class Element extends EventTarget {
    constructor() {
        super();
        this.style = {};
        const classes = new Set();
        this.classList = {
            add: name => classes.add(name),
            remove: name => classes.delete(name),
            contains: name => classes.has(name),
            toggle: (name, enabled) => enabled ? classes.add(name) : classes.delete(name),
        };
    }

    getAttribute() {
        return null;
    }

    click() {
        this.dispatchEvent(new Event('click'));
    }
}

const elements = new Map();
function getElementById(id) {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
}

// Register the tabs and panels that the real modal creates in its HTML.
const modalBody = getElementById('modal-body');
Object.defineProperty(modalBody, 'innerHTML', {
    set(html) {
        const tabs = [...html.matchAll(/data-modal-tab="([^"]+)"/g)].map(([, name]) => {
            const tab = new Element();
            tab.dataset = { modalTab: name };
            return tab;
        });
        const parts = html.split(/<div id="(modal-[\w-]+-panel)" class="modal-panel" style="([^"]*)">/);
        const panels = [];
        for (let index = 1; index < parts.length; index += 3) {
            const [id, style, markup] = parts.slice(index, index + 3);
            const panel = new Element();
            panel.style.display = style ? 'none' : '';
            panel.innerHTML = markup.slice(0, markup.lastIndexOf('</div>'));
            elements.set(id, panel);
            panels.push(panel);
        }
        this.querySelectorAll = selector => selector === '.modal-tab' ? tabs : panels;
    },
});

const context = vm.createContext({
    URLSearchParams,
    window: { location: { search: '', hostname: 'localhost' } },
    document: { getElementById, querySelectorAll: () => [], addEventListener() {} },
    d3: {
        select(selector) {
            if (selector === '#tooltip') {
                return { style() {}, html: html => { context.tooltipHtml = html; } };
            }
        },
        sum: (values, accessor) => values.reduce((total, value) => total + accessor(value), 0),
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

function cells(html, label, { projections = false, difference = false } = {}) {
    for (const [, row] of html.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)) {
        const values = [...row.matchAll(/<td[^>]*>(.*?)<\/td>/g)].map(([, value]) =>
            value.replace('<sup aria-label="Projected">*</sup>', projections ? '*' : ''));
        if (values[0] === label) {
            return difference ? values[3].replace(/<[^>]*>/g, '') : values.slice(1, 3);
        }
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


test('the currency toggle updates the open Summary and Student loan tabs', () => {
    const row = comparison.find(row => row.year === 2027);
    context.row = row;
    // Leave the chart drawing to D3 and capture the same data it consumes.
    vm.runInContext(`
        renderChart = () => { globalThis.chartRow = getDisplayData()[0]; };
        currentData = [row];
        showModal(row.age, 'summary');
    `, context);

    function toggleCurrency(real) {
        const toggle = getElementById('real-terms-toggle');
        toggle.checked = real;
        toggle.dispatchEvent(new Event('change'));
    }

    function selectTab(name) {
        modalBody.querySelectorAll('.modal-tab').find(tab => tab.dataset.modalTab === name).click();
    }

    function assertSummary(real, payment) {
        const panel = getElementById('modal-summary-panel');
        assert.notEqual(panel.style.display, 'none');
        assert.ok(panel.innerHTML.includes(`Income & deductions (${real ? '2025 £' : 'nominal £'})`));
        assert.deepEqual(cells(panel.innerHTML, 'Student loan payment'), [payment]);
        const pound = amount => '£' + Math.round(Math.abs(amount)).toLocaleString('en-GB');
        const signed = amount => (amount >= 0 ? '+' : '-') + pound(amount);
        for (const [label, key] of [
            ['Gross income', 'gross_income'],
            ['Income tax', 'income_tax'],
            ['National insurance', 'national_insurance'],
            ['Student loan debt remaining', 'student_loan_debt_remaining'],
        ]) {
            assert.deepEqual(cells(panel.innerHTML, label), [pound(context.chartRow[key])]);
        }
        const impacts = Object.entries(context.chartRow)
            .filter(([key]) => key.startsWith('impact_')).map(([, impact]) => impact);
        const displayed = [...panel.innerHTML.matchAll(/<td>Impact<\/td><td>([^<]*)<\/td>/g)]
            .map(([, impact]) => impact);
        assert.deepEqual(displayed.sort(), impacts.map(signed).sort());
        assert.deepEqual(cells(panel.innerHTML, 'Total'), [signed(impacts.reduce((a, b) => a + b, 0))]);
    }

    function assertStudentLoan(real, payment) {
        const panel = getElementById('modal-student-loan-panel');
        assert.notEqual(panel.style.display, 'none');
        assert.ok(panel.innerHTML.includes(`Tax year 2027–28 (${real ? '2025 £' : 'nominal £'})`));
        assert.equal(cells(panel.innerHTML, 'Annual repayment (9%)')[1], payment);
    }

    toggleCurrency(false);
    assertSummary(false, '£955');
    toggleCurrency(true);
    assertSummary(true, '£908');
    selectTab('student-loan');
    assertStudentLoan(true, '£908');
    toggleCurrency(false);
    assertStudentLoan(false, '£955');
    selectTab('summary');
    assertSummary(false, '£955');
});

test('the Plan 2 detail marks projected values and names both scenarios and sources', () => {
    const threshold = 'Repayment / lower interest threshold';
    const upper = 'Upper interest threshold';
    const rate = 'Annual interest rate';
    const projected = { projections: true };
    const known = render(highIncome.find(row => row.year === 2026));
    assert.deepEqual(cells(known, threshold, projected), ['£29,385', '£29,385']);
    assert.deepEqual(cells(known, rate, projected), ['6.08%', '6.08%']);

    const freeze = render(comparison.find(row => row.year === 2027));
    assert.match(freeze, />Without freeze<\/th>/);
    assert.match(freeze, />With freeze<\/th>/);
    assert.deepEqual(cells(freeze, threshold, projected), ['£30,590*', '£29,385']);
    assert.deepEqual(cells(freeze, upper, projected), ['£55,055*', '£52,885']);
    assert.deepEqual(cells(freeze, rate, projected), ['4.54%*', '4.74%*']);
    assert.match(freeze, /Both columns use day-weighted rates and the same dated caps/);
    assert.match(freeze, /infers its March 2027–2032 RPI inputs from DfE’s rounded thresholds/);
    assert.match(freeze, /From March 2033 the model assumes 2.4% RPI/);
    assert.match(freeze, /uksiod_20261175_en_001\.pdf/);
    assert.match(freeze, /march-2026-economic-and-fiscal-outlook-detailed-forecast-tables-economy/);
    assert.match(freeze, /-£1,205<\/span><sup aria-label="Projected">\*<\/sup>/);
    assert.match(freeze, /the-long-run-difference-between-rpi-and-cpi-inflation/);

    const uprated = render(comparison.find(row => row.year === 2030));
    assert.deepEqual(cells(uprated, threshold, projected), ['£33,240*', '£30,210*']);
    assert.deepEqual(cells(uprated, upper, projected), ['£59,815*', '£54,370*']);
    const writtenOff = render(defaults.find(row => row.baseline_sl_write_off > 0));
    assert.deepEqual(cells(writtenOff, rate, projected), ['—', '—']);
});

test('the page labels opening debt and explains the annual repayment and interest order', () => {
    assert.match(page, /for="student_loan_debt"[^>]*>Opening student loan balance/);
    assert.match(page, /start of 2026–27/);
    assert.match(page, /before applying interest to the remaining balance, so a loan paid off that year shows zero interest/);
    assert.match(page, /interest is calculated daily and added monthly/);
    const detail = render(comparison.find(row => row.year === 2027));
    assert.match(detail, /Estimated first repayment due date: 6 April 2026/);
    assert.match(detail, /deducts the full year’s repayment before charging interest/);
});

test('the methodology gives rail and fuel duty distinct long-run assumptions', () => {
    assert.match(page, /2\.39% RPI for rail fares, plus a 1 percentage point fare uplift, and 2\.9% annual growth in fuel duty rates/);
    assert.match(page, /resume RPI uprating from April 2027/);
});

test('the Budget copy dates the rail, tax and salary sacrifice measures', () => {
    assert.match(page, /regulated rail fares in England from March 2026/);
    assert.match(page, /higher-rate threshold \(£50,270\) stay frozen through 5 April 2031/);
    assert.match(page, /ordinary and upper dividend rates rise by 2 percentage points from 6 April 2026/);
    assert.match(page, /Separate changes to savings and property income tax rates start on 6 April 2027/);
    assert.match(page, /approximates these changes by increasing its calculated unearned-income tax by 5%/);
    assert.match(page, /From 6 April 2029, pension salary sacrifice above £2,000 a year/);
    assert.match(page, /8% in the main band and 2% above the upper earnings limit/);
});

function inModal(row, tab, real = false) {
    Object.assign(context, { row, real, tab });
    vm.runInContext('currentData = [row]; showRealTerms = real; showModal(row.age, tab);', context);
    return getElementById(`modal-${tab}-panel`).innerHTML;
}

test('both income-tax freeze end years are reflected and the additional rate is separate', () => {
    const html = inModal(defaults.find(row => row.year === 2028), 'tax');
    assert.deepEqual(cells(html, 'Personal allowance'), ['£12,830', '£12,570']);
    assert.deepEqual(cells(html, 'Higher-rate threshold (with full personal allowance)'), ['£51,330', '£50,270']);
    assert.deepEqual(cells(html, 'Additional-rate threshold'), ['£125,660', '£125,140']);
    assert.match(html, /Additional-rate threshold projection/);
    assert.match(html, /£100,000 plus twice the personal allowance/);
    assert.match(html, /2028–29 without the extension and 2031–32 with it/);
    assert.match(html, /taper took effect in 2010–11/);
});

test('fuel duty displays calendar-year backend rates and duty without deflating the rates', () => {
    getElementById('petrol_spending_per_year').value = '1500';
    const label = 'Fuel duty rate (nominal pence per litre)';
    const first = inModal(fuel.find(row => row.year === 2026), 'fuel-duty');
    assert.deepEqual(cells(first, label), ['58.51p', '53.45p']);
    assert.match(first, /single 1 April 2026 increase/);
    const row = fuel.find(row => row.year === 2027);
    const nominal = inModal(row, 'fuel-duty');
    assert.match(nominal, /January–December calendar-year averages/);
    assert.deepEqual(cells(nominal, label), ['61.78p', '59.02p']);
    assert.deepEqual(cells(nominal, 'Total duty paid'), ['£662', '£632']);
    assert.deepEqual(cells(nominal, 'Annual saving from lower duty'), ['£0', '£30']);
    const real = inModal(row, 'fuel-duty', true);
    assert.deepEqual(cells(real, label), ['61.78p', '59.02p']);
    assert.deepEqual(cells(real, 'Annual saving from lower duty'), ['£0', '£29']);
});

test('the open unearned-income tab converts the same API tax difference once', () => {
    getElementById('dividends_per_year').value = '8500';
    getElementById('savings_interest_per_year').value = '0';
    getElementById('property_income_per_year').value = '0';
    const row = dividends.find(row => row.year === 2032);
    const nominal = inModal(row, 'unearned-income');
    assert.match(nominal, /2032 \(nominal £\)/);
    assert.match(nominal, /dividends from 6 April 2026 and on savings and property income from 6 April 2027/);
    assert.equal(cells(nominal, 'Total unearned income tax', { difference: true }), '+£153');
    const toggle = getElementById('real-terms-toggle');
    toggle.checked = true;
    toggle.dispatchEvent(new Event('change'));
    const panel = getElementById('modal-unearned-income-panel');
    assert.notEqual(panel.style.display, 'none');
    assert.match(panel.innerHTML, /2032 \(2025 £\)/);
    const chartCost = vm.runInContext('-getDisplayData()[0].impact_unearned_income_tax', context);
    assert.equal(cells(panel.innerHTML, 'Total unearned income tax', { difference: true }),
        `+£${Math.round(chartCost)}`);
    assert.ok(chartCost > 100);
});

test('zero salary sacrifice generates zero employee, employer and household costs', () => {
    getElementById('salary_sacrifice_per_year').value = '0';
    const row = noSacrifice.find(row => row.year === 2029);
    for (const real of [false, true]) {
        const html = inModal(row, 'salary-sacrifice', real);
        for (const label of ['Additional employee NICs', 'Additional employer NICs', 'Modelled household cost']) {
            assert.deepEqual(cells(html, label), ['£0', '£0']);
        }
        assert.match(html, /pass-through assumption/);
    }
});

test('both student loan repayment rows use the chart impact with a cost sign', () => {
    const row = defaults.find(row => row.year === 2028);
    for (const [real, expected] of [[false, '+£189'], [true, '+£176']]) {
        const html = render(row, real);
        for (const label of ['Annual repayment (9%)', '− Repayment']) {
            assert.equal(cells(html, label, { difference: true }), expected);
        }
        const cash = row.sl_cash_flows.reform;
        const balance = cash.opening_debt - cash.payment;
        const displayed = real ? balance / (1.0318 * 1.0193 * 1.02) : balance;
        assert.equal(cells(html, '= After repayment')[1], '£' + Math.round(displayed).toLocaleString('en-GB'));
    }
});

test('the chart tooltip shows reform interest, write-off and a zero closing balance on cancellation', () => {
    const hover = page.match(/\.on\('mouseover', (function\(event, d\) \{[\s\S]*?\})\)\s*\.on\('mousemove'/)[1];
    const tooltipRows = (row, real) => {
        Object.assign(context, { row, real });
        vm.runInContext(`
            currentData = [row];
            showRealTerms = real;
            (${hover})(null, { ...getDisplayData()[0], bars: [] });
        `, context);
        return context.tooltipHtml;
    };
    for (const real of [false, true]) {
        const accrual = comparison.find(row => row.year === 2027);
        const interest = real ? '2,283' : '2,401';
        assert.ok(tooltipRows(accrual, real).includes(
            `Student loan interest accrued (with freeze)</span><span class="tooltip-value">+£${interest}`));
        const cancellation = defaults.find(row => row.reform_sl_write_off > 0);
        const html = tooltipRows(cancellation, real);
        assert.match(html, /Student loan closing balance \(with freeze\)<\/span><span class="tooltip-value">£0/);
        const writeOff = cells(render(cancellation, real), '− Debt written off')[1];
        assert.ok(html.includes(`Student loan debt written off (with freeze)</span><span class="tooltip-value">−${writeOff}`));
        assert.equal(cancellation.impact_sl_threshold_freeze, 0);
    }
});

test('the age-19 earnings and age-derived repayment date use distinct labels', () => {
    const row = younger.find(row => row.age === 19);
    assert.equal(row.employment_income, 48530);
    assert.match(page, /can include earnings before age 22/);
    assert.match(render(row), /Estimated first repayment due date: 6 April 2030/);
});

test('the Plan 2 income selector is sent to the API and the detail displays assessed income', () => {
    const selector = getElementById('plan2_self_assessment');
    selector.checked = true;
    assert.match(page, /type="checkbox" id="plan2_self_assessment"/);
    assert.equal(vm.runInContext('getInputs().plan2_self_assessment', context), true);
    const html = render(assessed[0]);
    assert.match(html, /Assessed income \(Self Assessment\): £33,350/);
    assert.deepEqual(cells(html, 'Annual repayment (9%)'), ['£357', '£357']);
});

// Captured with FastAPI TestClient against backend/main.py at origin/main
// (c6bc62553ace81e14c1dc14404c8fb711a7dcf22). POST /calculate with
// current_age=22, current_salary=38000, life_expectancy=23 and debt 45000 or 0.
const mainResponses = JSON.parse(readFileSync(join(__dirname, 'fixtures/main_calculate.json'), 'utf8'));

test('the frontend renders the main API response in both currencies with and without a loan', async () => {
    const selectorGroup = getElementById('plan2-self-assessment-control');
    getElementById('rail_spending_per_year').value = '2000';
    vm.runInContext(`
        modalOverlay.classList.remove('active');
        renderChart = () => { globalThis.chartRow = getDisplayData()[0]; };
    `, context);

    const toggle = getElementById('real-terms-toggle');
    for (const response of mainResponses) {
        context.chartRow = undefined;
        context.fetch = async () => ({ json: async () => response });
        await vm.runInContext('fetchData()', context);
        assert.ok(context.chartRow, 'the response reached the chart');
        assert.equal(selectorGroup.hidden, true);
        const [row] = response.data;
        for (const real of [false, true]) {
            toggle.checked = real;
            toggle.dispatchEvent(new Event('change'));
            const deflator = real ? 1.0318 : 1;
            for (const key of ['gross_income', 'student_loan_payment', 'student_loan_debt_remaining',
                'impact_fuel_duty_freeze', 'impact_unearned_income_tax', 'impact_salary_sacrifice_cap']) {
                assert.equal(context.chartRow[key], row[key] / deflator);
            }
            const tooltip = vm.runInContext('renderLoanTooltipRows(chartRow)', context);
            if (row.student_loan_payment) {
                assert.match(tooltip, /Student loan/);
                assert.match(tooltip, /SL debt remaining/);
            } else {
                assert.equal(tooltip, '');
            }
            for (const tab of ['student-loan', 'salary-sacrifice', 'fuel-duty', 'unearned-income']) {
                context.requestedTab = tab;
                vm.runInContext('showModal(chartRow.age, requestedTab)', context);
                assert.deepEqual(modalBody.querySelectorAll('.modal-tab').map(t => t.dataset.modalTab),
                    ['summary', 'tax', 'rail-fare']);
                assert.equal(getElementById('modal-summary-panel').style.display, '');
                const debt = '£' + Math.round(row.student_loan_debt_remaining / deflator).toLocaleString('en-GB');
                assert.deepEqual(cells(getElementById('modal-summary-panel').innerHTML, 'Student loan debt remaining'), [debt]);
            }
        }
    }

    // Each capability is gated independently on a response with only some detail fields.
    const { sl_income_basis, fuel_duty, ...partial } = assessed[0];
    context.fetch = async () => ({ json: async () => ({ data: [partial] }) });
    await vm.runInContext('fetchData()', context);
    assert.equal(selectorGroup.hidden, true);
    vm.runInContext('showModal(chartRow.age, "student-loan")', context);
    assert.deepEqual(modalBody.querySelectorAll('.modal-tab').map(t => t.dataset.modalTab),
        ['summary', 'tax', 'salary-sacrifice', 'rail-fare', 'unearned-income']);
});

test('an older PAYE response cannot overwrite the selected Self Assessment result', async () => {
    const selector = getElementById('plan2_self_assessment');
    context.paye = paye;
    vm.runInContext(`
        currentData = paye;
        renderChart = () => { globalThis.chartRow = getDisplayData()[0]; };
        showModal(paye[0].age, 'student-loan');
    `, context);
    const requests = [];
    context.window.location.pathname = '/';
    context.window.history = { replaceState: (_state, _title, url) => { context.shareUrl = url; } };
    context.fetch = (_url, options) => new Promise(resolve => {
        requests.push({
            inputs: JSON.parse(options.body),
            respond: data => resolve({ json: async () => ({ data }) }),
        });
    });
    const rendered = () => new Promise(setImmediate);

    const toggle = getElementById('real-terms-toggle');
    toggle.checked = false;
    toggle.dispatchEvent(new Event('change'));
    for (const useSelfAssessment of [true, false, true]) {
        selector.checked = useSelfAssessment;
        selector.dispatchEvent(new Event('change'));
    }
    assert.deepEqual(requests.map(request => request.inputs.plan2_self_assessment), [true, false, true]);
    requests[2].respond(assessed);
    await rendered();
    requests[0].respond(assessed);
    requests[1].respond(paye);
    await rendered();

    assert.equal(selector.checked, true);
    assert.match(context.shareUrl, /plan2_self_assessment=true/);
    assert.equal(context.chartRow.sl_income_basis, 'self_assessment');
    assert.equal(context.chartRow.sl_income, 33_350);
    const detail = getElementById('modal-student-loan-panel').innerHTML;
    assert.match(detail, /Assessed income \(Self Assessment\): £33,350/);
    assert.deepEqual(cells(detail, 'Annual repayment (9%)'), ['£357', '£357']);
    assert.equal(getElementById('plan2-self-assessment-control').hidden, false);
});

test('the indexed inputs are labelled in first-year amounts and the caps are nominal', () => {
    for (const name of ['Salary sacrifice', 'Dividends', 'Savings interest', 'Property income']) {
        assert.ok(page.includes(`${name} (2026–27)`), name);
    }
    assert.match(page, /Indexing begins in 2027–28/);
    assert.match(page, /combined nominal amount for that tax year exceeds £2,000/);
    assert.match(page, /£2,000 in 2026–27 grows above the nominal £2,000 limit by April 2029/);
});

test('the methodology distinguishes the model CPI and both earnings factors from published figures', () => {
    assert.match(page, /CPI model assumptions/);
    assert.match(page, /3\.18% from 2025 to 2026, 1\.93% from 2026 to 2027/);
    assert.match(page, /Illustrative starting salary/);
    assert.match(page, /£34,000 median among leading graduate employers/);
    assert.match(page, /age multiplier.*2\.2×.*separate 1% annual growth/);
});
