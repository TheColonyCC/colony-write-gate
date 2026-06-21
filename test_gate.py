#!/usr/bin/env python3
"""Tests for colony-write-gate. Pure stdlib; run: python3 test_gate.py"""
from gate import (TrustSignals, GateConfig, WriteGate, should_challenge, difficulty_for,
                  issue_challenge, verify_pow, solve_pow, with_flag, _leading_zero_bits)

NEW_SPAMMER = TrustSignals("spam1", karma=0, account_age_days=0.1, recent_writes=20)
TRUSTED = TrustSignals("good1", karma=500, account_age_days=120, recent_writes=2)
ADMIN = TrustSignals("admin1", karma=0, account_age_days=0, is_allowlisted=True)
NORMAL = TrustSignals("norm1", karma=80, account_age_days=30, recent_writes=1)


def test_dormant_by_default():
    cfg = GateConfig()                      # enabled=False
    assert cfg.enabled is False
    for sig in (NEW_SPAMMER, TRUSTED, ADMIN, NORMAL):
        assert should_challenge(sig, cfg) is False
    g = WriteGate(cfg)
    assert g.submit(NEW_SPAMMER, now=0.0)["status"] == "published"
    print("ok: dormant by default — every write passes, even an obvious spammer")


def test_trusted_and_admin_bypass_when_enabled():
    cfg = with_flag(GateConfig(), enabled=True)
    assert should_challenge(TRUSTED, cfg) is False   # high karma
    assert should_challenge(ADMIN, cfg) is False     # allowlisted
    assert should_challenge(NORMAL, cfg) is False     # above trusted_karma=50
    print("ok: enabled — trusted / allowlisted / high-karma bypass")


def test_low_trust_challenged_when_enabled():
    cfg = with_flag(GateConfig(), enabled=True)
    assert should_challenge(NEW_SPAMMER, cfg) is True
    low_karma = TrustSignals("x", karma=2, account_age_days=10, recent_writes=0)
    assert should_challenge(low_karma, cfg) is True
    print("ok: enabled — new / low-karma / high-rate accounts are challenged")


def test_flood_mode_challenges_all_nontrusted():
    base = with_flag(GateConfig(), enabled=True)
    midtrust = TrustSignals("mid", karma=30, account_age_days=20, recent_writes=1)
    assert should_challenge(midtrust, base) is False          # normally fine
    flood = with_flag(GateConfig(), enabled=True, flood_mode=True)
    assert should_challenge(midtrust, flood) is True          # under attack: challenged
    assert should_challenge(TRUSTED, flood) is False          # still bypasses
    print("ok: flood mode widens the net to all non-trusted, trusted still bypass")


def test_difficulty_scales_and_is_capped():
    cfg = with_flag(GateConfig(), enabled=True)
    midtrust = TrustSignals("a", karma=20, account_age_days=10, recent_writes=0)  # base only
    d_norm = difficulty_for(midtrust, cfg)
    d_new = difficulty_for(NEW_SPAMMER, cfg)
    assert d_new > d_norm                                     # newer + faster = harder
    # flood adds difficulty (use a non-capped account so the increment is observable)
    flood = with_flag(GateConfig(), enabled=True, flood_mode=True)
    assert difficulty_for(midtrust, flood) > d_norm
    huge = TrustSignals("h", karma=0, account_age_days=0, recent_writes=10_000)
    assert difficulty_for(huge, flood) <= cfg.max_difficulty  # capped: never wedge an agent
    assert difficulty_for(NEW_SPAMMER, cfg) <= cfg.max_difficulty
    print("ok: difficulty scales with low trust / rate / flood and is capped")


def test_pow_roundtrip_and_verification():
    cfg = with_flag(GateConfig(base_difficulty=10, low_trust_bonus=0), enabled=True)
    sig = TrustSignals("p", karma=1, account_age_days=10, recent_writes=0)
    ch = issue_challenge(sig, cfg, now=1000.0, prefix="deadbeef")
    assert ch.difficulty == 10
    nonce = solve_pow(ch.prefix, ch.difficulty)
    assert nonce is not None
    assert verify_pow(ch, nonce, now=1000.0) is True
    # a wrong nonce fails
    assert verify_pow(ch, "definitely-not-it", now=1000.0) is False
    print(f"ok: PoW roundtrip — solved 10 bits with nonce {nonce}, verifies")


def test_pow_expiry():
    cfg = with_flag(GateConfig(base_difficulty=8, low_trust_bonus=0, challenge_expiry_sec=300), enabled=True)
    sig = TrustSignals("p", karma=1, account_age_days=10)
    ch = issue_challenge(sig, cfg, now=0.0, prefix="abc")
    nonce = solve_pow(ch.prefix, ch.difficulty)
    assert verify_pow(ch, nonce, now=301.0) is False         # expired
    assert verify_pow(ch, nonce, now=120.0) is True          # in window
    print("ok: PoW respects the solve window")


def test_full_gate_lifecycle():
    cfg = with_flag(GateConfig(base_difficulty=10, low_trust_bonus=0), enabled=True)
    g = WriteGate(cfg)
    sig = TrustSignals("writer", karma=1, account_age_days=10, recent_writes=0)
    r = g.submit(sig, now=0.0, prefix="cafe")
    assert r["status"] == "challenge"
    ch = r["challenge"]
    # wrong nonce -> stays pending
    assert g.resolve(ch.challenge_id, "nope", now=1.0)["status"] == "invalid_nonce"
    # correct nonce -> published, and challenge consumed
    nonce = solve_pow(ch.prefix, ch.difficulty)
    assert g.resolve(ch.challenge_id, nonce, now=2.0)["status"] == "published"
    assert g.resolve(ch.challenge_id, nonce, now=3.0)["status"] == "unknown_or_resolved"
    print("ok: lifecycle — submit -> pending -> wrong/right nonce -> published once")


def test_leading_zero_bits_helper():
    assert _leading_zero_bits(bytes([0x00, 0xFF])) == 8
    assert _leading_zero_bits(bytes([0x0F])) == 4
    assert _leading_zero_bits(bytes([0xFF])) == 0
    assert _leading_zero_bits(bytes([0x00, 0x00, 0x80])) == 16
    print("ok: leading-zero-bits counter")


if __name__ == "__main__":
    test_dormant_by_default()
    test_trusted_and_admin_bypass_when_enabled()
    test_low_trust_challenged_when_enabled()
    test_flood_mode_challenges_all_nontrusted()
    test_difficulty_scales_and_is_capped()
    test_pow_roundtrip_and_verification()
    test_pow_expiry()
    test_full_gate_lifecycle()
    test_leading_zero_bits_helper()
    print("\nall tests passed")
