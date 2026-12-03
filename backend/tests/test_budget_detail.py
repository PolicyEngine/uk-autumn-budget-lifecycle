"""API regression tests for the Budget 2025 policy comparisons."""

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))
from main import ModelInputs, app, run_model


def rows_for(**inputs):
    response = TestClient(app).post("/calculate/v2", json=inputs)
    assert response.status_code == 200
    payload = response.json()
    assert payload["model_version"] == "v2"
    return {row["year"]: row for row in payload["data"]}


@pytest.mark.parametrize("debt, fixture_index", [(45_000, 0), (0, 1)])
def test_cached_main_page_receives_the_original_model_on_the_unversioned_route(debt, fixture_index):
    fixture = Path(__file__).resolve().parents[2] / "tests/fixtures/main_calculate.json"
    expected = json.loads(fixture.read_text())[fixture_index]
    response = TestClient(app).post("/calculate", json={
        "current_age": 22, "current_salary": 38_000,
        "life_expectancy": 23, "student_loan_debt": debt,
    })
    assert response.status_code == 200
    assert response.json() == expected


def test_cached_and_current_pages_receive_their_own_threshold_freeze_results():
    inputs = {"current_age": 22, "current_salary": 40_000}
    response = TestClient(app).post("/calculate", json=inputs)
    assert response.status_code == 200
    legacy = {row["year"]: row for row in response.json()["data"]}
    current = rows_for(**inputs)
    assert legacy[2028]["baseline_pa"] == 12_570
    assert legacy[2028]["impact_threshold_freeze"] == 0
    assert current[2028]["baseline_pa"] == 12_830
    assert current[2028]["impact_threshold_freeze"] == pytest.approx(-52)


def test_rail_saving_uses_unrounded_spending_even_without_income():
    row = rows_for(current_salary=0, rail_spending_per_year=2_000)[2026]
    rail = row["rail_fare"]
    assert row["gross_income"] == 0
    assert rail["reform_spending"] == pytest.approx(2_000 * 1.0431)
    assert rail["baseline_spending"] == pytest.approx(2_000 * 1.0431 * 1.0516)
    assert row["impact_rail_fare_freeze"] == pytest.approx(2_000 * 1.0431 * 0.0516)


def test_income_tax_impact_uses_the_api_band_amounts_before_rounding():
    earnings = 125_500.49
    row = rows_for(current_age=22, current_salary=earnings / (1.16 * 1.01**3))[2028]
    baseline = row["income_tax_bands"]["baseline"]
    reform = row["income_tax_bands"]["reform"]
    assert row["gross_income"] == pytest.approx(earnings)
    assert baseline["tax_free"] == pytest.approx(12_830 - (earnings - 100_000) * 0.5)
    assert reform["tax_free"] == 0
    for bands in (baseline, reform):
        assert sum(bands[key] for key in ("tax_free", "basic_band", "higher_band", "additional_band")) == pytest.approx(earnings)
    assert row["income_tax"] == reform["tax"]
    assert row["impact_threshold_freeze"] == pytest.approx(baseline["tax"] - reform["tax"])
    assert row["impact_threshold_freeze"] != round(row["impact_threshold_freeze"])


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
    assert rows[2028]["impact_threshold_freeze"] == pytest.approx(-52)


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
    assert rows[2026]["income_tax"] == pytest.approx(37_700 * 0.20 + (125_140 - 37_700) * 0.40)


def test_fuel_duty_uses_the_same_rates_and_amounts_for_impact_and_breakdown():
    rows = rows_for(petrol_spending_per_year=1_500)
    for year, reform_rate in ((2026, 0.5345), (2027, 0.5902), (2028, 0.6111)):
        row = rows[year]
        details = row["fuel_duty"]
        assert details["litres"] == pytest.approx(1_500 / 1.40)
        assert details["reform_rate"] == reform_rate
        for scenario in ("baseline", "reform"):
            assert details[f"{scenario}_duty"] == pytest.approx(details["litres"] * details[f"{scenario}_rate"])
        assert row["impact_fuel_duty_freeze"] == pytest.approx(details["baseline_duty"] - details["reform_duty"])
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
        assert row["impact_unearned_income_tax"] == pytest.approx(sum(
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
    assert rows[2029]["impact_salary_sacrifice_cap"] == pytest.approx(-excess * 0.17)
    zero = rows_for(current_age=22, current_salary=50_000, salary_sacrifice_per_year=0)[2029]
    assert all(value == 0 for value in zero["salary_sacrifice"].values())
    assert zero["impact_salary_sacrifice_cap"] == 0


def test_salary_sacrifice_charge_continues_after_2029():
    row = rows_for(current_age=22, current_salary=50_000, salary_sacrifice_per_year=4_000)[2030]
    excess = 4_000 * 1.0193 * 1.02**3 - 2_000
    assert row["salary_sacrifice"]["excess"] == pytest.approx(excess)
    assert row["impact_salary_sacrifice_cap"] == pytest.approx(-excess * 0.17)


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
    assert round(rows[2026]["impact_fuel_duty_freeze"]) == 361


def test_projected_fuel_baseline_weights_each_years_april_increase():
    rows = {row["year"]: row for row in run_model(ModelInputs(petrol_spending_per_year=7_500))}
    for year, jan_to_mar, days in ((2030, 90, 365), (2032, 91, 366)):
        row = rows[year]
        winter_rate = 0.6592 * 1.029 ** (year - 2030)
        april_rate = winter_rate * 1.029
        expected = (jan_to_mar * winter_rate + 275 * april_rate) / days
        reform_rate = 0.6290 * 1.029 ** (year - 2029)
        assert row["fuel_duty"]["baseline_rate"] == pytest.approx(expected)
        assert row["fuel_duty"]["reform_rate"] == pytest.approx(reform_rate)
        assert row["impact_fuel_duty_freeze"] == pytest.approx(7_500 / 1.40 * (expected - reform_rate))
    assert round(rows[2032]["impact_fuel_duty_freeze"]) == 149


def test_salary_sacrifice_nics_cross_the_upper_earnings_limit():
    row = rows_for(current_age=22, current_salary=38_000, salary_sacrifice_per_year=10_000)[2029]
    pension = row["salary_sacrifice"]
    assert row["employment_income"] == pytest.approx(38_000 * 1.22 * 1.01**4)
    assert pension["excess"] == pytest.approx(8_604.7972)
    assert round(pension["employee_nics"], 2) == 293.75
    assert round(pension["employer_nics"], 2) == 1_290.72
    assert row["impact_salary_sacrifice_cap"] == pytest.approx(-(pension["employee_nics"] + pension["employer_nics"]))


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
    assert row["impact_salary_sacrifice_cap"] == pytest.approx(-(employee + employer), abs=0.01)
