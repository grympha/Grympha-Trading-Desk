"""Switch the news filter OFF (e.g. while the broker's MT5 calendar is broken), keeping every other setting.
Turn it back on with Enable MT5 news (configure_v1_8.py). Backup: config.before_news_off.<time>.json."""
import json, os, shutil
from datetime import datetime
from pathlib import Path


def main(root=None):
    root = Path(root or Path(__file__).resolve().parent); p = root / 'config.json'
    if not p.exists():
        raise SystemExit('config.json missing. Copy config.example.json only for a new installation.')
    cfg = json.loads(p.read_text(encoding='utf-8-sig'))
    backup = p.with_name('config.before_news_off.' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.json')
    shutil.copy2(p, backup)
    cfg.setdefault('news_filter', {})['enabled'] = False
    temp = p.with_suffix('.newsoff.tmp'); temp.write_text(json.dumps(cfg, indent=2) + '\n', encoding='utf-8'); os.replace(temp, p)
    print('News filter OFF: new entries are no longer paused around news. Backup:', backup.name)
    print('Turn it back on with Enable MT5 news once the Calendar Bridge is healthy. Restart the bot to apply. No order sent.')


if __name__ == '__main__':
    main()
