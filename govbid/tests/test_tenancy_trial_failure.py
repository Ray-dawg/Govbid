"""TRIAL ONLY, never to be merged: a deliberately failing test whose name matches the cross-tenant job's glob
(govbid/tests/test_tenancy_*.py), to show that a failure there turns the CI gate red and blocks a merge."""


def test_trial_a_cross_tenant_leak_is_detected():
    raise AssertionError("trial: pretend business B could read business A's data")
