"""Parse a V.I.P TRADES gold signal post into levels (pure; 18 Dec 2026).

Two formats seen:
  "Gold Sell @ 3700 - 3710 / Sl: 3717 / Tp1: 3690 / Tp2: 3685 / Tp3: 3680 / Tp4: Open"
  "XAUUSD BUY NOW / Entry : 3680 - 3670 / Stop Loss 3663 / TP1:3690 / TP2:3696 / TP3:3700 / TP4:Open"
Returns dict(side, lo, hi, sl, tps) (tps = TP1..TP3 that are numbers) or None for anything else
(results, "Get Ready", other symbols, levels that contradict the side).
"""
from __future__ import annotations
import re

NUM = r'(\d{3,6}(?:\.\d+)?)'
_SIDE = re.compile(r'\b(buy|sell)\b', re.I)
_GOLD = re.compile(r'\b(gold|xauusd)\b', re.I)
_ZONE = re.compile(r'(?:@|entry\s*:?)\D{0,6}' + NUM + r'(?:\s*[-–]\s*' + NUM + r')?', re.I)
_SL = re.compile(r'\b(?:sl|stop\s*loss)\b\s*:?\s*' + NUM, re.I)
_TP = re.compile(r'\btp\s*([1-3])\s*:?\s*' + NUM, re.I)


def parse(text):
    if not text or not _GOLD.search(text):
        return None
    side, zone, sl = _SIDE.search(text), _ZONE.search(text), _SL.search(text)
    tps = {int(n): float(v) for n, v in _TP.findall(text)}
    if not (side and zone and sl and 1 in tps):
        return None
    a = float(zone.group(1))
    b = float(zone.group(2)) if zone.group(2) else a
    lo, hi, stop = min(a, b), max(a, b), float(sl.group(1))
    tps = [tps[k] for k in sorted(tps)]
    side = side.group(1).upper()
    ok = (stop < lo and all(t > hi for t in tps)) if side == 'BUY' else (stop > hi and all(t < lo for t in tps))
    return dict(side=side, lo=lo, hi=hi, sl=stop, tps=tps) if ok else None
