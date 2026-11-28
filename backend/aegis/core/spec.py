"""AEGIS-Grid public specification (agents may read this module).

Hidden per-episode parameters live in the scenario (scenario.py) and are never
exposed to agents. All simulator quantities are integers:
  power MW, energy MWh (1 step = 1 hour), money $, emissions kg, permille = 1/1000.
"""

ENV_ID = "AegisGrid-v1"
ENV_VERSION = "aegis-grid-1.0.0"

T = 168                    # one week of hourly decisions
N_AREAS = 4
BUSES_PER_AREA = 8
N_BUS = N_AREAS * BUSES_PER_AREA      # 32
RING_PER_AREA = BUSES_PER_AREA        # 8
CHORDS_PER_AREA = 2
TIES_PER_PAIR = 2
N_LINE = N_AREAS * (RING_PER_AREA + CHORDS_PER_AREA) + N_AREAS * TIES_PER_PAIR  # 48
N_BAT = 3
N_CREW = 3
FORECAST_H = 24

# generator types
COAL, GAS, PEAKER, HYDRO, WIND = range(5)
TYPE_NAMES = ("coal", "gas", "peaker", "hydro", "wind")
TYPE_COUNTS = (3, 5, 3, 2, 3)
N_GEN = sum(TYPE_COUNTS)   # 16
FUELED = (COAL, PEAKER)    # inventory-limited, fuel bought in advance

# per-type public ranges (scenario samples exact values; values are PUBLIC
# static data once sampled -- they describe the plant nameplate)
GEN_CAP = {COAL: (400, 600), GAS: (200, 350), PEAKER: (80, 150), HYDRO: (150, 250), WIND: (150, 300)}
GEN_PMIN_PM = {COAL: 400, GAS: 300, PEAKER: 0, HYDRO: 0, WIND: 0}
GEN_RAMP_PM = {COAL: 200, GAS: 500, PEAKER: 1000, HYDRO: 1000, WIND: 1000}
GEN_STARTUP_T = {COAL: 6, GAS: 2, PEAKER: 1, HYDRO: 1, WIND: 1}
GEN_MIN_UP = {COAL: 8, GAS: 3, PEAKER: 1, HYDRO: 1, WIND: 1}
GEN_MIN_DOWN = {COAL: 6, GAS: 2, PEAKER: 1, HYDRO: 1, WIND: 1}
GEN_STARTUP_COST = {COAL: 20000, GAS: 6000, PEAKER: 800, HYDRO: 0, WIND: 0}
GEN_OM = {COAL: 4, GAS: 3, PEAKER: 6, HYDRO: 1, WIND: 1}       # $/MWh
GEN_EMIS = {COAL: 950, GAS: 400, PEAKER: 700, HYDRO: 0, WIND: 0}  # kg/MWh

# fuel
COAL_PRICE = 22           # $/MWh_e purchased
OIL_PRICE = 160           # $/MWh_e purchased
GAS_BASE_PRICE = 48       # $/MWh_e at use (daily index varies, public)
FUEL_LEAD = {COAL: 48, PEAKER: 24}
FUEL_ORDER_MAX = 20000    # MWh per order
FUEL_RESALE_PM = 900      # terminal value of unused purchased fuel

# network
TRIP_INSTANT_PM = 1250    # |flow| > 125% rating -> instantaneous protection trip
OVERLOAD_TRIP_STEPS = 3   # sustained overload (> rating) for 3 steps -> trip
MAX_CASCADE_ROUNDS = 10
REPAIR_STEPS = {"ring": 8, "chord": 10, "tie": 14}

# operations
MAINT_STEPS = 8
INSPECT_STEPS = 1
CREW_COST = 400           # $ per busy crew-step
CREW_TASKS = ("repair", "maintain", "inspect")

# storage
BAT_EFF_PM = 900          # charging efficiency

# reliability economics
VOLL = 9000               # $/MWh involuntary unserved energy (UFLS / blackout)
SHED_COST = 3500          # $/MWh operator-commanded load shedding
INVALID_PENALTY = 50000
EMIS_PENALTY = 120        # $/t above weekly cap (applied at the horizon)

# termination
COLLAPSE_PM = 500         # unserved >= 50% of demand ...
COLLAPSE_STEPS = 3        # ... for 3 consecutive steps => system collapse
MAX_TOTAL_DEMAND = 6000   # MW, validated upper bound on system demand
MAX_STEP_LOSS = (MAX_TOTAL_DEMAND * VOLL + INVALID_PENALTY
                 + N_GEN * 20000 + N_CREW * CREW_COST
                 + 2 * N_GEN * FUEL_ORDER_MAX * OIL_PRICE)
TERM_BASE = 50_000_000


def termination_penalty(t):
    """Dominates any loss avoidable by ending the episode early."""
    return TERM_BASE + (T - 1 - t) * MAX_STEP_LOSS


# demand profile (permille of daily peak), hour 0..23, public
DAILY_PROFILE = (620, 590, 570, 560, 570, 610, 690, 790, 860, 900, 920, 930,
                 935, 930, 925, 930, 950, 990, 1000, 980, 930, 850, 760, 680)
WEEKDAY_PM = (1000, 1000, 1000, 1000, 990, 900, 880)  # Mon..Sun

# gen status codes
OFF, STARTING, ONLINE, MAINT, FORCED = range(5)
STATUS_NAMES = ("off", "starting", "online", "maintenance", "forced_outage")
# line status codes in observations
LINE_IN, LINE_OPEN, LINE_DAMAGED = range(3)
# commit codes
KEEP, START, STOP = range(3)
# switch codes
SW_KEEP, SW_OPEN, SW_CLOSE = range(3)

TERM_REASONS = ("collapse", "horizon")

REWARD_COMPONENTS = ("gas_fuel", "fuel_purchase", "startup", "om", "shed",
                     "unserved", "crew", "invalid", "emissions",
                     "term_penalty", "terminal_value")
MAX_ACTION_BYTES = 16384
