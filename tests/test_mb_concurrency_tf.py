"""AOTY-154: the mb lane's reserved concurrency is a variable, not a literal.

Static checks on the .tf text. The checks are functions of the text, so the build report runs them
against `git show origin/main:<path>` as a positive control (they must fail there).
"""

import re
from pathlib import Path

INFRA = Path(__file__).resolve().parent.parent / "infra"


def _flat(text):
  return " ".join(text.split())


def check_functions(tf):
  mb = re.search(r"\bmb\s*=\s*\{([^}]*)\}", tf)
  assert mb, "no mb entry"
  assert re.search(r"reserved\s*=\s*var\.mb_concurrency\b", mb.group(1))
  assert not re.search(r"reserved\s*=\s*\d", mb.group(1))


def check_variable(tf):
  block = _flat(tf.split('variable "mb_concurrency"')[1].split("\nvariable ")[0])
  assert "default = 1" in block and "type = number" in block
  assert "var.mb_concurrency >= 1 && var.mb_concurrency <= 8" in block


def check_env(tf, value):
  assert re.search(rf"^\s*mb_concurrency\s*=\s*{value}\b", tf, re.M)


def check_alarm(tf):
  block = _flat(tf.split("mb-throttled = {")[1].split("threshold")[1].split("\n")[0])
  assert block == "= 0.85"


def _read(*parts):
  return INFRA.joinpath(*parts).read_text()


def test_mb_reserved_concurrency_is_the_variable():
  check_functions(_read("modules", "stack", "functions.tf"))


def test_the_variable_defaults_to_one_and_is_limited_to_one_to_eight():
  check_variable(_read("modules", "stack", "variables.tf"))


def test_prod_runs_four_and_sandbox_two_and_staging_takes_the_default():
  check_env(_read("envs", "prod", "main.tf"), 4)
  check_env(_read("envs", "sandbox", "main.tf"), 2)
  assert "mb_concurrency" not in _read("envs", "staging", "main.tf")


def test_the_mb_throttled_threshold_is_still_85_percent():
  check_alarm(_read("modules", "stack", "alarms.tf"))
