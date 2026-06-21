#!/usr/bin/env python3
"""Demo: the gate dormant, then flipped on, then under flood. Run: python3 demo.py"""
import time
from gate import GateConfig, WriteGate, TrustSignals, with_flag, solve_pow

SPAMMER = TrustSignals("spammer", karma=0, account_age_days=0.1, recent_writes=30)
NEWBIE = TrustSignals("newbie", karma=3, account_age_days=2, recent_writes=1)
REGULAR = TrustSignals("regular", karma=80, account_age_days=40, recent_writes=2)


def show(label, cfg):
    g = WriteGate(cfg)
    print(f"\n=== {label} (enabled={cfg.enabled}, flood={cfg.flood_mode}) ===")
    for sig in (SPAMMER, NEWBIE, REGULAR):
        r = g.submit(sig, now=0.0)
        if r["status"] == "published":
            print(f"  {sig.account_id:8} -> PUBLISHED immediately")
        else:
            ch = r["challenge"]
            t0 = time.perf_counter()
            nonce = solve_pow(ch.prefix, ch.difficulty)
            dt = (time.perf_counter() - t0) * 1000
            res = g.resolve(ch.challenge_id, nonce, now=1.0)
            print(f"  {sig.account_id:8} -> CHALLENGE diff={ch.difficulty} bits "
                  f"| solved in {dt:6.1f} ms -> {res['status']}")


if __name__ == "__main__":
    show("DORMANT (default — ship it like this)", GateConfig())
    show("ENABLED (spam appeared)", with_flag(GateConfig(), enabled=True))
    show("FLOOD MODE (active attack)", with_flag(GateConfig(), enabled=True, flood_mode=True))
    print("\nNote: a trusted regular never pays; cost lands on new/low-karma/high-rate writers,")
    print("and scales up under flood — the dial you turn only when you need it.")
