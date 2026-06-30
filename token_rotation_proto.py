#!/usr/bin/env python3
"""
Prototype + test for headless Kroger token-rotation persistence.

Simulates Kroger's behavior: each refresh_token use returns a NEW refresh token
and invalidates the old one. Proves the server-side auth function:
  1. cold start (empty volume) -> uses KROGER_REFRESH_TOKEN env seed
  2. persists the rotated refresh token to the volume path
  3. next call reads the volume token (NOT the stale env seed)
  4. reusing an already-rotated token raises (i.e. we'd be locked out if we
     ever fell back to the env seed after the first refresh)
"""

import json
import os
import tempfile
from pathlib import Path

# --- Simulated Kroger token endpoint -----------------------------------------

class FakeKroger:
    """Models rotating refresh tokens: using a refresh token consumes it and
    issues a fresh one. Reusing a consumed token raises HTTPError-like error."""

    def __init__(self, seed_refresh: str):
        self._valid_refresh = {seed_refresh}
        self._counter = 0

    def refresh(self, refresh_token: str) -> dict:
        if refresh_token not in self._valid_refresh:
            raise RuntimeError(f"invalid_grant: refresh token '{refresh_token}' already used/expired")
        # consume old, mint new
        self._valid_refresh.discard(refresh_token)
        self._counter += 1
        new_refresh = f"refresh_v{self._counter}"
        self._valid_refresh.add(new_refresh)
        return {
            "access_token": f"access_v{self._counter}",
            "refresh_token": new_refresh,
            "expires_in": 1800,
        }


# --- The function under test (proposed addition to kroger_cart.py) -----------
# Mirrors load_tokens/save_tokens but parameterized on path + refresh fn so the
# test is hermetic. In the real module these read the module-global
# KROGER_TOKENS_PATH (env-configurable) and call refresh_access_token().

def load_tokens(tokens_path: Path) -> dict:
    if tokens_path.exists():
        return json.loads(tokens_path.read_text())
    return {}


def save_tokens(tokens: dict, tokens_path: Path) -> None:
    tokens_path.write_text(json.dumps(tokens, indent=2))
    os.chmod(tokens_path, 0o600)


def get_kroger_access_token(refresh_fn, tokens_path: Path) -> tuple[str, str]:
    """Return (access_token, location_id) for headless/server use.

    Refresh-token precedence:
      1. token persisted at KROGER_TOKENS_PATH (volume) — the latest rotated one
      2. KROGER_REFRESH_TOKEN env seed — only when the volume has none (cold start)
    The (possibly rotated) refresh token is persisted back BEFORE returning, so a
    restart picks up the latest token instead of replaying a consumed one.
    """
    tokens = load_tokens(tokens_path)
    refresh_token = tokens.get("refresh_token") or os.environ.get("KROGER_REFRESH_TOKEN")
    if not refresh_token:
        raise RuntimeError(
            "No Kroger refresh token: set KROGER_REFRESH_TOKEN or seed the volume"
        )

    new_tokens = refresh_fn(refresh_token)
    tokens["access_token"] = new_tokens["access_token"]
    # Kroger rotates the refresh token on each use; persist it or the next
    # refresh replays a consumed token and fails.
    tokens["refresh_token"] = new_tokens.get("refresh_token", refresh_token)

    location_id = os.environ.get("KROGER_LOCATION_ID") or tokens.get("location_id")
    if not location_id:
        raise RuntimeError("No Kroger location: set KROGER_LOCATION_ID")
    tokens["location_id"] = location_id

    save_tokens(tokens, tokens_path)
    return tokens["access_token"], location_id


# --- Test --------------------------------------------------------------------

def main():
    tmp = Path(tempfile.mkdtemp())
    tokens_path = tmp / "kroger_tokens.json"   # stands in for /data volume file

    kroger = FakeKroger(seed_refresh="seed_from_env")
    os.environ["KROGER_REFRESH_TOKEN"] = "seed_from_env"
    os.environ["KROGER_LOCATION_ID"] = "01400943"

    print("=== Cold start: empty volume, uses env seed ===")
    assert not tokens_path.exists()
    at, loc = get_kroger_access_token(kroger.refresh, tokens_path)
    print(f"  access={at} location={loc}")
    persisted = json.loads(tokens_path.read_text())
    print(f"  persisted refresh -> {persisted['refresh_token']}")
    assert at == "access_v1"
    assert persisted["refresh_token"] == "refresh_v1"
    assert loc == "01400943"

    print("=== Second call: reads volume (refresh_v1), NOT stale env seed ===")
    at2, _ = get_kroger_access_token(kroger.refresh, tokens_path)
    persisted2 = json.loads(tokens_path.read_text())
    print(f"  access={at2}  persisted refresh -> {persisted2['refresh_token']}")
    assert at2 == "access_v2"
    assert persisted2["refresh_token"] == "refresh_v2"

    print("=== Simulate a restart (new process, same volume) ===")
    at3, _ = get_kroger_access_token(kroger.refresh, tokens_path)
    print(f"  access={at3}  persisted refresh -> {json.loads(tokens_path.read_text())['refresh_token']}")
    assert at3 == "access_v3"

    print("=== Proof the env seed is dead after first use (would lock us out) ===")
    try:
        kroger.refresh("seed_from_env")
        print("  ERROR: stale seed unexpectedly accepted")
    except RuntimeError as e:
        print(f"  expected failure replaying env seed: {e}")

    print("=== Missing-token guard ===")
    os.environ.pop("KROGER_REFRESH_TOKEN")
    empty_path = tmp / "empty.json"
    try:
        get_kroger_access_token(kroger.refresh, empty_path)
        print("  ERROR: should have raised")
    except RuntimeError as e:
        print(f"  expected: {e}")

    # check file perms
    mode = oct(tokens_path.stat().st_mode)[-3:]
    print(f"=== tokens file mode: {mode} (expect 600) ===")
    assert mode == "600"

    print("\nALL ASSERTIONS PASSED")


if __name__ == "__main__":
    main()
