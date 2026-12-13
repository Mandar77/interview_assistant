"""
Rate limiting: the buckets, and which endpoint spends which.
Location: backend/tests/test_rate_limit.py

Run: python tests/test_rate_limit.py

The module had no tests at all, and the defect below lived exactly there.

Buckets are keyed `(client, rule.name)`, so two rules sharing a name share a
bucket. That is a feature when the rules are identical and a bug when they
are not -- and login and signup were both named "auth" with different
capacities and refill rates:

    login   8 per 300s  = 0.0267 tokens/sec
    signup  5 per 900s  = 0.0056 tokens/sec

Refill is computed with whichever rule the current request matched, so the
same wall-clock wait credits the shared bucket 4.8x faster if a login request
happens to land in it. One login call turned a five-minute wait into a full
signup budget -- five accounts instead of one. In the other direction, a user
mistyping their password spent the allowance they would need to sign up.

Nothing was red, because a limiter that is too generous looks exactly like a
limiter that is working.

The other thing asserted here is that joining an organisation is NOT limited
like open signup. It needs a 256-bit token an authenticated admin created,
bound to one address, single use and expiring, so an attacker cannot drive it
-- and five per fifteen minutes turned onboarding a team into an afternoon.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import inspect  # noqa: E402
import logging  # noqa: E402
from unittest.mock import patch  # noqa: E402

logging.disable(logging.WARNING)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import utils.rate_limit as rl  # noqa: E402

_passed = _failed = 0
#: Which test functions actually ran. The runner at the bottom lists them by
#: hand, which is readable and easy to forget -- a test defined and never
#: listed is worse than no test, because the file looks like it covers
#: something it does not. This file shipped one for about four minutes.
_ran: set = set()


def check(name, ok, detail=""):
    global _passed, _failed
    caller = inspect.stack()[1].function
    if caller.startswith("test_"):
        _ran.add(caller)
    if ok:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name}" + (f" -- {detail}" if detail else ""))


LOGIN = rl._rule_for("/api/v1/auth/login")
SIGNUP = rl._rule_for("/api/v1/auth/signup")
JOIN = rl._rule_for("/api/v1/auth/join")


def drain(limiter, rule, client="ip"):
    """Spend the whole bucket and report how many went through."""
    n = 0
    while limiter.check(client, rule)[0]:
        n += 1
        if n > 10_000:  # a rule with no ceiling would hang the suite
            raise AssertionError("bucket never emptied")
    return n


def with_clock(fn):
    """Run `fn(advance)` with a controllable monotonic clock."""
    clock = [1000.0]

    def advance(seconds):
        clock[0] += seconds

    with patch.object(rl.time, "monotonic", lambda: clock[0]):
        return fn(advance)


# =============================================================================
# The defect
# =============================================================================

def test_the_credential_rules_do_not_share_a_bucket():
    names = {LOGIN.name, SIGNUP.name, JOIN.name}
    # Three rules, three names. Sharing one is how the bypass below happened.
    check("login, signup and join have distinct bucket names", len(names) == 3, str(names))


def test_a_login_cannot_refill_the_signup_budget():
    def scenario(advance, touch_login):
        limiter = rl._Limiter()
        drain(limiter, SIGNUP)
        advance(300)
        if touch_login:
            limiter.check("ip", LOGIN)
        return drain(limiter, SIGNUP)

    plain = with_clock(lambda a: scenario(a, touch_login=False))
    gamed = with_clock(lambda a: scenario(a, touch_login=True))

    # Before the fix this was 1 versus 5.
    check("a login request does not buy extra signups", plain == gamed,
          f"{plain} without a login call, {gamed} with one")
    check("the wait credits the signup rate", plain == 1, str(plain))


def test_a_mistyped_password_does_not_cost_a_signup():
    def scenario(advance):
        limiter = rl._Limiter()
        # Someone fumbles their password a few times, then gives up and
        # decides to create an account instead.
        for _ in range(LOGIN.capacity):
            limiter.check("ip", LOGIN)
        return drain(limiter, SIGNUP)

    check("a drained login bucket leaves signup untouched",
          with_clock(scenario) == SIGNUP.capacity,
          str(with_clock(scenario)))


# =============================================================================
# The limits themselves
# =============================================================================

def test_each_rule_allows_exactly_its_capacity():
    for rule in (LOGIN, SIGNUP, JOIN):
        limiter = rl._Limiter()
        check(f"{rule.name} allows {rule.capacity} before refusing",
              drain(limiter, rule) == rule.capacity, rule.name)


def test_joining_is_looser_than_signing_up():
    # Open signup is driveable by anybody. Joining needs a 256-bit token an
    # admin created, bound to one address, single use and expiring.
    check("join allows more than signup", JOIN.capacity > SIGNUP.capacity,
          f"join={JOIN.capacity} signup={SIGNUP.capacity}")
    check("and refills faster", JOIN.refill_per_second > SIGNUP.refill_per_second,
          f"{JOIN.refill_per_second:.4f} vs {SIGNUP.refill_per_second:.4f}")
    # The number that mattered: a team of fifteen onboarding from one office.
    check("a team of fifteen can join inside five minutes",
          JOIN.capacity >= 15, str(JOIN.capacity))


def test_one_client_cannot_spend_anothers_budget():
    limiter = rl._Limiter()
    drain(limiter, SIGNUP, client="1.2.3.4")
    check("a different address still has its own bucket",
          limiter.check("5.6.7.8", SIGNUP)[0] is True)


def test_a_refusal_says_when_to_come_back():
    limiter = rl._Limiter()
    drain(limiter, SIGNUP)
    allowed, retry = limiter.check("ip", SIGNUP)
    check("the refusal is a refusal", allowed is False)
    check("and names a wait", retry >= 1, str(retry))
    # 900s/5 = 180s per token, so a full wait is not claimed for one token.
    check("which is one token's worth, not a full window",
          retry <= SIGNUP.per_seconds, f"{retry} vs {SIGNUP.per_seconds}")


# =============================================================================
# What the refusal says
# =============================================================================

def test_the_message_fits_the_endpoint():
    # "free-tier model quota" is true of question generation and nonsense on
    # a login form, where nobody called a model.
    check("login does not blame the model quota",
          "model quota" not in LOGIN.reason, LOGIN.reason)
    check("signup does not either", "model quota" not in SIGNUP.reason, SIGNUP.reason)
    check("join does not either", "model quota" not in JOIN.reason, JOIN.reason)
    # The generation endpoints genuinely do.
    llm = rl._rule_for("/api/v1/questions/generate")
    check("question generation still explains the real reason",
          "model quota" in llm.reason, llm.reason)


def test_signup_points_somebody_at_the_cheaper_door():
    # The person most likely to hit the signup limit is a colleague being
    # onboarded, and the fix for them is the invite link.
    check("the signup refusal mentions the invite link",
          "invite" in SIGNUP.reason.lower(), SIGNUP.reason)


def test_every_rule_explains_itself():
    seen = {rule.name: rule.reason for _, rule in rl.RULES}
    check("no rule is left with an empty reason", all(seen.values()), str(seen))


# =============================================================================
# The middleware, not just the rules
# =============================================================================

def _app():
    """A minimal app behind the real middleware.

    Asserting on Rule.reason proves the strings exist; it does not prove the
    middleware ever puts one in a response. That gap let a mutation replacing
    the whole body with a generic sentence pass every other test here.
    """
    app = FastAPI()
    app.add_middleware(rl.RateLimitMiddleware)

    @app.post("/api/v1/auth/signup")
    async def _signup():  # noqa: ANN202
        return {"ok": True}

    @app.get("/health")
    async def _health():  # noqa: ANN202
        return {"ok": True}

    @app.get("/api/v1/evaluation/health")
    async def _service_health():  # noqa: ANN202
        return {"ok": True}

    return TestClient(app)


def test_the_refusal_carries_the_rule_s_own_reason():
    rl._limiter = rl._Limiter()
    client = _app()
    last = None
    for _ in range(SIGNUP.capacity + 1):
        last = client.post("/api/v1/auth/signup")

    check("the last request is refused", last.status_code == 429, str(last.status_code))
    body = last.json()
    check("the body carries this rule's reason",
          SIGNUP.reason in body.get("detail", ""), str(body))
    check("and not the model-quota line",
          "model quota" not in body.get("detail", ""), str(body))
    check("it says when to come back", body.get("retry_after_seconds", 0) >= 1, str(body))
    # RFC 9110: tell the client rather than making it guess.
    check("and sets Retry-After", last.headers.get("retry-after") is not None,
          str(dict(last.headers)))


def test_the_middleware_lets_health_through_forever():
    rl._limiter = rl._Limiter()
    client = _app()
    codes = {client.get("/health").status_code for _ in range(50)}
    check("the root health route is never refused", codes == {200}, str(codes))
    # The one render.yaml probes. It sits under /api/ and would otherwise
    # spend the default bucket.
    service = {client.get("/api/v1/evaluation/health").status_code for _ in range(400)}
    check("the service health route is never refused either",
          service == {200}, str(service))


# =============================================================================
# Routing a path to a rule
# =============================================================================

def test_paths_map_to_the_rule_they_should():
    expected = {
        "/api/v1/auth/login": "login",
        "/api/v1/auth/signup": "signup",
        "/api/v1/auth/join": "join",
        "/api/v1/questions/generate": "llm",
        "/api/v1/speech/stream": "stt",
    }
    for path, name in expected.items():
        rule = rl._rule_for(path)
        check(f"{path} uses the {name} rule", rule and rule.name == name,
              rule.name if rule else "no rule")


def test_the_invite_endpoints_are_not_credential_limited():
    # They sit under /api/v1/auth/ but are authenticated CRUD, and an admin
    # inviting a team of fifteen must not be throttled like a login form.
    for path in ("/api/v1/auth/org/invites", "/api/v1/auth/org/members"):
        rule = rl._rule_for(path)
        check(f"{path} falls through to the default rule",
              rule and rule.name == "default", rule.name if rule else "no rule")


def test_health_is_never_limited():
    # A limiter that 429s the health check teaches the platform to restart a
    # healthy instance.
    for path in ("/health", "/livez", "/readyz"):
        check(f"{path} is exempt", rl.is_exempt(path))


def test_the_health_check_the_platform_actually_probes_is_exempt():
    # render.yaml points healthCheckPath at a SERVICE health route, which
    # lives under /api/ and therefore matched the default rule. The prefix
    # list only covered the root ones, which were already unlimited because
    # no rule matches outside /api/ -- so the exemption covered the probes
    # that did not need it and missed the one that did.
    check("the configured probe is exempt",
          rl.is_exempt("/api/v1/evaluation/health"), "render.yaml healthCheckPath")
    for service in ("auth", "assessments", "workspace", "recruiter", "speech"):
        check(f"/api/v1/{service}/health is exempt",
              rl.is_exempt(f"/api/v1/{service}/health"))
    # And nothing else gets a free pass by having "health" in it somewhere.
    check("a path merely containing the word is not exempt",
          rl.is_exempt("/api/v1/health-records/export") is False)
    check("the generation endpoint is still limited",
          rl.is_exempt("/api/v1/questions/generate") is False)


if __name__ == "__main__":
    print("=" * 62)
    print("RATE LIMITING -- buckets, and who spends which")
    print("=" * 62)

    test_the_credential_rules_do_not_share_a_bucket()
    test_a_login_cannot_refill_the_signup_budget()
    test_a_mistyped_password_does_not_cost_a_signup()

    test_each_rule_allows_exactly_its_capacity()
    test_joining_is_looser_than_signing_up()
    test_one_client_cannot_spend_anothers_budget()
    test_a_refusal_says_when_to_come_back()

    test_the_message_fits_the_endpoint()
    test_signup_points_somebody_at_the_cheaper_door()
    test_every_rule_explains_itself()

    test_the_refusal_carries_the_rule_s_own_reason()
    test_the_middleware_lets_health_through_forever()

    test_the_health_check_the_platform_actually_probes_is_exempt()
    test_paths_map_to_the_rule_they_should()
    test_the_invite_endpoints_are_not_credential_limited()
    test_health_is_never_limited()

    print("\n" + "=" * 62)
    # Every test_* in this module has to have run. Catches the one failure
    # mode the explicit list above invites: writing a test and forgetting to
    # add it, which is silent and leaves the file looking more thorough than
    # it is.
    defined = {k for k, v in list(globals().items())
               if k.startswith("test_") and callable(v)}
    for name in sorted(defined - _ran):
        _failed += 1
        print(f"  [FAIL] {name} is defined but never runs -- add it to the runner")

    # "RESULTS:" is load-bearing: run_all_tests.py treats a suite that
    # exits 0 without one as having proved nothing.
    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 62)
    sys.exit(1 if _failed else 0)
