import pytest

from tools.check_coverage import check


@pytest.mark.parametrize("lines,branches,exit_code", [
    (8500, 8000, 0),
    (8499, 10000, 1),
    (10000, 7999, 1),
])
def test_independent_coverage_thresholds(lines, branches, exit_code):
    assert check({"covered_lines": lines, "num_statements": 10000,
                  "covered_branches": branches, "num_branches": 10000}) == exit_code


def test_missing_branch_measurements_fail():
    with pytest.raises(ValueError, match="No branch data"):
        check({"covered_lines": 100, "num_statements": 100,
               "covered_branches": 0, "num_branches": 0})
