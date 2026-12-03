"""Source-derived tests for the domestic Plan 2 tax-year model."""

import pytest
import sys
from pathlib import Path

from fastapi.testclient import TestClient

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from main import (
    get_student_loan_interest_rate,
    get_student_loan_interest_thresholds,
    calculate_student_loan,
    app,
    ModelInputs,
    PLAN2_MARCH_RPI_FORECAST,
    STUDENT_LOAN_INTEREST_ADDITIONAL_RATE,
    run_model,
)


# SLC guidance: 4.3% from September 2024, 3.2% from September 2025.
RPI_2025 = (148 * 0.043 + 217 * 0.032) / 365
# These caps were below the 2023–24 RPI base for their full periods.
CAPPED_2023_INTEREST = (
    56 * 0.069 + 92 * 0.071 + 91 * 0.073 + 31 * 0.075 + 60 * 0.076 + 31 * 0.077 + 5 * 0.078
)
# In Apr–Aug 2024 the market caps were below RPI, so even low earners paid them.
CAPPED_2024_INTEREST = 56 * 0.078 + 61 * 0.079 + 31 * 0.080
LOW_RATE_2024 = (CAPPED_2024_INTEREST + 217 * 0.043) / 365
HIGH_RATE_2024 = (CAPPED_2024_INTEREST + 217 * 0.073) / 365


class TestInterestRateParameters:
    """Verify the interest rate threshold parameters are correct."""

    @pytest.mark.parametrize(
        "year,lower,upper",
        [
            (2020, 26_575, 47_835),  # DfE 2019 announcement, from April 2020
            (2021, 27_295, 49_130),  # DfE 2020 announcement, from April 2021
            (2022, 27_295, 49_130),  # S.I. 2022/301, regs. 3–4
            (2023, 27_295, 49_130),  # S.I. 2022/1335, regs. 26 and 65
            (2024, 27_295, 49_130),
            (2025, 28_470, 51_245),  # DfE terms and conditions, 2025–26
            (2026, 29_385, 52_885),  # DfE April 2026 threshold announcement
        ],
    )
    def test_announced_thresholds(self, year, lower, upper):
        assert get_student_loan_interest_thresholds(year) == (lower, upper)
        assert get_student_loan_interest_thresholds(year, is_reform=False) == (lower, upper)

    def test_additional_rate(self):
        """Maximum additional rate above RPI."""
        assert STUDENT_LOAN_INTEREST_ADDITIONAL_RATE == 0.03


class TestInterestRateBelowLowerThreshold:
    """Test interest rates for income below the lower threshold."""

    def test_zero_income_2025(self):
        """Zero income should get RPI-only interest rate."""
        expected_rpi = RPI_2025
        rate = get_student_loan_interest_rate(0, 2025)
        assert rate == pytest.approx(expected_rpi, abs=0.0001)

    def test_income_at_lower_threshold_2025(self):
        """Income exactly at lower threshold should get RPI-only rate."""
        expected_rpi = RPI_2025
        lower_threshold_2025, _ = get_student_loan_interest_thresholds(2025)

        rate = get_student_loan_interest_rate(lower_threshold_2025, 2025)
        assert rate == pytest.approx(expected_rpi, abs=0.0001)

    def test_low_income_2024(self):
        """Low income in 2024 receives RPI subject to the market caps."""
        expected_rpi = LOW_RATE_2024
        rate = get_student_loan_interest_rate(20_000, 2024)
        assert rate == pytest.approx(expected_rpi, abs=0.0001)


class TestInterestRateAboveUpperThreshold:
    """Test interest rates for income above the upper threshold."""

    def test_high_income_2025(self):
        """High income should get RPI + 3%."""
        expected_rpi = RPI_2025
        expected_rate = expected_rpi + 0.03

        rate = get_student_loan_interest_rate(80_000, 2025)
        assert rate == pytest.approx(expected_rate, abs=0.0001)

    def test_income_at_upper_threshold_2025(self):
        """Income exactly at upper threshold should get RPI + 3%."""
        expected_rpi = RPI_2025
        expected_rate = expected_rpi + 0.03

        _, upper_threshold_2025 = get_student_loan_interest_thresholds(2025)

        rate = get_student_loan_interest_rate(upper_threshold_2025, 2025)
        assert rate == pytest.approx(expected_rate, abs=0.0001)

    def test_very_high_income_2024(self):
        """High income receives RPI + 3 percentage points, subject to caps."""
        rate = get_student_loan_interest_rate(200_000, 2024)
        assert rate == pytest.approx(HIGH_RATE_2024)


class TestInterestRateTaper:
    """Test tapered interest rates between thresholds."""

    def test_midpoint_income_2024(self):
        """Income at midpoint should get RPI + 1.5% (half of 3%)."""
        lower, upper = get_student_loan_interest_thresholds(2024)
        midpoint = (lower + upper) / 2

        expected_rate = LOW_RATE_2024 + 0.015 * 217 / 365

        rate = get_student_loan_interest_rate(midpoint, 2024)
        assert rate == pytest.approx(expected_rate, abs=0.0001)

    def test_quarter_point_income_2024(self):
        """Income at quarter point should get RPI + 0.75% (quarter of 3%)."""
        lower, upper = get_student_loan_interest_thresholds(2024)
        quarter_point = lower + (upper - lower) * 0.25

        expected_rate = LOW_RATE_2024 + 0.0075 * 217 / 365

        rate = get_student_loan_interest_rate(quarter_point, 2024)
        assert rate == pytest.approx(expected_rate, abs=0.0001)

    def test_three_quarter_point_income_2024(self):
        """Income at 75% point should get RPI + 2.25% (three-quarters of 3%)."""
        lower, upper = get_student_loan_interest_thresholds(2024)
        three_quarter_point = lower + (upper - lower) * 0.75

        expected_rate = LOW_RATE_2024 + 0.0225 * 217 / 365

        rate = get_student_loan_interest_rate(three_quarter_point, 2024)
        assert rate == pytest.approx(expected_rate, abs=0.0001)


class TestThresholdUprating:
    """Test the Budget 2025 freeze and the return to RPI uprating."""

    @pytest.mark.parametrize(
        "year,baseline,april_rpi,september_rpi,days",
        [
            (2027, (30_590, 55_055), 0.041, 0.029, 366),
            (2028, (31_480, 56_655), 0.029, 0.027, 365),
            (2029, (32_330, 58_185), 0.027, 0.028, 365),
        ],
    )
    def test_budget_2025_freezes_both_thresholds(self, year, baseline, april_rpi, september_rpi, days):
        assert get_student_loan_interest_thresholds(year) == (29_385, 52_885)
        assert get_student_loan_interest_thresholds(year, is_reform=False) == baseline
        midpoint_income = (29_385 + 52_885) / 2
        expected = (148 * (april_rpi + 0.015) + (days - 148) * (september_rpi + 0.015)) / days
        assert get_student_loan_interest_rate(midpoint_income, year) == pytest.approx(expected)

    @pytest.mark.parametrize(
        "year,baseline,reform",
        [
            (2031, (34_205, 61_550), (31_090, 55_950)),
            (2032, (34_960, 62_905), (31_775, 57_185)),
            (2033, (35_730, 64_290), (32_475, 58_445)),
        ],
    )
    def test_dfe_projection_years(self, year, baseline, reform):
        assert get_student_loan_interest_thresholds(year, is_reform=False) == baseline
        assert get_student_loan_interest_thresholds(year) == reform

    def test_thresholds_uprated_2030(self, monkeypatch):
        # DfE equality impact assessment, table 4 and "Plan 2 impacts".
        assert get_student_loan_interest_thresholds(2030) == (30_210, 54_370)
        assert get_student_loan_interest_thresholds(2030, is_reform=False) == (33_240, 59_815)
        # Inject independent March forecasts. A different 2030 forecast catches
        # taking March 2030 for the April 2030 uprating.
        monkeypatch.setitem(PLAN2_MARCH_RPI_FORECAST, 2029, 283)
        monkeypatch.setitem(PLAN2_MARCH_RPI_FORECAST, 2030, 200)
        assert get_student_loan_interest_thresholds(2030) == (30_220, 54_385)
        assert get_student_loan_interest_thresholds(2031) == (30_825, 55_475)

        rate_2024 = get_student_loan_interest_rate(40_000, 2024)
        rate_2030 = get_student_loan_interest_rate(40_000, 2030)
        additional_2024 = rate_2024 - LOW_RATE_2024
        additional_2030 = rate_2030 - (148 * 0.0283 + 217 * 0.02) / 365
        # Allow for the earlier cap suppressing the taper for 148 days in 2024.
        assert additional_2030 < additional_2024 * 365 / 217


class TestStudentLoanWithIncomeContingentInterest:
    """Integration tests for student loan calculation with income-contingent rates."""

    def test_low_income_pays_less_interest(self):
        """Low income borrower should accrue less interest than high income."""
        initial_debt = 50_000
        year = 2025

        # Low income (below threshold) - gets RPI only
        low = calculate_student_loan(
            gross_income=20_000,
            remaining_debt=initial_debt,
            year=year,
            repayment_due_year=2025,
        )

        # High income - gets RPI + 3%
        high = calculate_student_loan(
            gross_income=80_000,
            remaining_debt=initial_debt,
            year=year,
            repayment_due_year=2025,
        )

        assert low.payment == 0
        assert high.payment == pytest.approx(4_637.70)
        assert low.interest_rate == pytest.approx(RPI_2025)
        assert high.interest_rate == pytest.approx(RPI_2025 + 0.03)
        assert low.interest == pytest.approx(50_000 * RPI_2025)
        assert high.interest == pytest.approx(45_362.30 * (RPI_2025 + 0.03))
        assert low.interest < high.interest
        assert low.balance == pytest.approx(50_000 + low.interest)
        assert high.balance == pytest.approx(45_362.30 + high.interest)

    def test_medium_income_tapered_rate(self):
        """Medium income should get tapered rate between thresholds."""
        lower, upper = get_student_loan_interest_thresholds(2025)

        # Income at midpoint of thresholds
        midpoint_income = (lower + upper) / 2

        rate = get_student_loan_interest_rate(midpoint_income, 2025)
        expected_rpi = RPI_2025
        expected_rate = expected_rpi + 0.015  # Half of 3%

        assert rate == pytest.approx(expected_rate, abs=0.0001)


class TestComparisonWithOldBehavior:
    """Tests comparing new income-contingent rates vs old fixed rate."""

    def test_old_fixed_rate_was_rpi_plus_3(self):
        """Document that old implementation used fixed RPI+3% for everyone."""
        # The old implementation did: min(rpi + 0.03, 0.071)
        # This was applied regardless of income
        old_rate = min(0.0416 + 0.03, 0.071)

        # New implementation gives different rates based on income
        low_income_rate = get_student_loan_interest_rate(20_000, 2025)
        high_income_rate = get_student_loan_interest_rate(80_000, 2025)

        # Low income should now get LESS than old rate (RPI only vs RPI+3%)
        assert low_income_rate < old_rate

        # The high earner receives the full 3 points on the announced base.
        assert low_income_rate < high_income_rate < old_rate
        assert high_income_rate == pytest.approx(RPI_2025 + 0.03)

    def test_benefit_for_low_income_borrowers(self):
        """Low income borrowers benefit from income-contingent rates."""
        # This is the policy intent: lower earners pay less interest
        rpi = RPI_2025
        low_rate = get_student_loan_interest_rate(20_000, 2025)
        high_rate = get_student_loan_interest_rate(80_000, 2025)

        # Low income gets RPI only
        assert low_rate == pytest.approx(rpi, abs=0.0001)

        # High income gets RPI + 3%
        assert high_rate == pytest.approx(rpi + 0.03, abs=0.0001)

        # Difference should be the full 3% additional rate
        assert (high_rate - low_rate) == pytest.approx(0.03, abs=0.0001)


@pytest.mark.parametrize(
    "year,low,high",
    [
        (2020, 148 * 0.024 + 217 * 0.026, 148 * 0.054 + 217 * 0.056),
        (2021, 148 * 0.026 + 217 * 0.015,
         86 * 0.056 + 62 * 0.053 + 30 * 0.042 + 92 * 0.041 + 59 * 0.044 + 36 * 0.045),
        (2022, 148 * 0.015 + 91 * 0.063 + 90 * 0.065 + 36 * 0.069,
         148 * 0.045 + 91 * 0.063 + 90 * 0.065 + 36 * 0.069),
        (2023, CAPPED_2023_INTEREST, CAPPED_2023_INTEREST),
        (2026, 148 * 0.032 + 217 * 0.041, 148 * 0.062 + 217 * 0.060),
        (2027, 148 * 0.041 + 218 * 0.029, 148 * 0.060 + 218 * 0.059),
    ],
)
def test_tax_year_rate_endpoints(year, low, high):
    # SLC historical caps, DfE August 2025/2026 announcements and S.I. 2026/743.
    days = 366 if year in (2023, 2027) else 365
    assert get_student_loan_interest_rate(0, year) == pytest.approx(low / days)
    assert get_student_loan_interest_rate(100_000, year) == pytest.approx(high / days)


def test_2026_total_cap_applies_inside_taper():
    # SLC's £45,000 example exceeds 6% on the September base, but not in April.
    april = 0.032 + 0.03 * (45_000 - 29_385) / (52_885 - 29_385)
    expected = (148 * april + 217 * 0.06) / 365
    assert get_student_loan_interest_rate(45_000, 2026) == pytest.approx(expected)


def calculate_api(**inputs):
    response = TestClient(app).post("/calculate/v2", json=inputs)
    assert response.status_code == 200
    return {row["year"]: row for row in response.json()["data"]}


def test_api_scenario_thresholds_payments_and_interest():
    salary = 40_000 / (1.10 * 1.01**2)
    row = calculate_api(current_age=22, current_salary=salary)[2027]
    assert row["gross_income"] == pytest.approx(40_000)
    base_rate = (148 * 0.041 + 218 * 0.029) / 366
    excess_2026 = salary * 1.05 * 1.01 - 29_385
    rate_2026 = (148 * 0.032 + 217 * 0.041) / 365 + 0.03 * excess_2026 / 23_500
    opening = (50_000 - excess_2026 * 0.09) * (1 + rate_2026)
    for scenario, lower, upper in (("baseline", 30_590, 55_055), ("reform", 29_385, 52_885)):
        payment = (40_000 - lower) * 0.09
        rate = base_rate + 0.03 * (40_000 - lower) / (upper - lower)
        interest = (opening - payment) * rate
        assert row[f"{scenario}_sl_threshold"] == lower
        assert row[f"{scenario}_sl_upper_threshold"] == upper
        assert row[f"{scenario}_sl_payment"] == round(payment)
        assert row[f"{scenario}_sl_interest_rate"] == pytest.approx(rate)
        assert row[f"{scenario}_sl_interest"] == round(interest)
        assert row[f"{scenario}_sl_debt"] == round(opening - payment + interest)
    assert row["impact_sl_threshold_freeze"] == pytest.approx(-108.45)


def test_api_no_repayment_below_2026_threshold():
    row = calculate_api(current_age=22, current_salary=28_350 / (1.05 * 1.01))[2026]
    assert row["gross_income"] == pytest.approx(28_350)
    assert row["baseline_sl_payment"] == row["reform_sl_payment"] == 0


def test_earnings_and_repayments_anchor_to_an_older_workers_entered_2025_salary():
    rows = {row["year"]: row for row in run_model(ModelInputs(current_age=50, current_salary=50_000))}
    for year, age, earnings in ((2026, 51, 50_500), (2027, 52, 51_005)):
        row = rows[year]
        assert row["age"] == age
        assert row["gross_income"] == pytest.approx(earnings)
        assert row["employment_income"] == pytest.approx(earnings)
        assert row["sl_income"] == pytest.approx(earnings)
        for scenario in ("baseline", "reform"):
            threshold = row[f"{scenario}_sl_threshold"]
            assert row["sl_cash_flows"][scenario]["payment"] == pytest.approx((earnings - threshold) * 0.09)


def test_earnings_keep_the_age_22_factor_before_age_22():
    rows = {row["year"]: row for row in run_model(ModelInputs(current_age=18, current_salary=50_000))}
    assert rows[2026]["employment_income"] == pytest.approx(50_500)
    assert rows[2028]["employment_income"] == pytest.approx(50_000 * 1.01**3)
    assert rows[2029]["employment_income"] == pytest.approx(50_000 * 1.01**4)
    assert rows[2030]["employment_income"] == pytest.approx(50_000 * 1.05 * 1.01**5)


def test_api_includes_final_repayment_in_impact():
    rows = calculate_api(current_age=22, current_salary=25_000, student_loan_debt=5_000)
    row = next(row for row in rows.values()
               if row["baseline_sl_debt"] == row["reform_sl_debt"] == 0)
    assert row["baseline_sl_payment"] > 0
    assert row["reform_sl_payment"] == 0
    assert row["impact_sl_threshold_freeze"] == row["sl_cash_flows"]["baseline"]["payment"]
    assert row["baseline_sl_interest"] == row["reform_sl_interest"] == 0


def test_api_reports_write_off_separately_from_interest():
    rows = calculate_api()
    # Default graduation is in 2017. The first repayment is due in April 2018.
    final_repayment = rows[2047]
    row = rows[2048]
    earnings = 40_000 * 2.20 / 1.50 * 1.01**22
    for scenario in ("baseline", "reform"):
        threshold, _ = get_student_loan_interest_thresholds(2047, is_reform=(scenario == "reform"))
        expected_payment = (earnings - threshold) * 0.09
        assert final_repayment["sl_cash_flows"][scenario]["payment"] == pytest.approx(expected_payment)
        assert final_repayment[f"{scenario}_sl_write_off"] == 0
        debt = final_repayment[f"{scenario}_sl_debt"]
        assert debt > 0
        assert row[f"{scenario}_sl_opening_debt"] == row[f"{scenario}_sl_write_off"] == debt
        assert row[f"{scenario}_sl_interest"] == row[f"{scenario}_sl_payment"] == row[f"{scenario}_sl_debt"] == 0
        assert row[f"{scenario}_sl_interest_rate"] is None


def test_api_waits_until_april_after_full_time_course_ends():
    rows = calculate_api(current_age=18, current_salary=50_000)
    # An 18-year-old in 2025 finishes in 2029 under the model's assumptions.
    assert rows[2026]["age"] == 19
    assert rows[2026]["gross_income"] > rows[2026]["reform_sl_threshold"]
    for year in range(2026, 2030):
        assert rows[year]["baseline_sl_payment"] == rows[year]["reform_sl_payment"] == 0
        assert rows[year]["sl_repayment_due_year"] == 2030

    rate = (148 * 0.062 + 217 * 0.06) / 365
    assert rows[2026]["baseline_sl_interest_rate"] == pytest.approx(rate)
    assert rows[2026]["reform_sl_interest_rate"] == pytest.approx(rate)
    assert rows[2026]["reform_sl_interest"] == round(50_000 * rate)

    high_earner = calculate_api(current_age=18, current_salary=100_000)
    assert high_earner[2029]["gross_income"] > high_earner[2029]["reform_sl_threshold"]
    assert high_earner[2029]["reform_sl_payment"] == 0
    assert high_earner[2030]["reform_sl_payment"] > 0


def test_api_uses_earliest_plan2_repayment_year_for_write_off():
    rows = calculate_api(current_age=40, current_salary=1)
    assert rows[2045]["reform_sl_debt"] > 0
    assert rows[2046]["sl_repayment_due_year"] == 2016
    assert rows[2046]["reform_sl_write_off"] == rows[2045]["reform_sl_debt"]
    assert rows[2046]["reform_sl_debt"] == 0


def test_2034_plan2_long_run():
    assert get_student_loan_interest_thresholds(2034) == (33_255, 59_850)
    assert get_student_loan_interest_thresholds(2034, is_reform=False) == (36_590, 65_835)
    assert get_student_loan_interest_rate(0, 2034) == pytest.approx(0.024)


def test_self_assessment_includes_all_qualifying_unearned_income_for_payment_and_interest():
    inputs = dict(
        current_age=22, current_salary=28_350 / (1.05 * 1.01),
        dividends_per_year=0, savings_interest_per_year=0, property_income_per_year=5_000,
    )
    paye = calculate_api(**inputs)
    assessed = calculate_api(**inputs, plan2_self_assessment=True)
    assert paye[2026]["sl_income_basis"] == "paye"
    assert paye[2026]["sl_income"] == pytest.approx(28_350)
    assert paye[2026]["reform_sl_payment"] == 0
    for year, bases, payments in (
        (2026, (0.032, 0.041, 217), (356, 356)),
        (2027, (0.041, 0.029, 218), (405, 513)),
    ):
        row = assessed[year]
        assert row["sl_income_basis"] == "self_assessment"
        income = (33_350 if year == 2026 else
                  inputs["current_salary"] * 1.10 * 1.01**2 + 5_000 * 1.0193)
        assert row["sl_income"] == pytest.approx(income)
        april, september, autumn_days = bases
        for scenario, payment in zip(("baseline", "reform"), payments):
            lower, upper = row[f"{scenario}_sl_threshold"], row[f"{scenario}_sl_upper_threshold"]
            surcharge = 0.03 * (income - lower) / (upper - lower)
            rate = (148 * (april + surcharge) + autumn_days * (september + surcharge)) / (148 + autumn_days)
            cash = row["sl_cash_flows"][scenario]
            assert cash["payment"] == payment
            assert row[f"{scenario}_sl_interest_rate"] == pytest.approx(rate)
            assert cash["interest"] == pytest.approx((cash["opening_debt"] - payment) * rate)


def test_self_assessment_excludes_unearned_income_at_the_combined_limit():
    inputs = dict(current_age=22, current_salary=28_350 / (1.05 * 1.01), dividends_per_year=500,
                  savings_interest_per_year=500, plan2_self_assessment=True)
    at_limit_rows = calculate_api(**inputs, property_income_per_year=1_000)
    at_limit = at_limit_rows[2026]
    above_limit = calculate_api(**inputs, property_income_per_year=1_001)[2026]
    assert at_limit["sl_income"] == pytest.approx(28_350)
    assert at_limit["reform_sl_payment"] == 0
    assert above_limit["sl_income"] == pytest.approx(30_351)
    assert above_limit["reform_sl_payment"] == 87

    # Exactly £2,000 in the 2026–27 input year is excluded. Indexing puts the
    # same combined income above the fixed nominal limit the following year.
    indexed = at_limit_rows[2027]
    wages = inputs["current_salary"] * 1.10 * 1.01**2
    assert indexed["sl_income"] == pytest.approx(wages + 2_000 * 1.0193)
    assert indexed["sl_cash_flows"]["baseline"]["payment"] == 130
    assert indexed["sl_cash_flows"]["reform"]["payment"] == 238


def test_self_assessment_repayment_does_not_exceed_fractional_opening_debt():
    loan = calculate_student_loan(33_350, 123.45, 2026, 2026, self_assessment=True)
    assert loan.payment == 123.45
    assert loan.balance == loan.interest == 0


def test_state_pension_enters_the_self_assessment_basis_only():
    inputs = dict(current_age=67, retirement_age=67, dividends_per_year=0,
                  savings_interest_per_year=0, property_income_per_year=0)
    paye = calculate_api(**inputs)[2026]
    assessed = calculate_api(**inputs, plan2_self_assessment=True)[2026]
    assert paye["sl_income"] == 0
    assert assessed["sl_income"] == pytest.approx(assessed["state_pension"], abs=0.5)
    assessed_with_property = calculate_api(**{**inputs, "property_income_per_year": 5_000},
                                          plan2_self_assessment=True)[2026]
    assert assessed_with_property["sl_income"] == pytest.approx(assessed["sl_income"] + 5_000)


def test_state_pension_projection_starts_at_the_published_2026_weekly_rate():
    rows = calculate_api(current_age=67, retirement_age=67, plan2_self_assessment=True,
                         dividends_per_year=0, savings_interest_per_year=0, property_income_per_year=0)
    for year, expected in ((2026, 12_547.60), (2027, 12_861.29), (2028, 13_375.7416)):
        assert rows[year]["state_pension"] == pytest.approx(expected)
        assert rows[year]["sl_income"] == pytest.approx(expected)


@pytest.mark.parametrize("calculate", [
    lambda: get_student_loan_interest_thresholds(2019),
    lambda: get_student_loan_interest_rate(30_000, 2019),
    lambda: get_student_loan_interest_rate(30_000, 2019, (25_725, 46_305)),
    lambda: calculate_student_loan(30_000, 0, 2019, 2016),
])
def test_plan2_helpers_reject_years_before_the_supported_schedule(calculate):
    with pytest.raises(ValueError, match="before 2020"):
        calculate()


def test_api_preserves_precision_through_the_balance_breakdown():
    rows = calculate_api()
    previous = rows[2027]["sl_cash_flows"]
    current = rows[2028]["sl_cash_flows"]
    for scenario, cash in current.items():
        assert cash["opening_debt"] == pytest.approx(previous[scenario]["closing_debt"])
        assert cash["closing_debt"] == pytest.approx(cash["opening_debt"] - cash["payment"] + cash["interest"])
    assert current["baseline"]["payment"] != round(current["baseline"]["payment"])
    assert current["reform"]["payment"] - current["baseline"]["payment"] == pytest.approx(188.55)
    assert rows[2028]["impact_sl_threshold_freeze"] == pytest.approx(-188.55)
