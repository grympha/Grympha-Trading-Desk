"""One-time Telegram login for the VIP signal feed (run it yourself in a terminal):

    .venv\\Scripts\\python.exe vip_login.py

Needs TG_API_ID and TG_API_HASH in .env (from my.telegram.org > API development tools). Telegram asks for
your phone number, the login code it sends to your Telegram app, and your 2-step password if you have one.
It saves vip_user.session here: a full login to your account. Keep it on this PC (never committed).
End it any time in Telegram > Settings > Devices. Then use Restart bot; the bot reads only the VIP channel.
"""
import unicodedata

from telethon.sync import TelegramClient

import vip_feed


def main():
    keys = vip_feed._keys()
    if not keys or not keys[1]:
        raise SystemExit('Put TG_API_ID and TG_API_HASH in .env first (my.telegram.org > API development tools).')
    with TelegramClient(str(vip_feed.SESSION), keys[0], keys[1]) as client:   # prompts phone, code, password
        me = client.get_me()
        print(f'Logged in as {me.first_name or ""} (session saved to vip_user.session).')
        found = [d.name for d in client.iter_dialogs() if d.is_channel
                 and vip_feed.matches(d.name, vip_feed.DEFAULT_CHANNEL)]
        print(f'VIP channel found: {unicodedata.normalize("NFKC", found[0])}' if found else
              f'Channel "{vip_feed.DEFAULT_CHANNEL}" not found in your chats: join it, or set vip.channel in config.json.')


if __name__ == '__main__':
    main()
