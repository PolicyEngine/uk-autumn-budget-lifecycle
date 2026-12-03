"""FastAPI backend for lifetime tax model."""

from datetime import date
from math import ceil, floor
from typing import NamedTuple

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

if __package__:
    from .legacy_api import calculate as calculate_legacy
else:
    from legacy_api import calculate as calculate_legacy

app = FastAPI(title="Lifetime tax model")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Model assumptions for annual CPI changes, keyed by the starting year of
# each step (e.g. 3.18% from 2025 to 2026). They approximate near-term price
# growth, converging to 2%.
CPI_ASSUMPTIONS = {
    2024: 0.0233, 2025: 0.0318, 2026: 0.0193, 2027: 0.0200, 2028: 0.0200, 2029: 0.0200,
}
CPI_LONG_TERM = 0.0200

RPI_FORECASTS = {
    2024: 0.0331, 2025: 0.0416, 2026: 0.0308, 2027: 0.0300, 2028: 0.0283, 2029: 0.0283,
}
RPI_LONG_TERM = 0.0239

# Policy parameters
PERSONAL_ALLOWANCE = 12_570
BASIC_RATE_LIMIT = 37_700
BASIC_RATE_THRESHOLD = PERSONAL_ALLOWANCE + BASIC_RATE_LIMIT
HIGHER_RATE_THRESHOLD = 125_140
BASIC_RATE = 0.20
HIGHER_RATE = 0.40
ADDITIONAL_RATE = 0.45
PA_TAPER_THRESHOLD = 100_000
PA_TAPER_RATE = 0.50

# Annual Class 1 Category A parameters. Hold them fixed in the projection.
# https://www.gov.uk/guidance/rates-and-thresholds-for-employers-2026-to-2027
NI_PRIMARY_THRESHOLD = 12_570
NI_SECONDARY_THRESHOLD = 5_000
NI_UPPER_EARNINGS_LIMIT = 50_270
NI_MAIN_RATE = 0.08
NI_HIGHER_RATE = 0.02
EMPLOYER_NI_RATE = 0.15  # From April 2025

STUDENT_LOAN_RATE = 0.09
PLAN2_UNEARNED_INCOME_LIMIT = 2_000
STUDENT_LOAN_FORGIVENESS_YEARS = 30
STUDENT_LOAN_INTEREST_ADDITIONAL_RATE = 0.03

# Domestic Plan 2 (repayment/lower interest threshold, upper interest threshold).
# The key is the starting year of the tax year. Reg. 21AB links the lower
# interest threshold to repayment. S.I. 2026/1175 freezes both in the reform.
PLAN2_THRESHOLDS = {
    2020: (26_575, 47_835),  # From 6 April 2020 (DfE announcement)
    2021: (27_295, 49_130),  # From 6 April 2021 (DfE announcement)
    2022: (27_295, 49_130),  # From 6 April 2022 (S.I. 2022/301)
    2023: (27_295, 49_130),  # From 6 April 2023 (S.I. 2022/1335)
    2024: (27_295, 49_130),  # From 6 April 2024 (S.I. 2022/1335)
    2025: (28_470, 51_245),  # From 6 April 2025 (DfE terms)
    2026: (29_385, 52_885),  # From 6 April 2026 (DfE announcement)
}
PLAN2_FIRST_SUPPORTED_YEAR = min(PLAN2_THRESHOLDS)
PLAN2_LAST_FROZEN_YEAR = 2029

# Twelve-month RPI changes to March, in basis points. These are also the
# announced base rates from September of each outturn year.
# See the SLC Plan 2 guidance and its published RPI-at-March statistics.
# https://www.gov.uk/guidance/how-interest-is-calculated-plan-2
PLAN2_MARCH_RPI_OUTTURNS = {
    2019: 240, 2020: 260, 2021: 150, 2022: 900, 2023: 1350,
    2024: 430, 2025: 320, 2026: 410,
}
# One-decimal March RPI estimates implied by the DfE equality impact
# assessment's rounded threshold projections (March 2026 OBR EFO, table
# 1.7). They reproduce the lower thresholds in table 4 and both published
# upper threshold comparators.
# https://www.legislation.gov.uk/uksi/2026/1175/pdfs/uksiod_20261175_en_001.pdf
PLAN2_MARCH_RPI_FORECAST = {
    2027: 290, 2028: 270, 2029: 280, 2030: 290, 2031: 220, 2032: 220,
}
# Beyond the DfE projections, use OBR's long-run RPI assumption (Box 2.3).
# https://obr.uk/efo/economic-and-fiscal-outlook-october-2024/
PLAN2_MARCH_RPI_LONG_TERM = 240

# Total rate caps, with exclusive end dates. Historical market-rate caps
# come from SLC guidance. The 2026–27 cap is set by S.I. 2026/743, reg. 3.
PLAN2_INTEREST_CAPS = (
    (date(2021, 7, 1), date(2021, 9, 1), 0.053),
    (date(2021, 9, 1), date(2021, 10, 1), 0.042),
    (date(2021, 10, 1), date(2022, 1, 1), 0.041),
    (date(2022, 1, 1), date(2022, 3, 1), 0.044),
    (date(2022, 9, 1), date(2022, 12, 1), 0.063),
    (date(2022, 12, 1), date(2023, 3, 1), 0.065),
    (date(2023, 3, 1), date(2023, 6, 1), 0.069),
    (date(2023, 6, 1), date(2023, 9, 1), 0.071),
    (date(2023, 9, 1), date(2023, 12, 1), 0.073),
    (date(2023, 12, 1), date(2024, 1, 1), 0.075),
    (date(2024, 1, 1), date(2024, 3, 1), 0.076),
    (date(2024, 3, 1), date(2024, 4, 1), 0.077),
    (date(2024, 4, 1), date(2024, 6, 1), 0.078),
    (date(2024, 6, 1), date(2024, 8, 1), 0.079),
    (date(2024, 8, 1), date(2024, 9, 1), 0.080),
    (date(2026, 9, 1), date(2027, 9, 1), 0.060),
)

# Fuel duty rates (£ per litre), comparing the original Autumn Budget 2025
# schedule with a counterfactual. The 2025 order ran to 22 March 2026.
# The baseline approximates that expiry and the first RPI increase with one
# 1 April step. The projected April rates retain the model's RPI assumptions
# of 4.1% in 2026, 3.2% in 2027 and 2.9% thereafter.
# https://www.legislation.gov.uk/uksi/2025/228/article/2/made
# https://www.gov.uk/government/publications/budget-2025-overview-of-tax-legislation-and-rates-ootlar/annex-a-rates-and-allowances


def baseline_fuel_duty_average(year: int, winter_rate: float, april_rate: float) -> float:
    start = date(year, 1, 1)
    april = date(year, 4, 1)
    end = date(year + 1, 1, 1)
    return (winter_rate * (april - start).days + april_rate * (end - april).days) / (end - start).days


FUEL_DUTY_BASELINE_APRIL = {
    2025: 0.5295,  # 5p cut still in effect (same as reform)
    2026: 0.6033,
    2027: 0.6226,
    2028: 0.6406,
    2029: 0.6592,
}

# Original Autumn Budget 2025 schedule in Annex A above, averaged by calendar
# year with the model's projected RPI uprating from April 2027.
FUEL_DUTY_REFORM = {
    2025: 0.5295,  # 5p cut extended (same as baseline)
    2026: 0.5345,  # Calendar year avg with staggered increases
    2027: 0.5902,  # Calendar year avg transitioning to RPI uprating
    2028: 0.6111,  # RPI uprating from 2027
    2029: 0.6290,  # RPI uprating continues
}

# Long-term RPI growth rate for projecting beyond 2029
FUEL_DUTY_RPI_LONG_TERM = 0.029  # Model assumption

AVG_PETROL_PRICE_PER_LITRE = 1.40

SALARY_SACRIFICE_CAP = 2_000

DIVIDEND_ALLOWANCE = 500
SAVINGS_ALLOWANCE_BASIC = 1_000
SAVINGS_ALLOWANCE_HIGHER = 500

# Full new State Pension in 2026–27 at the published weekly rate, using 52
# weeks. Project the 2.5% triple lock minimum for 2027–28.
# https://www.gov.uk/new-state-pension/what-youll-get
STATE_PENSION_ANNUAL_2026 = 241.30 * 52
STATE_PENSION_ANNUAL = {
    2024: 11541.90,  # Earlier model estimate
    2025: 12016.75,  # Earlier model estimate
    2026: STATE_PENSION_ANNUAL_2026,
    2027: STATE_PENSION_ANNUAL_2026 * 1.025,
}
# Long-term triple lock growth rate
# OBR FSR 2024: triple lock averages 0.53pp above earnings growth historically
# OBR long-term assumptions: 2% productivity + 2% inflation = ~4% nominal earnings
# Triple lock = max(CPI, earnings, 2.5%) averages ~4.5% over long term
# Source: https://obr.uk/frs/fiscal-risks-and-sustainability-july-2025/
STATE_PENSION_LONG_TERM_GROWTH = 0.04  # Conservative estimate (CPI target + productivity)
STATE_PENSION_AGE = 67

# Universal Credit child element parameters
# Source: policyengine-uk parameters for 2025-26
# https://github.com/PolicyEngine/policyengine-uk/tree/main/policyengine_uk/parameters/gov/dwp/universal_credit/elements/child
#
# Note: UC benefit uprating is not automatic - it requires an annual decision by the
# Secretary of State. However, in practice UC amounts have been consistently uprated
# by CPI each year (September CPI, effective from April). We assume this continues.
UC_CHILD_ELEMENT_ANNUAL_2025 = 3513.72  # £292.81/month * 12
UC_CHILD_ELEMENT_MAX_AGE = 18  # Children up to age 18 (or 19 if in approved education)
UC_TWO_CHILD_LIMIT_END_YEAR = 2026  # Autumn Budget 2025 removes limit from April 2026
UC_TWO_CHILD_LIMIT = 2  # Number of children covered before limit kicks in

# UC standard allowance for single parent (most common UC claimant type with children)
# Source: policyengine-uk gov.dwp.universal_credit.allowances.standard
UC_STANDARD_ALLOWANCE_SINGLE_PARENT_2025 = 400.14 * 12  # £400.14/month = £4,801.68/year

# UC income tapering parameters
# Source: policyengine-uk parameters for 2025-26
# https://github.com/PolicyEngine/policyengine-uk/tree/main/policyengine_uk/parameters/gov/dwp/universal_credit/means_test
#
# UC is reduced by the taper rate for every £1 of net earnings above the work allowance.
# If earnings are high enough, UC can be tapered to zero.
UC_TAPER_RATE = 0.55  # 55% taper on net earnings above work allowance
UC_WORK_ALLOWANCE_WITH_HOUSING_2025 = 404 * 12  # £404/month = £4,848/year
UC_WORK_ALLOWANCE_NO_HOUSING_2025 = 673 * 12  # £673/month = £8,076/year


def calculate_uc_child_element_impact(
    num_children: int,
    children_ages: list[int],
    year: int,
    net_earnings: float = 0.0,
    has_housing_element: bool = True,
) -> float:
    """Calculate the impact of removing the two-child limit on UC child element.

    The Autumn Budget 2025 abolishes the two-child limit from April 2026.
    This function calculates how much additional UC child element a family gains,
    accounting for UC income tapering.

    UC is means-tested: benefits are reduced by 55% for each £1 of net earnings
    above the work allowance. If income is high enough, UC can taper to zero.

    IMPORTANT: The taper applies to TOTAL UC, not just the child element.
    The impact of removing the 2-child limit remains the full child element amount
    UNTIL total UC with the limit would be zero. Only then does the impact decrease.

    Args:
        num_children: Total number of children in household
        children_ages: List of ages for each child
        year: Tax year (e.g., 2025 for 2025-26)
        net_earnings: Annual net earnings (after tax/NI) for UC taper calculation
        has_housing_element: Whether household receives UC housing element (affects work allowance)

    Returns:
        Annual impact in £ (positive = benefit from limit removal)
        Returns 0 for families with 2 or fewer eligible children
        Returns reduced amount only if UC with limit is fully tapered to zero
    """
    if num_children == 0 or len(children_ages) == 0:
        return 0.0

    # Filter to eligible children (under 19)
    # UC rules: children under 16, or under 20 if in approved education
    # Simplified: we use age < 19 as the cutoff
    eligible_children = sum(1 for age in children_ages if age < UC_CHILD_ELEMENT_MAX_AGE + 1)

    # No impact if 2 or fewer eligible children
    if eligible_children <= UC_TWO_CHILD_LIMIT:
        return 0.0

    # Get the uprated values for the target year
    # UC benefits and thresholds are uprated by CPI each April
    if year <= 2025:
        child_element = UC_CHILD_ELEMENT_ANNUAL_2025
        standard_allowance = UC_STANDARD_ALLOWANCE_SINGLE_PARENT_2025
        work_allowance = UC_WORK_ALLOWANCE_WITH_HOUSING_2025 if has_housing_element else UC_WORK_ALLOWANCE_NO_HOUSING_2025
    else:
        # Apply CPI uprating from 2025 to target year
        cpi_factor = get_cumulative_inflation(2025, year, use_rpi=False)
        child_element = UC_CHILD_ELEMENT_ANNUAL_2025 * cpi_factor
        standard_allowance = UC_STANDARD_ALLOWANCE_SINGLE_PARENT_2025 * cpi_factor
        base_allowance = UC_WORK_ALLOWANCE_WITH_HOUSING_2025 if has_housing_element else UC_WORK_ALLOWANCE_NO_HOUSING_2025
        work_allowance = base_allowance * cpi_factor

    # Calculate maximum UC amounts WITH and WITHOUT the 2-child limit
    # Max UC = standard allowance + (num_eligible_children * child_element)
    # With limit: only first 2 children get child element
    # Without limit: all children get child element
    children_with_limit = min(eligible_children, UC_TWO_CHILD_LIMIT)
    max_uc_with_limit = standard_allowance + (children_with_limit * child_element)
    max_uc_without_limit = standard_allowance + (eligible_children * child_element)

    # Calculate income reduction (taper)
    # UC is reduced by 55p for every £1 of net earnings above the work allowance
    if net_earnings > work_allowance:
        income_reduction = (net_earnings - work_allowance) * UC_TAPER_RATE
    else:
        income_reduction = 0.0

    # Calculate actual UC received after taper
    actual_uc_with_limit = max(0.0, max_uc_with_limit - income_reduction)
    actual_uc_without_limit = max(0.0, max_uc_without_limit - income_reduction)

    # Impact = difference in UC received
    # This equals the full child element impact UNTIL UC with limit is fully tapered
    return actual_uc_without_limit - actual_uc_with_limit


# Stylised earnings multipliers by age, separate from annual earnings growth.
EARNINGS_GROWTH_BY_AGE = {
    22: 1.00, 23: 1.05, 24: 1.10, 25: 1.16, 26: 1.22, 27: 1.28, 28: 1.35,
    29: 1.42, 30: 1.50, 31: 1.55, 32: 1.60, 33: 1.65, 34: 1.70, 35: 1.75,
    36: 1.80, 37: 1.84, 38: 1.88, 39: 1.92, 40: 1.96, 41: 2.00, 42: 2.03,
    43: 2.06, 44: 2.09, 45: 2.12, 46: 2.14, 47: 2.16, 48: 2.18, 49: 2.19,
    50: 2.20,
}


def earnings_age_multiplier(age: int) -> float:
    # Hold the endpoint factors outside the age profile's range.
    youngest_age = min(EARNINGS_GROWTH_BY_AGE)
    oldest_age = max(EARNINGS_GROWTH_BY_AGE)
    return EARNINGS_GROWTH_BY_AGE[min(max(age, youngest_age), oldest_age)]


class ModelInputs(BaseModel):
    current_age: int = 30
    current_salary: float = 40_000  # 2025 values
    retirement_age: int = 67
    life_expectancy: int = 85
    student_loan_debt: float = 50_000
    plan2_self_assessment: bool = Field(
        default=False,
        description=(
            "Use annual Self Assessment income for Plan 2. Assumes the entered property "
            "income, dividends and interest are within scope. Their full total is included "
            "if it exceeds £2,000. The Self Assessment repayment rounds down to whole pounds "
            "before any outstanding-balance cap. The default uses PAYE employment earnings only."
        ),
    )
    # The contribution is a nominal amount for 2026–27.
    salary_sacrifice_per_year: float = 5_000
    rail_spending_per_year: float = 2_000  # 2024 fare base
    # Annual investment income is also entered in nominal 2026–27 pounds.
    dividends_per_year: float = 2_000
    savings_interest_per_year: float = 1_500
    property_income_per_year: float = 3_000
    petrol_spending_per_year: float = 1_500  # Fixed spending at the model price
    additional_income_growth_rate: float = 0.01
    # Children ages in 2025 (for two-child limit impact calculation)
    children_ages: list[int] = []


def get_cpi(year: int) -> float:
    return CPI_ASSUMPTIONS.get(year, CPI_LONG_TERM)


def get_rpi(year: int) -> float:
    return RPI_FORECASTS.get(year, RPI_LONG_TERM)


def get_cumulative_inflation(base_year: int, target_year: int, use_rpi: bool = False) -> float:
    factor = 1.0
    for y in range(base_year, target_year):
        rate = get_rpi(y) if use_rpi else get_cpi(y)
        factor *= (1 + rate)
    return factor


def get_state_pension(year: int) -> float:
    """Get the annual full new State Pension, projecting 4% growth from 2028–29."""
    if year in STATE_PENSION_ANNUAL:
        return STATE_PENSION_ANNUAL[year]

    last_year = max(STATE_PENSION_ANNUAL)
    return STATE_PENSION_ANNUAL[last_year] * (1 + STATE_PENSION_LONG_TERM_GROWTH) ** max(0, year - last_year)


def calculate_income_tax(gross_income: float) -> float:
    return income_tax_breakdown(
        gross_income, PERSONAL_ALLOWANCE, BASIC_RATE_LIMIT, HIGHER_RATE_THRESHOLD,
    )["tax"]


def income_tax_breakdown(
    gross_income: float, pa: int, basic_limit: int, additional_threshold: int,
) -> dict[str, float]:
    reduction = max(0, gross_income - PA_TAPER_THRESHOLD) * PA_TAPER_RATE
    effective_pa = max(0, pa - reduction)
    tax_free = min(max(0, gross_income), effective_pa)
    taxable = max(0, gross_income - tax_free)
    basic_band = min(taxable, basic_limit)
    higher_band = min(taxable - basic_band, additional_threshold - basic_limit)
    additional_band = taxable - basic_band - higher_band
    return {
        "effective_pa": effective_pa,
        "tax_free": tax_free,
        "basic_band": basic_band,
        "higher_band": higher_band,
        "additional_band": additional_band,
        "tax": basic_band * BASIC_RATE + higher_band * HIGHER_RATE + additional_band * ADDITIONAL_RATE,
    }


def calculate_ni(gross_income: float) -> float:
    if gross_income <= NI_PRIMARY_THRESHOLD:
        return 0
    ni = 0
    if gross_income > NI_PRIMARY_THRESHOLD:
        main_band = min(gross_income - NI_PRIMARY_THRESHOLD, NI_UPPER_EARNINGS_LIMIT - NI_PRIMARY_THRESHOLD)
        ni += main_band * NI_MAIN_RATE
    if gross_income > NI_UPPER_EARNINGS_LIMIT:
        ni += (gross_income - NI_UPPER_EARNINGS_LIMIT) * NI_HIGHER_RATE
    return ni


def get_plan2_march_rpi(year: int) -> int:
    if year in PLAN2_MARCH_RPI_OUTTURNS:
        return PLAN2_MARCH_RPI_OUTTURNS[year]
    return PLAN2_MARCH_RPI_FORECAST.get(year, PLAN2_MARCH_RPI_LONG_TERM)


def get_student_loan_interest_thresholds(year: int, *, is_reform: bool = True) -> tuple[int, int]:
    """Get the repayment/lower and upper interest thresholds for a Plan 2 tax year.

    Both thresholds rise annually with March RPI except during statutory freezes.
    The reform freezes the 2026–27 thresholds until 5 April 2030.
    """
    if year < PLAN2_FIRST_SUPPORTED_YEAR:
        raise ValueError(f"Plan 2 tax years before {PLAN2_FIRST_SUPPORTED_YEAR} are unsupported")
    last_year = max(PLAN2_THRESHOLDS)
    lower, upper = PLAN2_THRESHOLDS[min(year, last_year)]
    # SI 2026/1175 suspends uprating through the tax year ending 5 April 2030.
    anchor_year = PLAN2_LAST_FROZEN_YEAR if is_reform else last_year
    for tax_year in range(anchor_year + 1, year + 1):
        # Reg. 8B uses the March before the previous tax year began.
        factor = 10_000 + get_plan2_march_rpi(tax_year - 1)
        # Reg. 21AA and Schedule 1A round up to £5 at every step.
        # Integer arithmetic preserves exact multiples of £5.
        lower = 5 * ((lower * factor + 49_999) // 50_000)
        upper = 5 * ((upper * factor + 49_999) // 50_000)
    return lower, upper


def get_student_loan_interest_rate(
    gross_income: float, year: int, thresholds: tuple[int, int] | None = None,
    *, before_repayment_due: bool = False,
) -> float:
    """Day-weight the applicable capped rates over the Plan 2 tax year."""
    if year < PLAN2_FIRST_SUPPORTED_YEAR:
        raise ValueError(f"Plan 2 tax years before {PLAN2_FIRST_SUPPORTED_YEAR} are unsupported")
    lower, upper = thresholds if thresholds is not None else get_student_loan_interest_thresholds(year)
    taper = min(1.0, max(0.0, (gross_income - lower) / (upper - lower)))
    if before_repayment_due:
        taper = 1.0  # Regulation 21A(2)(a)
    surcharge = STUDENT_LOAN_INTEREST_ADDITIONAL_RATE * taper

    april, september, next_april = date(year, 4, 6), date(year, 9, 1), date(year + 1, 4, 6)
    total = 0.0
    for start, end, march_year in ((april, september, year - 1), (september, next_april, year)):
        rate = get_plan2_march_rpi(march_year) / 10_000 + surcharge
        total += (end - start).days * rate
        for cap_start, cap_end, cap in PLAN2_INTEREST_CAPS:
            overlap = (min(end, cap_end) - max(start, cap_start)).days
            if overlap > 0:
                total -= overlap * max(0.0, rate - cap)
    return total / (next_april - april).days


class StudentLoanYear(NamedTuple):
    payment: float
    balance: float
    interest_rate: float | None = None
    interest: float = 0
    write_off: float = 0


def calculate_student_loan(
    gross_income: float, remaining_debt: float, year: int, repayment_due_year: int,
    thresholds: tuple[int, int] | None = None, *, self_assessment: bool = False,
) -> StudentLoanYear:
    """Apply annual repayment, interest and any write-off to an opening balance."""
    if year < PLAN2_FIRST_SUPPORTED_YEAR:
        raise ValueError(f"Plan 2 tax years before {PLAN2_FIRST_SUPPORTED_YEAR} are unsupported")
    if remaining_debt <= 0:
        return StudentLoanYear(0, 0)
    if year >= repayment_due_year + STUDENT_LOAN_FORGIVENESS_YEARS:
        return StudentLoanYear(0, 0, write_off=remaining_debt)

    if thresholds is None:
        thresholds = get_student_loan_interest_thresholds(year)
    lower, _ = thresholds
    before_repayment_due = year < repayment_due_year
    payment = 0
    if not before_repayment_due:
        scheduled_payment = max(0, gross_income - lower) * STUDENT_LOAN_RATE
        if self_assessment:
            scheduled_payment = floor(scheduled_payment)
        payment = min(scheduled_payment, remaining_debt)
    interest_rate = get_student_loan_interest_rate(
        gross_income, year, thresholds, before_repayment_due=before_repayment_due,
    )
    # Approximate the full year's repayments as a deduction before interest.
    principal = remaining_debt - payment
    interest = principal * interest_rate
    return StudentLoanYear(payment, principal + interest, interest_rate, interest)


def baseline_fuel_april_rate(year: int) -> float:
    last_year = max(FUEL_DUTY_BASELINE_APRIL)
    anchor_year = min(year, last_year)
    return FUEL_DUTY_BASELINE_APRIL[anchor_year] * (1 + FUEL_DUTY_RPI_LONG_TERM) ** (year - anchor_year)


def get_fuel_duty_rate(year: int, is_reform: bool) -> float:
    """Get fuel duty rate for a given year.

    Args:
        year: Calendar year
        is_reform: True for Autumn Budget reform rates, False for baseline

    Returns:
        Fuel duty rate in £ per litre
    """
    if is_reform:
        if year in FUEL_DUTY_REFORM:
            return FUEL_DUTY_REFORM[year]
        # The reform schedule is supplied as annual averages.
        last_year = max(FUEL_DUTY_REFORM)
        return FUEL_DUTY_REFORM[last_year] * (1 + FUEL_DUTY_RPI_LONG_TERM) ** (year - last_year)

    if year <= 2025:
        return FUEL_DUTY_BASELINE_APRIL[2025]
    return baseline_fuel_duty_average(year, baseline_fuel_april_rate(year - 1), baseline_fuel_april_rate(year))


def fuel_duty_breakdown(petrol_spending: float, year: int) -> dict:
    """Calculate the Budget 2025 fuel duty comparison at fixed annual consumption."""
    litres = petrol_spending / AVG_PETROL_PRICE_PER_LITRE
    baseline_rate = get_fuel_duty_rate(year, is_reform=False)
    reform_rate = get_fuel_duty_rate(year, is_reform=True)
    return {
        "spending": petrol_spending,
        "litres": litres,
        "price_per_litre": AVG_PETROL_PRICE_PER_LITRE,
        "baseline_rate": baseline_rate,
        "reform_rate": reform_rate,
        "baseline_duty": litres * baseline_rate,
        "reform_duty": litres * reform_rate,
    }


def calculate_fuel_duty_impact(petrol_spending: float, year: int) -> float:
    if year < 2026:
        return 0
    duty = fuel_duty_breakdown(petrol_spending, year)
    return duty["baseline_duty"] - duty["reform_duty"]


def calculate_rail_impact(rail_spending_base: float, current_year: int, base_year: int = 2024) -> float:
    """Calculate savings from rail fare freeze in 2026.

    Rail fares normally increase by RPI + 1% annually.
    The 2026 freeze means fares stay at 2025 levels for one year.
    After 2026, fares resume normal increases but from the lower frozen base.

    Args:
        rail_spending_base: Annual rail spending in base_year prices
        current_year: Year to calculate for
        base_year: Year the spending input is denominated in

    Returns:
        Savings (positive = benefit) from the freeze policy
    """
    if current_year < 2026:
        return 0

    rail_fare = rail_fare_breakdown(rail_spending_base, current_year, base_year)
    return rail_fare["baseline_spending"] - rail_fare["reform_spending"]


def rail_fare_breakdown(rail_spending_base: float, current_year: int, base_year: int = 2024) -> dict[str, float]:
    baseline_index = reform_index = 1.0
    for year in range(base_year, current_year):
        uprating = 1 + get_rpi(year) + 0.01
        baseline_index *= uprating
        if year != 2025:  # In 2026 reform fares stay at 2025 levels.
            reform_index *= uprating
    return {
        "base_spending": rail_spending_base,
        "baseline_index": baseline_index,
        "reform_index": reform_index,
        "baseline_spending": rail_spending_base * baseline_index,
        "reform_spending": rail_spending_base * reform_index,
    }


def salary_sacrifice_breakdown(
    salary_sacrifice: float, gross_income: float, *, policy_active: bool
) -> dict:
    """Split additional NICs on contributions above the nominal relief limit."""
    excess = max(0, salary_sacrifice - SALARY_SACRIFICE_CAP) if policy_active else 0
    pay_with_excess = gross_income + excess
    employee_nics_before = calculate_ni(gross_income)
    employee_nics_after = calculate_ni(pay_with_excess)
    employer_nics_before = max(0, gross_income - NI_SECONDARY_THRESHOLD) * EMPLOYER_NI_RATE
    employer_nics_after = max(0, pay_with_excess - NI_SECONDARY_THRESHOLD) * EMPLOYER_NI_RATE
    return {
        "contribution": salary_sacrifice,
        "excess": excess,
        "employee_nics": employee_nics_after - employee_nics_before,
        "employer_nics": employer_nics_after - employer_nics_before,
    }


def calculate_salary_sacrifice_impact(salary_sacrifice: float, gross_income: float) -> float:
    costs = salary_sacrifice_breakdown(salary_sacrifice, gross_income, policy_active=True)
    return costs["employee_nics"] + costs["employer_nics"]


def unearned_income_tax_breakdown(
    dividends: float, savings_interest: float, property_income: float,
    gross_income: float, year: int,
) -> dict:
    """Allocate the model's fixed allowances and apply its 5% proxy on policy dates."""
    remaining_pa = max(0, PERSONAL_ALLOWANCE - gross_income)
    higher_rate = gross_income + dividends + savings_interest + property_income > BASIC_RATE_THRESHOLD
    savings_allowance = SAVINGS_ALLOWANCE_HIGHER if higher_rate else SAVINGS_ALLOWANCE_BASIC
    dividend_rate = 0.3375 if higher_rate else 0.0875
    savings_rate = HIGHER_RATE if higher_rate else BASIC_RATE

    # Keep the model's existing order for using remaining personal allowance.
    savings_after_pa = max(0, savings_interest - remaining_pa)
    pa_after_savings = max(0, remaining_pa - savings_interest)
    dividends_after_pa = max(0, dividends - pa_after_savings)
    property_after_pa = max(0, property_income - max(0, pa_after_savings - dividends))

    details = {}
    for name, income, taxable, rate, first_year in (
        ("dividends", dividends, max(0, dividends_after_pa - DIVIDEND_ALLOWANCE), dividend_rate, 2026),
        ("savings", savings_interest, max(0, savings_after_pa - savings_allowance), savings_rate, 2027),
        ("property", property_income, property_after_pa, savings_rate, 2027),
    ):
        tax = taxable * rate
        details[name] = {
            "income": income,
            "taxable": taxable,
            "baseline_tax": tax,
            "reform_tax": tax * 1.05 if year >= first_year else tax,
        }
    return details


def calculate_unearned_income_tax(dividends: float, savings_interest: float, property_income: float,
                                  gross_income: float, increased_tax: bool = False) -> float:
    year = 2027 if increased_tax else 2025
    details = unearned_income_tax_breakdown(dividends, savings_interest, property_income, gross_income, year)
    return sum(source["reform_tax"] for source in details.values())


def calculate_scenario(
    gross_income: float,
    current_year: int,
    repayment_due_year: int,
    remaining_debt: float,
    *,
    is_reform: bool,
    plan2_income: float | None = None,
    plan2_self_assessment: bool = False,
) -> dict:
    """Calculate all tax/benefit values for a single policy scenario.

    Args:
        gross_income: Annual gross income
        current_year: Calendar year and starting year of the Plan 2 tax year
        repayment_due_year: Tax year when the borrower first becomes liable to repay
        remaining_debt: Student loan debt at start of year
        is_reform: Whether to apply the Autumn Budget reforms
        plan2_income: Annual income assessed for Plan 2, if different from gross income
        plan2_self_assessment: Apply whole-pound repayment rounding for Self Assessment

    Returns:
        Dict with all calculated values for this scenario
    """
    # Use the model's CPI series as a proxy for prior September CPI. Apply
    # the statutory £10 (allowance) and £100 (basic-rate limit) rounding.
    last_frozen_year = 2030 if is_reform else 2027
    pa = PERSONAL_ALLOWANCE
    basic_limit = BASIC_RATE_LIMIT
    for prior_year in range(last_frozen_year, current_year):
        pct = round(get_cpi(prior_year) * 10_000)
        if pct > 0:
            pa = 10 * ceil(pa * (10_000 + pct) / 100_000)
            basic_limit = 100 * ceil(basic_limit * (10_000 + pct) / 1_000_000)
    basic_threshold = pa + basic_limit
    # The £100,000 taper took effect in 2010–11 and is held fixed in the model.
    taper_threshold = PA_TAPER_THRESHOLD
    # ITA 2007 s.10(5A): the higher rate limit is the point at which the
    # allowance is fully tapered away. Only the allowance component is indexed.
    additional_threshold = taper_threshold + 2 * pa

    tax = income_tax_breakdown(gross_income, pa, basic_limit, additional_threshold)

    thresholds = get_student_loan_interest_thresholds(current_year, is_reform=is_reform)
    loan = calculate_student_loan(
        gross_income if plan2_income is None else plan2_income,
        remaining_debt, current_year, repayment_due_year, thresholds,
        self_assessment=plan2_self_assessment,
    )

    return {
        "pa": pa,
        "basic_threshold": basic_threshold,
        "taper_threshold": taper_threshold,
        "additional_threshold": additional_threshold,
        "effective_pa": tax["effective_pa"],
        "income_tax": tax["tax"],
        "income_tax_bands": tax,
        "sl_threshold": thresholds[0],
        "sl_upper_threshold": thresholds[1],
        "sl_payment": loan.payment,
        "sl_opening_debt": max(0, remaining_debt),
        "sl_debt": loan.balance,
        "sl_interest_rate": loan.interest_rate,
        "sl_interest": loan.interest,
        "sl_write_off": loan.write_off,
    }


def run_model(inputs: ModelInputs) -> list[dict]:
    input_year = 2025  # Reference year for the entered age, salary and children's ages.
    current_age = inputs.current_age
    current_age_multiplier = earnings_age_multiplier(current_age)

    # Derive graduation year from current age (assume graduated at 22)
    graduation_age = 22
    graduation_year = input_year - (current_age - graduation_age)
    # Reg. 15: 6 April after full-time study ends. Plan 2 repayment began in 2016.
    repayment_due_year = max(2016, graduation_year + 1)

    # Simulation runs from 2026 onwards (when Autumn Budget policies take effect)
    base_year = 2026
    # End year is when person reaches life expectancy
    end_year = input_year + (inputs.life_expectancy - current_age)
    results = []

    # Track two separate debt paths: baseline (Pre-AB) and reform (Post-AB)
    baseline_debt = inputs.student_loan_debt
    reform_debt = inputs.student_loan_debt

    for current_year in range(base_year, end_year + 1):
        years_from_input = current_year - input_year
        age = current_age + years_from_input

        if age < current_age or age > inputs.life_expectancy:
            continue

        is_retired = age > inputs.retirement_age

        # Calculate gross income (employment income + state pension if retired)
        if is_retired:
            employment_income = 0
            state_pension = get_state_pension(current_year)
            gross_income = state_pension
        else:
            age_adjustment = earnings_age_multiplier(age) / current_age_multiplier
            additional_growth = (1 + inputs.additional_income_growth_rate) ** years_from_input
            employment_income = inputs.current_salary * age_adjustment * additional_growth
            state_pension = 0
            gross_income = employment_income

        # Uprate nominal 2026–27 inputs from 2027–28 onward using the model CPI path.
        indexed_input_factor = get_cumulative_inflation(base_year, current_year)
        dividends = inputs.dividends_per_year * indexed_input_factor
        savings_interest = inputs.savings_interest_per_year * indexed_input_factor
        property_income = inputs.property_income_per_year * indexed_input_factor

        plan2_income = employment_income
        if inputs.plan2_self_assessment:
            # Regulations 29(4)(c) and 21A(11): compare this tax year's combined
            # nominal income to the fixed limit before including all of it.
            plan2_income += state_pension
            unearned_income = dividends + savings_interest + property_income
            if unearned_income > PLAN2_UNEARNED_INCOME_LIMIT:
                plan2_income += unearned_income

        baseline = calculate_scenario(
            gross_income, current_year, repayment_due_year, baseline_debt,
            is_reform=False, plan2_income=plan2_income,
            plan2_self_assessment=inputs.plan2_self_assessment,
        )
        reform = calculate_scenario(
            gross_income, current_year, repayment_due_year, reform_debt,
            is_reform=True, plan2_income=plan2_income,
            plan2_self_assessment=inputs.plan2_self_assessment,
        )

        baseline_debt = baseline["sl_debt"]
        reform_debt = reform["sl_debt"]
        ni = calculate_ni(gross_income)

        unearned_breakdown = unearned_income_tax_breakdown(
            dividends, savings_interest, property_income, gross_income, current_year,
        )
        unearned_tax = sum(source["baseline_tax"] for source in unearned_breakdown.values())
        unearned_tax_increased = sum(source["reform_tax"] for source in unearned_breakdown.values())

        # Net income uses reform values (what actually happens post-AB)
        baseline_net = (gross_income - reform["income_tax"] - ni - reform["sl_payment"] - unearned_tax
                       - inputs.rail_spending_per_year - inputs.petrol_spending_per_year)

        # Calculate policy impacts
        rail_fare = rail_fare_breakdown(inputs.rail_spending_per_year, current_year)
        impact_rail_freeze = rail_fare["baseline_spending"] - rail_fare["reform_spending"]
        fuel_duty = fuel_duty_breakdown(inputs.petrol_spending_per_year, current_year)
        impact_fuel_freeze = fuel_duty["baseline_duty"] - fuel_duty["reform_duty"]

        # Threshold freeze impact: difference in income tax between scenarios
        impact_threshold_freeze = baseline["income_tax"] - reform["income_tax"]

        # The last repayment can differ even when both loans are now closed.
        impact_sl_freeze = baseline["sl_payment"] - reform["sl_payment"]

        impact_unearned_tax = unearned_tax - unearned_tax_increased

        salary_sacrifice = salary_sacrifice_breakdown(
            0 if is_retired else inputs.salary_sacrifice_per_year * indexed_input_factor,
            employment_income,
            policy_active=current_year >= 2029 and not is_retired,
        )
        impact_salary_sacrifice_cap = -(salary_sacrifice["employee_nics"] + salary_sacrifice["employer_nics"])

        # Two-child limit abolition impact (takes effect April 2026)
        # Calculate children ages for this year (they age each year from 2025)
        children_ages_this_year = [age_2025 + years_from_input for age_2025 in inputs.children_ages]
        num_children = len(children_ages_this_year)

        # Only calculate impact if there are children and we're in 2026+ (when limit is abolished)
        if num_children > 0 and current_year >= UC_TWO_CHILD_LIMIT_END_YEAR:
            # Calculate net earnings for UC taper (employment income minus tax and NI)
            # Note: UC taper applies to net earnings from employment, not total income
            net_earnings_for_uc = max(0, employment_income - reform["income_tax"] - ni)
            impact_two_child_limit = calculate_uc_child_element_impact(
                num_children, children_ages_this_year, current_year,
                net_earnings=net_earnings_for_uc,
                has_housing_element=True,  # Conservative assumption (lower work allowance)
            )
        else:
            impact_two_child_limit = 0

        results.append({
            "age": age,
            "year": current_year,
            "gross_income": gross_income,
            "employment_income": employment_income,
            "state_pension": state_pension,
            "income_tax": reform["income_tax"],
            "national_insurance": ni,
            "student_loan_payment": round(reform["sl_payment"]),
            "student_loan_debt_remaining": round(reform_debt),
            "num_children": num_children,
            "baseline_net_income": baseline_net,
            "impact_rail_fare_freeze": impact_rail_freeze,
            "impact_fuel_duty_freeze": impact_fuel_freeze,
            "impact_threshold_freeze": impact_threshold_freeze,
            "impact_unearned_income_tax": impact_unearned_tax,
            "impact_salary_sacrifice_cap": impact_salary_sacrifice_cap,
            "impact_sl_threshold_freeze": impact_sl_freeze,
            "impact_two_child_limit": impact_two_child_limit,
            "rail_fare": rail_fare,
            "fuel_duty": fuel_duty,
            "unearned_income_tax": unearned_breakdown,
            "salary_sacrifice": salary_sacrifice,
            "income_tax_bands": {
                "baseline": baseline["income_tax_bands"],
                "reform": reform["income_tax_bands"],
            },
            # Baseline scenario thresholds
            "baseline_pa": round(baseline["pa"]),
            "baseline_basic_threshold": round(baseline["basic_threshold"]),
            "baseline_taper_threshold": round(baseline["taper_threshold"]),
            "baseline_additional_threshold": round(baseline["additional_threshold"]),
            # Reform scenario thresholds
            "reform_pa": round(reform["pa"]),
            "reform_basic_threshold": round(reform["basic_threshold"]),
            "reform_taper_threshold": round(reform["taper_threshold"]),
            "reform_additional_threshold": round(reform["additional_threshold"]),
            # Student loan details for both scenarios
            "sl_income": plan2_income,
            "sl_income_basis": "self_assessment" if inputs.plan2_self_assessment else "paye",
            "sl_repayment_due_year": repayment_due_year,
            # Retain the existing whole-pound fields for API consumers.
            "sl_cash_flows": {
                scenario: {
                    name: amounts[key]
                    for name, key in (
                        ("opening_debt", "sl_opening_debt"),
                        ("payment", "sl_payment"),
                        ("interest", "sl_interest"),
                        ("write_off", "sl_write_off"),
                        ("closing_debt", "sl_debt"),
                    )
                }
                for scenario, amounts in (("baseline", baseline), ("reform", reform))
            },
            "baseline_sl_thresholds_projected": current_year > max(PLAN2_THRESHOLDS),
            "reform_sl_thresholds_projected": current_year > PLAN2_LAST_FROZEN_YEAR,
            "sl_interest_rate_projected": current_year > max(PLAN2_MARCH_RPI_OUTTURNS),
            **{
                f"{scenario}_{key}": value if key == "sl_interest_rate" else round(value)
                for scenario, amounts in (("baseline", baseline), ("reform", reform))
                for key, value in amounts.items()
                if key.startswith("sl_")
            },
        })

    return results


@app.get("/")
def root():
    return {"status": "ok"}


# Cached pages still post to the original route and calculate detail locally.
app.add_api_route("/calculate", calculate_legacy, methods=["POST"], deprecated=True)


@app.post("/calculate/v2")
def calculate(inputs: ModelInputs):
    """Calculate annual scenarios.

    The Plan 2 due year is estimated from a full-time course ending at age 22.
    Self Assessment models the income types in the inputs and assumes no other adjustments.
    """
    results = run_model(inputs)
    return {"model_version": "v2", "data": results}
