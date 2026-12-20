"""The Lambdas' Last.fm client (lambdas/common/lastfm.py), against a fake urlopen."""

import hashlib
import io
import json
import threading
import urllib.error
import urllib.parse

import pytest

from common import lastfm


class FakeHTTP:
  """Replays (status, body) responses; records each request's query."""

  def __init__(self, *responses):
    self.responses = list(responses)
    self.queries = []

  def __call__(self, req, timeout):
    self.queries.append(dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(req.full_url).query)))
    status, body = self.responses.pop(0)
    if isinstance(body, Exception):
      raise body
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    if status >= 400:
      raise urllib.error.HTTPError(req.full_url, status, "err", {}, io.BytesIO(raw))
    resp = io.BytesIO(raw)
    resp.status = status
    return resp


def client(http, sleeps=None):
  sleeps = [] if sleeps is None else sleeps
  return lastfm.Client("KEY", urlopen=http, sleep=sleeps.append, clock=lambda: 0.0)


def test_single_album_object_is_wrapped_in_a_list():
  http = FakeHTTP((200, {"weeklyalbumchart": {"album": {"name": "Solo", "playcount": "3"}}}))
  assert client(http).weekly_album_chart("alice", 10, 20) == [{"name": "Solo", "playcount": "3"}]
  assert http.queries[0]["from"] == "10" and http.queries[0]["to"] == "20"
  assert http.queries[0]["method"] == "user.getweeklyalbumchart"


def test_retryable_codes_server_errors_and_network_errors_are_retried():
  ok = {"recenttracks": {"track": [], "@attr": {"totalPages": "4"}}}
  http = FakeHTTP(
    (200, {"error": 29, "message": "rate limited"}),
    (503, b"<html>busy</html>"),
    (200, urllib.error.URLError("reset")),
    (200, ok),
  )
  sleeps = []
  assert client(http, sleeps).recent_tracks("alice", 0) == ([], 4)
  assert len(http.queries) == 4
  assert [s for s in sleeps if s >= 2] == [2, 4, 6]  # back-off between attempts


def test_user_errors_raise_at_once_with_their_code():
  http = FakeHTTP((404, {"error": 6, "message": "User not found"}))
  with pytest.raises(lastfm.LastfmError) as e:
    client(http).weekly_album_chart("nobody", 0, 1)
  assert e.value.code == lastfm.NOT_FOUND
  assert len(http.queries) == 1


def test_giving_up_raises_the_last_error():
  http = FakeHTTP(*[(200, {"error": 16, "message": "temporary"})] * lastfm.MAX_ATTEMPTS)
  with pytest.raises(lastfm.LastfmError) as e:
    client(http).recent_tracks("alice", 0)
  assert e.value.code == 16


def test_user_exists_is_false_only_for_not_found():
  assert client(FakeHTTP((200, {"user": {"name": "alice"}}))).user_exists("alice")
  assert not client(FakeHTTP((404, {"error": 6, "message": "User not found"}))).user_exists("x")
  with pytest.raises(lastfm.LastfmError):
    client(FakeHTTP((403, {"error": 17, "message": "private"}))).user_exists("x")


def test_user_info_returns_lastfms_casing():
  assert client(FakeHTTP((200, {"user": {"name": "AliCe"}}))).user_info("alice") == "AliCe"
  assert client(FakeHTTP((200, {"user": {}}))).user_info("alice") == "alice"
  assert client(FakeHTTP((404, {"error": 6, "message": "User not found"}))).user_info("x") is None


def test_api_sig_is_sorted_names_and_values_then_the_secret_without_format():
  # Last.fm's spec: "api_keyxxxxxxxxmethodauth.getSessiontokenyyyyyy" + secret, md5 hex.
  params = {"token": "yyyyyy", "method": "auth.getSession", "api_key": "xxxxxxxx", "format": "json"}
  expected = hashlib.md5(b"api_keyxxxxxxxxmethodauth.getSessiontokenyyyyyysecret").hexdigest()
  assert lastfm.api_sig(params, "secret") == expected
  assert lastfm.api_sig({**params, "callback": "cb"}, "secret") == expected


def test_auth_get_session_signs_the_call_and_returns_only_the_lowercased_name():
  http = FakeHTTP((200, {"session": {"name": "AliCe", "key": "SESSIONKEY", "subscriber": 0}}))
  assert client(http).auth_get_session("TOK", "SECRET") == "alice"
  q = http.queries[0]
  assert q["method"] == "auth.getSession" and q["token"] == "TOK" and q["format"] == "json"
  unsigned = {k: v for k, v in q.items() if k != "api_sig"}
  assert q["api_sig"] == lastfm.api_sig(unsigned, "SECRET")
  assert client(FakeHTTP((200, {"session": {}}))).auth_get_session("TOK", "SECRET") is None


def test_a_refused_token_raises_without_the_token_in_the_message():
  http = FakeHTTP((403, {"error": 4, "message": "Invalid authentication token supplied"}))
  with pytest.raises(lastfm.LastfmError) as e:
    client(http).auth_get_session("SECRET-TOKEN-123", "SECRET")
  assert e.value.code == 4
  assert "SECRET-TOKEN-123" not in str(e.value)


def test_album_image_takes_the_largest_real_cover():
  sizes = [{"size": "small", "#text": "https://i/s.jpg"}, {"size": "extralarge", "#text": "https://i/xl.jpg"},
           {"size": "mega", "#text": ""}]  # fmt: skip
  assert client(FakeHTTP((200, {"album": {"image": sizes}}))).album_image("A", "X") == "https://i/xl.jpg"
  star = [{"size": "large", "#text": "https://i/2a96cbd8b46e442fc41c2b86b821562f.png"}]
  assert client(FakeHTTP((200, {"album": {"image": star}}))).album_image("A", "X") == ""
  assert client(FakeHTTP((200, {"album": {}}))).album_image("A", "X") == ""
  assert client(FakeHTTP((404, {"error": 6, "message": "Album not found"}))).album_image("A", "X") == ""
  with pytest.raises(lastfm.LastfmError):
    client(FakeHTTP((403, {"error": 10, "message": "bad key"}))).album_image("A", "X")


def test_album_track_count_handles_lists_bare_objects_and_empty_tracklists():
  def count(body):
    return client(FakeHTTP((200, body))).album_track_count("A", "X")

  assert count({"album": {"tracks": {"track": [{"name": "1"}, {"name": "2"}]}}}) == 2
  assert count({"album": {"tracks": {"track": {"name": "only"}}}}) == 1  # one track: a bare object
  assert count({"album": {"tracks": ""}}) is None
  assert count({"album": {}}) is None


def test_album_track_count_not_found_is_none_but_other_errors_raise():
  assert (
    client(FakeHTTP((200, {"error": 6, "message": "Album not found"}))).album_track_count("A", "X") is None
  )
  with pytest.raises(lastfm.LastfmError):
    client(FakeHTTP((200, {"error": 10, "message": "bad key"}))).album_track_count("A", "X")


def _emf_lines(capsys):
  return [json.loads(line) for line in capsys.readouterr().out.splitlines() if '"_aws"' in line]


def test_a_failed_call_emits_one_lastfm_errors_line_inside_a_lambda(monkeypatch, capsys):
  monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "kamp-aoty-staging-sync")
  monkeypatch.setenv("AOTY_ENV", "staging")
  http = FakeHTTP(*[(200, {"error": 16, "message": "temporary"})] * lastfm.MAX_ATTEMPTS)
  with pytest.raises(lastfm.LastfmError):
    client(http).recent_tracks("alice", 0)
  lines = _emf_lines(capsys)
  assert len(lines) == 1  # once per call, not per attempt
  line = lines[0]
  assert line["LastfmErrors"] == 1 and line["Environment"] == "staging"
  assert line["method"] == "user.getrecenttracks" and line["code"] == "16"
  assert line["_aws"]["CloudWatchMetrics"][0]["Metrics"] == [{"Name": "LastfmErrors", "Unit": "Count"}]
  assert "alice" not in json.dumps(line)


def test_not_found_private_and_success_emit_nothing(monkeypatch, capsys):
  monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "kamp-aoty-staging-api")
  client(FakeHTTP((404, {"error": 6, "message": "User not found"}))).user_info("x")
  with pytest.raises(lastfm.LastfmError):
    client(FakeHTTP((403, {"error": 17, "message": "private"}))).user_exists("x")
  client(FakeHTTP((200, {"user": {"name": "a"}}))).user_info("a")
  assert _emf_lines(capsys) == []


@pytest.mark.parametrize("code", [4, 14, 15])
def test_a_bad_sign_in_token_is_an_answer_not_a_lastfm_error(monkeypatch, capsys, code):
  # Anyone can send the callback a made-up token: that mustn't trip the lastfm-errors alarm.
  monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "kamp-aoty-staging-api")
  with pytest.raises(lastfm.LastfmError) as e:
    client(FakeHTTP((403, {"error": code, "message": "token"}))).auth_get_session("T", "S")
  assert e.value.code == code
  assert _emf_lines(capsys) == []


def test_a_bad_signature_still_counts_and_token_codes_count_elsewhere(monkeypatch, capsys):
  monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "kamp-aoty-staging-api")
  with pytest.raises(lastfm.LastfmError):  # 13: our shared secret is wrong
    client(FakeHTTP((403, {"error": 13, "message": "Invalid method signature"}))).auth_get_session("T", "S")
  with pytest.raises(lastfm.LastfmError):  # code 4 from any other method is still a failure
    client(FakeHTTP((403, {"error": 4, "message": "auth"}))).user_info("x")
  assert [x["code"] for x in _emf_lines(capsys)] == ["13", "4"]


def test_no_metric_lines_outside_a_lambda(monkeypatch, capsys):
  monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
  with pytest.raises(lastfm.LastfmError):
    client(FakeHTTP((403, {"error": 10, "message": "bad key"}))).user_info("x")
  assert _emf_lines(capsys) == []


def test_calls_are_paced():
  t = [0.0]
  sleeps = []

  def sleep(s):
    sleeps.append(s)
    t[0] += s

  http = FakeHTTP((200, {"user": {}}), (200, {"user": {}}))
  c = lastfm.Client("KEY", min_interval=0.5, urlopen=http, sleep=sleep, clock=lambda: t[0])
  c.user_exists("a")
  c.user_exists("b")
  assert sleeps == [0.5]


class LockedClock:
  """A fake clock whose sleep is recorded under a lock and advances nothing: callers' reserved
  waits show up as the sleeps, deterministically, whatever the thread order."""

  def __init__(self):
    self.lock = threading.Lock()
    self.sleeps = []

  def sleep(self, s):
    with self.lock:
      self.sleeps.append(s)


def test_threads_reserve_slots_min_interval_apart():
  clock, n = LockedClock(), 8
  http = FakeHTTP(*[(200, {"user": {}})] * n)
  c = lastfm.Client("KEY", min_interval=0.5, urlopen=http, sleep=clock.sleep, clock=lambda: 0.0)
  barrier = threading.Barrier(n)

  def go():
    barrier.wait()
    c.user_exists("a")

  threads = [threading.Thread(target=go) for _ in range(n)]
  for t in threads:
    t.start()
  for t in threads:
    t.join()
  # The clock never moves, so each caller's wait is its slot: 0 (no sleep), 0.5, 1.0, ... exactly once.
  assert sorted(clock.sleeps) == pytest.approx([0.5 * i for i in range(1, n)])
  assert c.calls == n


def test_threads_without_the_lock_would_share_slots():
  # Positive control: the old unlocked pacing (read _last, sleep, write _last) gives every
  # thread released together the same wait, which the locked reservation above never does.
  class Unlocked(lastfm.Client):
    def _pace(self):
      if self._last is not None:
        wait = self._last + self.min_interval - self._clock()
        if wait > 0:
          self._sleep(wait)
      self._last = self._clock()

  clock, n = LockedClock(), 4
  http = FakeHTTP(*[(200, {"user": {}})] * (n + 1))
  c = Unlocked("KEY", min_interval=0.5, urlopen=http, sleep=clock.sleep, clock=lambda: 0.0)
  c.user_exists("a")
  barrier = threading.Barrier(n)

  def go():
    barrier.wait()
    c.user_exists("a")

  threads = [threading.Thread(target=go) for _ in range(n)]
  for t in threads:
    t.start()
  for t in threads:
    t.join()
  assert clock.sleeps == [0.5] * n  # all four wait the same 0.5 s and fire together


def test_a_retrys_backoff_reserves_a_fresh_slot():
  t = [0.0]
  sleeps = []

  def sleep(s):
    sleeps.append(s)
    t[0] += s

  http = FakeHTTP((500, {}), (200, {"user": {}}))
  c = lastfm.Client("KEY", min_interval=0.5, urlopen=http, sleep=sleep, clock=lambda: t[0])
  c.user_exists("a")
  # First attempt: no wait. Back-off 2 s (past the interval), then the retry's slot is already due.
  assert sleeps == [2]
  assert c._last == 2.0
