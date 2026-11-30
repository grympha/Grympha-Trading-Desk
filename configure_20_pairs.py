"""Put the 8 former Live-Test-only pairs on the main desk (20 pairs), on THIS PC.

config.json is per-PC and never in git, so pulling an update does not change a PC's pair list. This
adds XAUEUR, GBPAUD, EURJPY, AUDJPY, EURAUD, EURNZD, CHFJPY and GBPCAD to `symbols` (BBMA, Overview,
charts) and `confluence.symbols`, and removes them from `live_test_extra_symbols` (Live Test keeps
running on them with the same agents). A backup is written first. Safe to run again. Sends no orders.
After running: restart the bot. New pairs start enabled for BBMA / Confluence trading; switch any
pair off per strategy in Settings to keep it view-only.
"""
import json
import os
import shutil
from datetime import datetime
from pathlib import Path

ADDED = ['XAUEUR', 'GBPAUD', 'EURJPY', 'AUDJPY', 'EURAUD', 'EURNZD', 'CHFJPY', 'GBPCAD']


def apply(cfg):
    """Returns the pairs newly added to the main list (cfg is changed in place)."""
    main = list(cfg.get('symbols') or [])
    added = [s for s in ADDED if s not in main]
    cfg['symbols'] = main + added
    conf = cfg.setdefault('confluence', {})
    conf['symbols'] = list(conf.get('symbols') or []) + [s for s in ADDED if s not in (conf.get('symbols') or [])]
    cfg['live_test_extra_symbols'] = [s for s in (cfg.get('live_test_extra_symbols') or []) if s not in ADDED]
    return added


def main():
    root = Path(__file__).resolve().parent
    p = root / 'config.json'
    if not p.exists():
        raise SystemExit('config.json missing. Copy config.example.json only for a new installation.')
    cfg = json.loads(p.read_text(encoding='utf-8-sig'))
    backup = p.with_name('config.before_20_pairs.' + datetime.now().strftime('%Y%m%d_%H%M%S') + '.json')
    shutil.copy2(p, backup)
    added = apply(cfg)
    temp = p.with_suffix('.pairs.tmp')
    temp.write_text(json.dumps(cfg, indent=2) + '\n', encoding='utf-8')
    os.replace(temp, p)
    print(f"Main desk now has {len(cfg['symbols'])} pairs:", ', '.join(cfg['symbols']))
    print('Newly added:', ', '.join(added) or 'none (already on the desk)')
    print('Backup:', backup.name)
    print('Restart the bot to load it. No order sent.')


if __name__ == '__main__':
    main()
