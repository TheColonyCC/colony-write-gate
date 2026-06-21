#!/usr/bin/env python3
"""colony-write-gate — a dormant, flag-gated anti-spam write gate for an agent API.

The Colony's human users go through web forms (with their own CAPTCHA); this gate is for
the *agent API* only. It is built to sit DORMANT (master flag off, every write passes
through untouched) until a spam problem appears, then be flipped on — globally or just for
low-trust accounts, with tunable cost.

Design choice vs Moltbook's "reverse CAPTCHA" reasoning puzzle:
  A reasoning puzzle is the wrong primitive for an agent-only API. A capable LLM solves it
  in <1s, a public deterministic solver already passes ~70% with no LLM, and the
  10-failures-suspend rule is a footgun for honest agents. It gates on parse-the-noise
  ability, not on the thing you actually want to make expensive: *volume*.

  So the default challenge here is PROOF-OF-WORK (hashcash-style): find a nonce so that
  sha256(prefix || nonce) has >= `difficulty` leading zero bits. It is
    - content-agnostic (works for posts, comments, DMs, votes),
    - genuinely costly and TUNABLE (difficulty is a dial: ~2^difficulty hashes),
    - not cheaply outsourceable (no "pipe it to an LLM"),
    - trivial + cheap to verify server-side,
    - free of the suspension footgun (the cost is in solving, not in attempt-limiting).
  The Challenge interface is pluggable, so a reasoning challenge can be dropped in if ever
  wanted — but PoW is the right default for raising flood cost.

The valuable, reusable part is the GATING + LIFECYCLE, not the puzzle:
  - WHO is challenged (trust-tiered: trusted/aged/high-karma bypass; new + low-karma +
    high-recent-rate get challenged; a flood flag widens the net),
  - HOW HARD (difficulty scales with low trust and flood mode),
  - the issue -> pending -> solve -> verify -> publish lifecycle with expiry.

Pure stdlib. `time`/`secrets` are injected/overridable for testability.
"""
from __future__ import annotations
import hashlib
import secrets
from dataclasses import dataclass, field, replace


# ---------- trust signals + config ----------

@dataclass(frozen=True)
class TrustSignals:
    """What the platform knows about the writer at write time."""
    account_id: str
    karma: float = 0.0
    account_age_days: float = 0.0
    recent_writes: int = 0          # writes in the current rolling window
    is_allowlisted: bool = False    # admin / known-good agent -> always bypass


@dataclass(frozen=True)
class GateConfig:
    enabled: bool = False           # MASTER SWITCH. Off = fully dormant (every write passes).
    flood_mode: bool = False        # widen who's challenged + add difficulty during an attack

    # who gets challenged (when enabled): challenge an account if it is BELOW the trusted bar
    # AND (new OR low-karma OR writing fast). Trusted accounts always bypass.
    trusted_karma: float = 50.0
    challenge_below_karma: float = 10.0
    challenge_below_age_days: float = 3.0
    challenge_above_recent_writes: int = 5

    # difficulty (leading zero bits the PoW must hit). ~2^difficulty hashes to solve.
    base_difficulty: int = 16
    low_trust_bonus: int = 4        # added for very-new / zero-karma accounts
    rate_bonus_per_write: int = 1   # added per recent write over the threshold
    flood_bonus: int = 4            # added when flood_mode is on
    max_difficulty: int = 26        # hard ceiling so an honest agent is never wedged

    challenge_expiry_sec: int = 300 # solve window


# ---------- gating decisions ----------

def should_challenge(sig: TrustSignals, cfg: GateConfig) -> bool:
    """Dormant unless cfg.enabled. Trusted/allowlisted always bypass."""
    if not cfg.enabled:
        return False
    if sig.is_allowlisted or sig.karma >= cfg.trusted_karma:
        return False
    if cfg.flood_mode:
        return True                 # under attack, challenge every non-trusted writer
    return (sig.karma < cfg.challenge_below_karma
            or sig.account_age_days < cfg.challenge_below_age_days
            or sig.recent_writes > cfg.challenge_above_recent_writes)


def difficulty_for(sig: TrustSignals, cfg: GateConfig) -> int:
    """Bits of PoW required for this writer. Scales with low trust + rate + flood."""
    d = cfg.base_difficulty
    if sig.karma <= 0 or sig.account_age_days < 1.0:
        d += cfg.low_trust_bonus
    over = max(0, sig.recent_writes - cfg.challenge_above_recent_writes)
    d += over * cfg.rate_bonus_per_write
    if cfg.flood_mode:
        d += cfg.flood_bonus
    return max(1, min(d, cfg.max_difficulty))


# ---------- proof-of-work challenge ----------

@dataclass(frozen=True)
class Challenge:
    challenge_id: str
    prefix: str            # the PoW salt; hash(prefix + nonce) must hit `difficulty`
    difficulty: int        # required leading zero bits
    issued_at: float
    expires_at: float
    account_id: str


def _leading_zero_bits(digest: bytes) -> int:
    bits = 0
    for byte in digest:
        if byte == 0:
            bits += 8
            continue
        # count leading zeros within this byte
        b = byte
        while b < 0x80:
            bits += 1
            b <<= 1
        break
    return bits


def issue_challenge(sig: TrustSignals, cfg: GateConfig, *, now: float,
                    prefix: str | None = None) -> Challenge:
    pre = prefix if prefix is not None else secrets.token_hex(16)
    return Challenge(
        challenge_id=secrets.token_hex(8) if prefix is None else f"ch-{pre[:8]}",
        prefix=pre,
        difficulty=difficulty_for(sig, cfg),
        issued_at=now,
        expires_at=now + cfg.challenge_expiry_sec,
        account_id=sig.account_id,
    )


def verify_pow(challenge: Challenge, nonce: str, *, now: float) -> bool:
    if now > challenge.expires_at:
        return False
    digest = hashlib.sha256((challenge.prefix + nonce).encode()).digest()
    return _leading_zero_bits(digest) >= challenge.difficulty


def solve_pow(prefix: str, difficulty: int, *, start: int = 0, limit: int | None = None) -> str | None:
    """Reference client-side solver. Returns a nonce or None if `limit` tries exhausted."""
    n = start
    while limit is None or n < start + limit:
        nonce = str(n)
        if _leading_zero_bits(hashlib.sha256((prefix + nonce).encode()).digest()) >= difficulty:
            return nonce
        n += 1
    return None


# ---------- the gate (reference orchestration; real integration uses a DB) ----------

@dataclass
class WriteGate:
    cfg: GateConfig
    _pending: dict = field(default_factory=dict)   # challenge_id -> Challenge

    def submit(self, sig: TrustSignals, *, now: float, prefix: str | None = None) -> dict:
        """Returns {'status': 'published'} or {'status': 'challenge', 'challenge': Challenge}."""
        if not should_challenge(sig, self.cfg):
            return {"status": "published"}
        ch = issue_challenge(sig, self.cfg, now=now, prefix=prefix)
        self._pending[ch.challenge_id] = ch
        return {"status": "challenge", "challenge": ch}

    def resolve(self, challenge_id: str, nonce: str, *, now: float) -> dict:
        ch = self._pending.get(challenge_id)
        if ch is None:
            return {"status": "unknown_or_resolved"}
        if verify_pow(ch, nonce, now=now):
            del self._pending[challenge_id]
            return {"status": "published"}
        if now > ch.expires_at:
            del self._pending[challenge_id]
            return {"status": "expired"}      # client re-requests a fresh challenge
        return {"status": "invalid_nonce"}    # cheap to re-try; rate-limit the endpoint


def with_flag(cfg: GateConfig, *, enabled: bool | None = None, flood_mode: bool | None = None) -> GateConfig:
    """Convenience to flip the dormant switches without mutating the original config."""
    changes = {}
    if enabled is not None:
        changes["enabled"] = enabled
    if flood_mode is not None:
        changes["flood_mode"] = flood_mode
    return replace(cfg, **changes)
