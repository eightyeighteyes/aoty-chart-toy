"""AOTY-135: the index jobs' task role may list the store bucket, unconditionally.

Without s3:ListBucket that applies to the key read, S3 answers a missing key with 403 AccessDenied
instead of 404 NoSuchKey. The tracks task's first read is the missing tracks/state.json, so a grant
limited to index/* crashed it on staging (2026-12-19). A static guard on index.tf: the real proof is
the task getting past read_state after the deploy.
"""

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INDEX_TF = ROOT / "infra" / "modules" / "stack" / "index.tf"


def _statements(tf, document):
  """The statement blocks of `data "aws_iam_policy_document" "<document>"`, whitespace-collapsed."""
  body = tf.split(f'data "aws_iam_policy_document" "{document}"')[1].split('\nresource "')[0]
  body = body.split('\ndata "')[0]
  return [" ".join(s.split()) for s in re.split(r"\n  statement \{", body)[1:]]


def test_the_index_task_may_list_the_whole_store_bucket():
  statements = _statements(INDEX_TF.read_text(), "index_task")
  listing = [s for s in statements if '"s3:ListBucket"' in s]
  assert listing, "the index task role has no s3:ListBucket"
  assert any("resources = [aws_s3_bucket.store.arn]" in s and "condition {" not in s for s in listing)


@pytest.fixture(scope="module")
def tracks():
  spec = importlib.util.spec_from_file_location("tracks_job_iam", ROOT / "jobs" / "index" / "tracks.py")
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


class Refused(Exception):
  def __init__(self, code):
    self.response = {"Error": {"Code": code}}


class S3:
  def __init__(self, code):
    self.code = code

  def get_object(self, Bucket, Key):
    raise Refused(self.code)


def test_a_missing_state_is_none_but_a_refusal_is_never_read_as_missing(tracks):
  assert tracks.read_state(S3("NoSuchKey"), "store") is None
  with pytest.raises(Refused):
    tracks.read_state(S3("AccessDenied"), "store")  # a real permission fault must stay loud
