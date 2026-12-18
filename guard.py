"""Shared safety rule: read tools run freely, everything else asks.

Purpose: one place that decides what needs your approval.
Anything not on READ asks you, in the terminal window,
and the model cannot skip it.
"""

READ = {
    "listActivities", "getActivity",
    "getActivityWorkouts", "getActivityLaps",
    "getActivitySets", "getHrvRange",
    "getDailyHeartRate", "getSleep",
    "getWeight", "getBodyBattery",
    "getHeartRateZones", "getFitnessAge",
    "getDailySummary", "getDashboardData",
    "getYearReview"}


def approved(name, args):
    if name in READ:
        return True
    print(f"\nACTION: {name}\nWITH: {args}")
    return input("Type yes to allow: ") == "yes"
