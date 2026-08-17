#!/usr/bin/env python3
import csv, os
from datetime import datetime, timezone

PATH = os.path.expanduser("~/Documents/trading-journal/trades.csv")
FIELDS = ["date","time_utc","symbol","direction","entry","stop","target","size_usd","setup","grade","emotion","exit_price","exit_time","notes"]

def r_multiple(entry, stop, exit_price, direction):
    try:
        e, s, x = float(entry), float(stop), float(exit_price)
        if direction == "LONG":
            return (x - e) / (e - s)
        else:
            return (e - x) / (s - e)
    except:
        return None

def log():
    now = datetime.now(timezone.utc)
    d = {}
    d['date']       = input(f"Date [{now.strftime('%Y-%m-%d')}]: ").strip() or now.strftime('%Y-%m-%d')
    d['time_utc']   = input(f"Time UTC [{now.strftime('%H:%M')}]: ").strip() or now.strftime('%H:%M')
    d['symbol']     = input("Symbol [BTCUSDT]: ").strip() or "BTCUSDT"
    d['direction']  = input("Direction LONG/SHORT: ").strip().upper()
    d['entry']      = input("Entry price: ").strip()
    d['stop']       = input("Stop price: ").strip()
    d['target']     = input("Target price: ").strip()
    d['size_usd']   = input("$ at risk: ").strip()
    d['setup']      = input("Setup tag (e.g. OB+FVG): ").strip()
    d['grade']      = input("Grade A+/A/B/C: ").strip()
    d['emotion']    = input("Emotion 1-5: ").strip()
    d['exit_price'] = input("Exit price (blank=open): ").strip()
    d['exit_time']  = input("Exit time UTC (blank=open): ").strip()
    d['notes']      = input("Notes: ").strip()

    write_header = not os.path.exists(PATH) or os.path.getsize(PATH) == 0
    with open(PATH, 'a', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if write_header:
            writer.writeheader()
        writer.writerow(d)

    if d['exit_price']:
        r = r_multiple(d['entry'], d['stop'], d['exit_price'], d['direction'])
        if r is not None:
            emoji = "✅" if r > 0 else "❌"
            print(f"{emoji} R-multiple: {r:.2f}R")
    print("Logged.")

def review():
    trades = []
    with open(PATH) as f:
        for row in csv.DictReader(f):
            if row['exit_price']:
                r = r_multiple(row['entry'], row['stop'], row['exit_price'], row['direction'])
                if r is not None:
                    row['r'] = r
                    trades.append(row)
    if not trades:
        print("No closed trades yet.")
        return
    wins = [t for t in trades if t['r'] > 0]
    print(f"\n{'='*40}")
    print(f"Total closed trades: {len(trades)}")
    print(f"Win rate: {len(wins)/len(trades)*100:.1f}%")
    print(f"Avg R (all): {sum(t['r'] for t in trades)/len(trades):.2f}R")
    print(f"Avg R (wins): {sum(t['r'] for t in wins)/len(wins):.2f}R" if wins else "")
    # by grade
    for grade in ['A+','A','B','C']:
        g = [t for t in trades if t['grade'] == grade]
        if g:
            print(f"Grade {grade}: {len(g)} trades | win={sum(1 for t in g if t['r']>0)/len(g)*100:.0f}% | avg={sum(t['r'] for t in g)/len(g):.2f}R")
    # by setup
    setups = {}
    for t in trades:
        s = t['setup']
        setups.setdefault(s, []).append(t['r'])
    print("\nBy setup:")
    for s, rs in sorted(setups.items(), key=lambda x: -sum(x[1])):
        print(f"  {s}: n={len(rs)} | avg={sum(rs)/len(rs):.2f}R")

import sys
if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'review':
        review()
    else:
        log()
