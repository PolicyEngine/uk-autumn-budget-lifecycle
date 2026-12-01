"""API regression tests for the Budget 2025 policy comparisons."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))
from main import app


def rows_for(**inputs):
    response = TestClient(app).post("/calculate", json=inputs)
    assert response.status_code == 200
    return {row["year"]: row for row in response.json()["data"]}


def test_income_tax_thresholds_move_in_the_first_unfrozen_years():
    rows = rows_for(current_age=22, current_salary=40_000)
    for scenario, first_year in (("baseline", 2028), ("reform", 2031)):
        before, first = rows[first_year - 1], rows[first_year]
        assert before[f"{scenario}_pa"] == 12_570
        assert before[f"{scenario}_basic_threshold"] == 50_270
        # A 2% projected CPI step with statutory rounding at each band.
        assert first[f"{scenario}_pa"] == 12_830
        assert first[f"{scenario}_basic_threshold"] == 12_830 + 38_500
        second = rows[first_year + 1]
        assert second[f"{scenario}_pa"] == 13_090
        assert second[f"{scenario}_basic_threshold"] == 13_090 + 39_300
    assert rows[2027]["impact_threshold_freeze"] == 0
    assert rows[2028]["impact_threshold_freeze"] == -52


def test_additional_rate_threshold_has_its_own_projection():
    rows = rows_for(current_age=22, current_salary=125_140 / (1.05 * 1.01))
    for row in rows.values():
        for scenario in ("baseline", "reform"):
            assert row[f"{scenario}_taper_threshold"] == 100_000
            assert row[f"{scenario}_additional_threshold"] == 100_000 + 2 * row[f"{scenario}_pa"]
    assert rows[2030]["reform_additional_threshold"] == 125_140
    assert rows[2028]["baseline_additional_threshold"] == 125_660
    assert rows[2031]["reform_additional_threshold"] == 125_660
    # The additional rate starts at £125,140 of taxable income even with no PA.
    assert rows[2026]["income_tax"] == round(37_700 * 0.20 + (125_140 - 37_700) * 0.40)


def test_fuel_duty_uses_the_same_rates_and_amounts_for_impact_and_breakdown():
    rows = rows_for(petrol_spending_per_year=1_500)
    for year, reform_rate in ((2026, 0.5345), (2027, 0.5902), (2028, 0.6111)):
        row = rows[year]
        details = row["fuel_duty"]
        assert details["litres"] == pytest.approx(1_500 / 1.40)
        assert details["reform_rate"] == reform_rate
        for scenario in ("baseline", "reform"):
            assert details[f"{scenario}_duty"] == pytest.approx(details["litres"] * details[f"{scenario}_rate"])
        assert row["impact_fuel_duty_freeze"] == round(details["baseline_duty"] - details["reform_duty"])
    assert rows[2027]["fuel_duty"]["baseline_rate"] == pytest.approx((90 * 0.6033 + 275 * 0.6226) / 365)


def test_unearned_income_tax_proxy_starts_on_each_income_types_policy_date():
    rows = rows_for(current_age=22, current_salary=30_000, dividends_per_year=2_000,
                    savings_interest_per_year=2_000, property_income_per_year=5_000)
    for year in (2026, 2027):
        row = rows[year]
        details = row["unearned_income_tax"]
        for key, source in details.items():
            multiplier = 1.05 if key == "dividends" or year == 2027 else 1
            assert source["reform_tax"] == pytest.approx(source["baseline_tax"] * multiplier)
        assert row["impact_unearned_income_tax"] == round(sum(
            source["baseline_tax"] - source["reform_tax"] for source in details.values()
        ))
    assert rows[2027]["unearned_income_tax"]["dividends"]["income"] == pytest.approx(2_000 * 1.0193)
    property_only = rows_for(dividends_per_year=0, savings_interest_per_year=0,
                             property_income_per_year=5_000)
    assert property_only[2026]["impact_unearned_income_tax"] == 0
    assert property_only[2026]["unearned_income_tax"]["property"]["taxable"] == 5_000


def test_salary_sacrifice_breakdown_uses_only_the_households_excess():
    rows = rows_for(current_age=22, current_salary=50_000, salary_sacrifice_per_year=4_000)
    assert rows[2028]["salary_sacrifice"]["excess"] == 0
    pension = rows[2029]["salary_sacrifice"]
    excess = 4_000 * 1.0193 * 1.02**2 - 2_000
    assert pension["excess"] == pytest.approx(excess)
    assert pension["employee_nics"] == pytest.approx(excess * 0.02)
    assert pension["employer_nics"] == pytest.approx(excess * 0.15)
    assert rows[2029]["impact_salary_sacrifice_cap"] == -round(excess * 0.17)
    zero = rows_for(current_age=22, current_salary=50_000, salary_sacrifice_per_year=0)[2029]
    assert all(value == 0 for value in zero["salary_sacrifice"].values())
    assert zero["impact_salary_sacrifice_cap"] == 0


def test_fuel_baseline_uses_calendar_days_in_common_and_leap_years():
    rows = rows_for(petrol_spending_per_year=10_000)
    for year, jan_to_mar, apr_to_dec, first_rate, second_rate in (
        (2026, 90, 275, 0.5295, 0.6033),
        (2027, 90, 275, 0.6033, 0.6226),
        (2028, 91, 275, 0.6226, 0.6406),
        (2029, 90, 275, 0.6406, 0.6592),
    ):
        expected = (jan_to_mar * first_rate + apr_to_dec * second_rate) / (jan_to_mar + apr_to_dec)
        assert rows[year]["fuel_duty"]["baseline_rate"] == pytest.approx(expected)
    assert rows[2026]["impact_fuel_duty_freeze"] == 361


def test_salary_sacrifice_nics_cross_the_upper_earnings_limit():
    row = rows_for(current_age=22, current_salary=38_000, salary_sacrifice_per_year=10_000)[2029]
    pension = row["salary_sacrifice"]
    assert row["employment_income"] == 48_242
    assert pension["excess"] == pytest.approx(8_604.7972)
    assert round(pension["employee_nics"], 2) == 293.75
    assert round(pension["employer_nics"], 2) == 1_290.72
    assert row["impact_salary_sacrifice_cap"] == -1_584


@pytest.mark.parametrize(
    "starting_salary, contribution, employee, employer",
    [
        (3_000, 3_000, 0, 0),
        (3_000, 4_000, 0, 157.58),
        (9_000, 4_000, 87.82, 336.29),
    ],
)
def test_salary_sacrifice_nics_respect_the_primary_and_secondary_thresholds(
    starting_salary, contribution, employee, employer,
):
    row = rows_for(current_age=22, current_salary=starting_salary, salary_sacrifice_per_year=contribution)[2029]
    pension = row["salary_sacrifice"]
    assert row["employment_income"] < 12_570
    assert pension["excess"] > 0
    assert round(pension["employee_nics"], 2) == employee
    assert round(pension["employer_nics"], 2) == employer
    assert row["impact_salary_sacrifice_cap"] == -round(employee + employer)
